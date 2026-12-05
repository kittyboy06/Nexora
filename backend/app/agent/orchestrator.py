import asyncio
import logging
import re
import time
from typing import Any

from backend.app.agent.executor import Executor
from backend.app.agent.planner import Planner
from backend.app.agent.result_evaluator import ResultEvaluator
from backend.app.agent.fleet.coordinator import FleetCoordinator
from backend.app.agent.fleet.models import FleetPlan, FleetResult
from backend.app.agent.state_manager import StateManager
from backend.app.core.config import Settings
from backend.app.models.agent import RetryClassification, StepStatus, TaskStatus

logger = logging.getLogger("nexora.orchestrator")


_STEP_TEMPLATE_RE = re.compile(r"\{\{\s*step_(\d+)\.([a-zA-Z0-9_.\[\]]+)\s*\}\}")
_ANGLE_STEP_RE = re.compile(r"<\s*([A-Z0-9_]+)_FROM_STEP_(\d+)\s*>")


def _extract_field_from_output(output: Any, field: str) -> Any:
    """Extract a dynamic field (including indexed paths like results[0].url or paths[0]) from step output."""
    idx_match = re.search(r"\[(\d+)\]", field)
    idx = int(idx_match.group(1)) if idx_match else 0
    leaf = re.sub(r"\[\d+\]", "", field).split(".")[-1].lower()

    if leaf in ("output", "raw"):
        return output if isinstance(output, str) else str(output)
    if isinstance(output, dict):
        if leaf in output and output[leaf] is not None:
            val = output[leaf]
            if isinstance(val, list):
                if idx < len(val):
                    item = val[idx]
                    if isinstance(item, dict):
                        return item.get("path") or item.get("url") or item.get("name") or item
                    return item
                return None
            return val
        # Search nested lists of dicts (e.g. windows=[{hwnd:...}], matches=[{path:...}], results=[{url:...}])
        for val in output.values():
            if isinstance(val, list) and val:
                candidates = [item[leaf] for item in val if isinstance(item, dict) and leaf in item and item[leaf] is not None]
                if candidates:
                    return candidates[min(idx, len(candidates) - 1)]
                if leaf in ("paths", "urls", "files", "items"):
                    singular = leaf.rstrip("s")
                    candidates = [item[singular] for item in val if isinstance(item, dict) and singular in item]
                    if candidates:
                        return candidates[min(idx, len(candidates) - 1)]
    if "url" in leaf:
        text = output if isinstance(output, str) else str(output)
        urls = [u.rstrip(".,;)") for u in re.findall(r"https?://[^\s'\"<>]+", text)]
        if urls:
            return urls[min(idx, len(urls) - 1)]
    if "path" in leaf or "file" in leaf:
        if isinstance(output, dict):
            for dir_key in ("workspace_directory", "current_working_directory", "path"):
                if isinstance(output.get(dir_key), str) and output[dir_key]:
                    return output[dir_key]
            for list_key in ("matches", "entries", "files"):
                items = output.get(list_key)
                if isinstance(items, list) and items:
                    chosen = items[min(idx, len(items) - 1)]
                    if isinstance(chosen, dict) and ("path" in chosen or "name" in chosen):
                        return chosen.get("path") or chosen.get("name")
                    if isinstance(chosen, str):
                        return chosen
    if leaf in ("content", "text", "summary", "body"):
        if isinstance(output, dict) and "content" in output:
            return str(output["content"])
        return output if isinstance(output, str) else str(output)
    if leaf in ("pid", "hwnd"):
        text = str(output)
        matches = re.findall(rf"{leaf}['\"]?\s*[:=]\s*(\d+)", text, re.IGNORECASE)
        if matches:
            return int(matches[min(idx, len(matches) - 1)])
    return None


def _resolve_step_placeholders(step: Any, trace: list[Any]) -> None:
    """Resolve {{step_N.field}} and <FIELD_FROM_STEP_N> placeholders from succeeded step traces."""
    by_step = {r.step_id: r.output for r in trace if r.status == StepStatus.SUCCEEDED}
    if not by_step or not step.tool_call.arguments:
        return

    def _resolve_val(val: Any) -> Any:
        if isinstance(val, list):
            return [_resolve_val(v) for v in val]
        if isinstance(val, dict):
            return {k: _resolve_val(v) for k, v in val.items()}
        if not isinstance(val, str):
            return val

        # Exact single-token replacement preserves int types (e.g. pid / hwnd)
        m_exact = _STEP_TEMPLATE_RE.fullmatch(val.strip())
        if m_exact:
            sid, field = int(m_exact.group(1)), m_exact.group(2)
            extracted = _extract_field_from_output(by_step[sid], field) if sid in by_step else None
            if extracted is None and field.lower().endswith(("pid", "hwnd")):
                for prev_out in reversed(list(by_step.values())):
                    extracted = _extract_field_from_output(prev_out, field)
                    if extracted is not None:
                        break
            if extracted is not None:
                return extracted

        m_angle = _ANGLE_STEP_RE.fullmatch(val.strip())
        if m_angle:
            field, sid = m_angle.group(1), int(m_angle.group(2))
            if sid in by_step:
                extracted = _extract_field_from_output(by_step[sid], field)
                if extracted is not None:
                    return extracted

        def _sub_tmpl(match: re.Match) -> str:
            sid, field = int(match.group(1)), match.group(2)
            if sid in by_step:
                extracted = _extract_field_from_output(by_step[sid], field)
                if extracted is not None:
                    return str(extracted)
            return match.group(0)

        out = _STEP_TEMPLATE_RE.sub(_sub_tmpl, val)
        out = _ANGLE_STEP_RE.sub(lambda m: str(_extract_field_from_output(by_step.get(int(m.group(2))), m.group(1)) or m.group(0)), out)
        return out

    step.tool_call.arguments = {k: _resolve_val(v) for k, v in step.tool_call.arguments.items()}


class AgentOrchestrator:
    """Coordinates the high-level hybrid agent execution loop."""

    def __init__(
        self,
        state_manager: StateManager,
        planner: Planner,
        executor: Executor,
        evaluator: ResultEvaluator,
        settings: Settings,
        fleet_coordinator: FleetCoordinator | None = None,
        rag_service: Any | None = None,
    ):
        self.state_manager = state_manager
        self.planner = planner
        self.executor = executor
        self.evaluator = evaluator
        self.settings = settings
        self.fleet_coordinator = fleet_coordinator
        self.rag_service = rag_service

    async def run_task(self, task_id: str, pre_authorized_step_id: int | None = None) -> None:
        """Execute or resume an agent task through the complete lifecycle."""
        start_time = time.perf_counter()
        task = await self.state_manager.get_task(task_id)

        # 1. Parsing & Planning (if not already planned)
        if task.status == TaskStatus.SUBMITTED:
            try:
                current = await self.state_manager.get_task(task_id)
                if current.status == TaskStatus.CANCELLED:
                    logger.info("Task %s was cancelled before parsing.", task_id)
                    return

                await self.state_manager.transition_state(task_id, TaskStatus.PARSING)
                await asyncio.sleep(0.01)

                current = await self.state_manager.get_task(task_id)
                if current.status == TaskStatus.CANCELLED:
                    logger.info("Task %s was cancelled before planning.", task_id)
                    return

                await self.state_manager.transition_state(task_id, TaskStatus.PLANNING)
                await self.state_manager.update_live_thinking(
                    task_id,
                    "Analyzing request and selecting specialist model profile...",
                    persist=False,
                )
                selection = await self.planner.route_task(task.prompt, profile_override=task.model_profile_id)

                current = await self.state_manager.get_task(task_id)
                if current.status == TaskStatus.CANCELLED:
                    logger.info("Task %s was cancelled after routing.", task_id)
                    return

                task = await self.state_manager.record_routing(task_id, selection)
                await self.state_manager.update_live_thinking(
                    task_id,
                    f"Using {selection.profile_id} ({selection.model}). Generating execution plan...",
                    persist=False,
                )

                async def _on_planner_thinking(thought: str) -> None:
                    await self.state_manager.update_live_thinking(task_id, thought, persist=False)

                plan = await self.planner.generate_plan_for_route(
                    task.prompt,
                    selection,
                    on_thinking=_on_planner_thinking,
                )

                current = await self.state_manager.get_task(task_id)
                if current.status == TaskStatus.CANCELLED:
                    logger.info("Task %s was cancelled after plan generation.", task_id)
                    return

                task = await self.state_manager.update_plan(task_id, plan)
                task = await self.state_manager.transition_state(task_id, TaskStatus.EXECUTING)
            except asyncio.CancelledError:
                logger.info("Planning for task %s was cancelled.", task_id)
                raise
            except Exception as exc:
                current = await self.state_manager.get_task(task_id)
                if current.status == TaskStatus.CANCELLED:
                    logger.info("Task %s was cancelled during planning exception handling.", task_id)
                    return
                logger.error("Planning failed for task %s: %s", task_id, exc)
                error_msg = getattr(exc, "message", str(exc))
                await self.state_manager.transition_state(task_id, TaskStatus.FAILED, error_message=error_msg)
                return

        elif task.status == TaskStatus.APPROVED:
            # Resuming execution after user approval
            task = await self.state_manager.transition_state(task_id, TaskStatus.EXECUTING)


        # Check if task is running as a Fleet Plan
        if task.fleet_plan and self.fleet_coordinator:
            logger.info("Executing task %s via FleetCoordinator (%d nodes)", task_id, len(task.fleet_plan.nodes))
            if task.status != TaskStatus.EXECUTING:
                task = await self.state_manager.transition_state(task_id, TaskStatus.EXECUTING)
            fleet_result = await self.fleet_coordinator.execute_fleet(task.fleet_plan)
            for art in fleet_result.artifacts:
                await self.state_manager.record_artifact(task_id, art)
            if fleet_result.is_verified:
                await self.state_manager.transition_state(task_id, TaskStatus.COMPLETED)
            else:
                await self.state_manager.transition_state(
                    task_id, TaskStatus.FAILED, error_message=fleet_result.error or fleet_result.summary
                )
            return

        if not task.plan:
            await self.state_manager.transition_state(task_id, TaskStatus.FAILED, error_message="Task has no plan.")
            return

        # 2. Execution Loop
        for step in task.plan.steps:
            # Check execution timeout
            elapsed = time.perf_counter() - start_time
            if elapsed > self.settings.MAX_EXECUTION_DURATION_SECONDS:
                logger.error("Task %s exceeded maximum execution duration (%.1fs)", task_id, elapsed)
                await self.state_manager.transition_state(
                    task_id,
                    TaskStatus.FAILED,
                    error_message=f"Execution duration exceeded limit of {self.settings.MAX_EXECUTION_DURATION_SECONDS}s",
                )
                return

            # Check task cancellation
            current_task = await self.state_manager.get_task(task_id)
            if current_task.status == TaskStatus.CANCELLED:
                logger.info("Task %s was cancelled by user.", task_id)
                return

            # Check iterations limit
            if current_task.iterations_used >= self.settings.MAX_EXECUTION_ITERATIONS:
                logger.error("Task %s exceeded max execution iterations (%d)", task_id, self.settings.MAX_EXECUTION_ITERATIONS)
                await self.state_manager.transition_state(
                    task_id,
                    TaskStatus.FAILED,
                    error_message=f"Exceeded maximum execution iterations limit ({self.settings.MAX_EXECUTION_ITERATIONS})",
                )
                return

            # Skip already completed steps
            if step.status == StepStatus.SUCCEEDED:
                continue

            # Verify dependencies
            deps_met = True
            for dep_id in step.dependencies:
                dep_step = next((s for s in task.plan.steps if s.step_id == dep_id), None)
                if not dep_step or dep_step.status != StepStatus.SUCCEEDED:
                    deps_met = False
                    break

            if not deps_met:
                err = f"Step {step.step_id} cannot run because dependencies were not satisfied."
                logger.error(err)
                await self.state_manager.transition_state(task_id, TaskStatus.FAILED, error_message=err)
                return

            # Determine pre-authorization
            is_pre_authorized = pre_authorized_step_id is not None and step.step_id == pre_authorized_step_id

            # Resolve dynamic placeholders referencing prior succeeded steps
            latest_task_state = await self.state_manager.get_task(task_id)
            _resolve_step_placeholders(step, latest_task_state.execution_trace or [])

            # Execute step
            res, is_paused = await self.executor.execute_step(task, step, pre_authorized=is_pre_authorized)
            if is_paused:
                # Execution paused waiting for human approval
                logger.info("Task %s paused at step %d for approval.", task_id, step.step_id)
                return

            # Clear one-time pre-authorization
            pre_authorized_step_id = None

            # Handle step failure
            if res and res.status == StepStatus.FAILED:
                fresh_state = await self.state_manager.get_task(task_id)
                has_prior_evidence = any(r.status == StepStatus.SUCCEEDED for r in fresh_state.execution_trace)
                has_prior_web_evidence = any(
                    r.status == StepStatus.SUCCEEDED and r.tool_name.startswith("web_")
                    for r in fresh_state.execution_trace
                )
                is_last_step = bool(task.plan and task.plan.steps and step.step_id == task.plan.steps[-1].step_id)
                is_redundant_print_or_summary = (
                    (
                        step.tool_call.tool_name == "terminal_run_script"
                        and any(
                            w in (step.description or "").lower()
                            or w in str(step.tool_call.arguments.get("script_path", "")).lower()
                            for w in ("summariz", "report", "explain")
                        )
                    )
                    or (
                        step.tool_call.tool_name == "terminal_run_allowlisted"
                        and str(step.tool_call.arguments.get("command", "")).lower() in ("echo", "print", "printf")
                    )
                )
                allow_trailing_file_recovery = (
                    (step.tool_call.tool_name.startswith("file_") or step.tool_call.tool_name == "terminal_run_script")
                    and has_prior_web_evidence
                ) or (has_prior_evidence and is_last_step and is_redundant_print_or_summary)

                if res.retry_classification == RetryClassification.UNCERTAIN and not allow_trailing_file_recovery and not has_prior_evidence:
                    err = f"Step {step.step_id} failed with UNCERTAIN outcome: {res.error}. Halted safely without retry."
                    logger.error(err)
                    await self.state_manager.transition_state(task_id, TaskStatus.FAILED, error_message=err)
                    return

                # Ask LLM ResultEvaluator for recovery proposal
                logger.info("Consulting ResultEvaluator for step %d failure...", step.step_id)
                decision = await self.evaluator.evaluate_failure(task, step, res)
                explanation_low = (getattr(decision, "explanation", "") or "").lower()
                evaluator_says_skip = has_prior_evidence and is_last_step and any(
                    phrase in explanation_low
                    for phrase in ("can be skipped", "is redundant and can be skipped", "task can be considered complete")
                )
                if decision.can_recover and decision.revised_tool_call:
                    logger.info("Attempting recovery for step %d: %s", step.step_id, decision.explanation)
                    step.tool_call = decision.revised_tool_call
                    # Re-run revised step
                    res_recovery, is_paused_rev = await self.executor.execute_step(task, step)
                    if is_paused_rev:
                        return
                    if res_recovery and res_recovery.status == StepStatus.FAILED:
                        fresh_state_rev = await self.state_manager.get_task(task_id)
                        succeeded_rev = any(
                            r.status == StepStatus.SUCCEEDED for r in fresh_state_rev.execution_trace
                        )
                        later_refs_rev = any(
                            f"step_{step.step_id}." in str(s.tool_call.arguments)
                            for s in (task.plan.steps if task.plan else [])
                            if s.step_id > step.step_id
                        )
                        is_last_rev = bool(
                            task.plan and task.plan.steps and step.step_id == task.plan.steps[-1].step_id
                        )
                        if (
                            step.tool_call.tool_name == "app_get_details"
                            and "invalid pid" in str(res_recovery.error or "").lower()
                        ):
                            recovered_pid = None
                            for prev in reversed(fresh_state_rev.execution_trace):
                                if prev.status != StepStatus.SUCCEEDED or prev.output is None:
                                    continue
                                if isinstance(prev.output, dict) and str(prev.output.get("pid", "")).isdigit():
                                    recovered_pid = int(prev.output["pid"])
                                    break
                                match_pid = re.search(
                                    r"(?:['\"]?pid['\"]?\s*[:=]\s*|\bPID[:\s]+)(\d+)",
                                    str(prev.output),
                                    re.IGNORECASE,
                                )
                                if match_pid:
                                    recovered_pid = int(match_pid.group(1))
                                    break
                            if recovered_pid is not None:
                                logger.info(
                                    "Resolved integer PID %d from prior step output for app_get_details recovery.",
                                    recovered_pid,
                                )
                                step.tool_call.arguments["pid"] = recovered_pid
                                res_pid_retry, is_paused_pid = await self.executor.execute_step(task, step)
                                if is_paused_pid:
                                    return
                                if res_pid_retry and res_pid_retry.status == StepStatus.SUCCEEDED:
                                    continue
                        if (
                            succeeded_rev
                            and not later_refs_rev
                            and step.tool_call.tool_name in {"file_list", "file_search"}
                            and ("{{" in str(res_recovery.error or "") or "does not exist" in str(res_recovery.error or "").lower())
                        ):
                            logger.info(
                                "Skipping unreferenced failed discovery step %d after recovery miss: %s",
                                step.step_id,
                                res_recovery.error,
                            )
                            if is_last_rev:
                                break
                            continue
                        if (
                            succeeded_rev
                            and is_last_rev
                            and step.tool_call.tool_name in {"terminal_run_script", "terminal_run_allowlisted"}
                            and any(
                                k in str(res_recovery.error or "").lower()
                                for k in ("not found", "echo", "scripts/")
                            )
                        ):
                            logger.info(
                                "Skipping redundant trailing step %d after recovery miss: %s",
                                step.step_id,
                                res_recovery.error,
                            )
                            break
                        err = f"Recovery attempt failed for step {step.step_id}: {res_recovery.error}"
                        await self.state_manager.transition_state(task_id, TaskStatus.FAILED, error_message=err)
                        return
                else:
                    fresh_state = await self.state_manager.get_task(task_id)
                    succeeded_names = {
                        r.tool_name for r in fresh_state.execution_trace if r.status == StepStatus.SUCCEEDED
                    }
                    is_last_plan_step = bool(
                        task.plan and task.plan.steps and step.step_id == task.plan.steps[-1].step_id
                    )
                    later_refs_step = any(
                        f"step_{step.step_id}." in str(s.tool_call.arguments)
                        for s in (task.plan.steps if task.plan else [])
                        if s.step_id > step.step_id
                    )
                    expl_lower = (decision.explanation or "").lower()
                    is_unreferenced_skippable = (
                        bool(succeeded_names)
                        and not later_refs_step
                        and step.tool_call.tool_name in {"file_list", "file_search"}
                        and any(k in expl_lower for k in ("skip", "fabricated", "placeholder", "already been"))
                    )
                    is_redundant_trailing_sandbox = (
                        is_last_plan_step
                        and step.tool_call.tool_name == "sandbox_run_code"
                        and bool(succeeded_names & {"file_read", "file_read_document"})
                    )
                    should_skip = (
                        (getattr(decision, "can_recover", False) and getattr(decision, "skip_step", False))
                        or evaluator_says_skip
                        or (allow_trailing_file_recovery and any(k in str(res.error or "").lower() for k in ("not found", "echo")))
                        or is_unreferenced_skippable
                        or is_redundant_trailing_sandbox
                    )
                    if should_skip and succeeded_names:
                        logger.info(
                            "Skipping failed %s step %d and %s: %s",
                            "trailing" if is_last_plan_step else "non-critical",
                            step.step_id,
                            "synthesizing gathered evidence" if is_last_plan_step else "continuing remaining steps",
                            decision.explanation,
                        )
                        if is_last_plan_step:
                            break
                        continue
                    if should_skip:
                        err = f"Step {step.step_id} failed and no prior evidence exists to synthesize: {res.error}"
                    else:
                        err = f"Step {step.step_id} failed and cannot be recovered: {res.error} ({decision.explanation})"
                    logger.error(err)
                    await self.state_manager.transition_state(task_id, TaskStatus.FAILED, error_message=err)
                    return

        # 3. Synthesize Final Natural-Language Explanation across all succeeded steps & Complete
        fresh_task = await self.state_manager.get_task(task_id)
        if (
            self.evaluator
            and hasattr(self.evaluator, "synthesize_result")
            and not fresh_task.result_summary
            and any(
                r.status == StepStatus.SUCCEEDED
                and r.output not in (None, "")
                for r in fresh_task.execution_trace
            )
        ):
            summary = await self.evaluator.synthesize_result(fresh_task)
            if summary:
                await self.state_manager.set_result_summary(task_id, summary)

        await self.state_manager.transition_state(task_id, TaskStatus.COMPLETED)
        if self.rag_service is not None:
            try:
                done_task = await self.state_manager.get_task(task_id)
                summary_text = (done_task.result_summary or "").strip()
                if summary_text:
                    self.rag_service.ingest_text(
                        source_type="task",
                        source_id=task_id,
                        title=(done_task.prompt or task_id)[:80],
                        text=f"Task objective: {done_task.prompt}\n\nCompleted result:\n{summary_text}",
                        metadata={"task_id": task_id},
                    )
            except Exception as exc:
                logger.debug("Task->RAG indexing skipped for %s: %s", task_id, exc)
        logger.info("Task %s completed successfully (%d steps).", task_id, len(task.plan.steps))


    async def run_fleet_task(self, task_id: str, fleet_plan: FleetPlan) -> FleetResult:
        """Explicitly run a task using FleetCoordinator."""
        await self.state_manager.update_fleet_plan(task_id, fleet_plan)
        if not self.fleet_coordinator:
            raise RuntimeError("FleetCoordinator is not configured on AgentOrchestrator.")

        task = await self.state_manager.get_task(task_id)
        if task.status != TaskStatus.EXECUTING:
            await self.state_manager.transition_state(task_id, TaskStatus.EXECUTING)

        result = await self.fleet_coordinator.execute_fleet(fleet_plan)
        for art in result.artifacts:
            await self.state_manager.record_artifact(task_id, art)

        if result.is_verified:
            await self.state_manager.transition_state(task_id, TaskStatus.COMPLETED)
        else:
            await self.state_manager.transition_state(
                task_id, TaskStatus.FAILED, error_message=result.error or result.summary
            )
        return result
