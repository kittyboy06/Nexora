"""Coordinates the high-level hybrid agent planning, execution, recovery, and synthesis loop."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from backend.app.agent.executor import Executor
from backend.app.agent.fleet.coordinator import FleetCoordinator
from backend.app.agent.fleet.models import FleetPlan, FleetResult
from backend.app.agent.planner import Planner
from backend.app.agent.result_evaluator import ResultEvaluator
from backend.app.agent.state_manager import StateManager
from backend.app.agent.step_recovery import (
    FailureRecoveryPolicy,
    resolve_step_placeholders,
)
from backend.app.core.config import Settings
from backend.app.models.agent import AgentTask, PlanStep, StepResult, StepStatus, TaskStatus

logger = logging.getLogger("nexora.orchestrator")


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

    async def _is_cancelled(self, task_id: str) -> bool:
        return (await self.state_manager.get_task(task_id)).status == TaskStatus.CANCELLED

    async def _plan_if_submitted(self, task_id: str, task: AgentTask) -> AgentTask | None:
        if task.status == TaskStatus.APPROVED:
            return await self.state_manager.transition_state(task_id, TaskStatus.EXECUTING)
        if task.status != TaskStatus.SUBMITTED:
            return task

        try:
            if await self._is_cancelled(task_id):
                return None
            await self.state_manager.transition_state(task_id, TaskStatus.PARSING)
            await asyncio.sleep(0.01)

            if await self._is_cancelled(task_id):
                return None
            await self.state_manager.transition_state(task_id, TaskStatus.PLANNING)
            await self.state_manager.update_live_thinking(
                task_id, "Analyzing request and selecting specialist model profile...", persist=False
            )
            selection = await self.planner.route_task(task.prompt, profile_override=task.model_profile_id)
            if await self._is_cancelled(task_id):
                return None

            task = await self.state_manager.record_routing(task_id, selection)
            await self.state_manager.update_live_thinking(
                task_id,
                f"Using {selection.profile_id} ({selection.model}). Generating execution plan...",
                persist=False,
            )

            async def _on_planner_thinking(thought: str) -> None:
                await self.state_manager.update_live_thinking(task_id, thought, persist=False)

            plan = await self.planner.generate_plan_for_route(
                task.prompt, selection, on_thinking=_on_planner_thinking
            )
            if await self._is_cancelled(task_id):
                return None

            task = await self.state_manager.update_plan(task_id, plan)
            return await self.state_manager.transition_state(task_id, TaskStatus.EXECUTING)
        except asyncio.CancelledError:
            logger.info("Planning for task %s was cancelled.", task_id)
            raise
        except Exception as exc:
            if await self._is_cancelled(task_id):
                return None
            logger.error("Planning failed for task %s: %s", task_id, exc)
            await self.state_manager.transition_state(
                task_id, TaskStatus.FAILED, error_message=getattr(exc, "message", str(exc))
            )
            return None

    async def _execute_fleet_and_finalize(self, task_id: str, fleet_plan: FleetPlan) -> FleetResult:
        if not self.fleet_coordinator:
            raise RuntimeError("FleetCoordinator is not configured on AgentOrchestrator.")
        task = await self.state_manager.get_task(task_id)
        if task.status != TaskStatus.EXECUTING:
            await self.state_manager.transition_state(task_id, TaskStatus.EXECUTING)

        logger.info("Executing task %s via FleetCoordinator (%d nodes)", task_id, len(fleet_plan.nodes))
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

    async def _handle_step_failure(
        self, task: AgentTask, step: PlanStep, res: StepResult
    ) -> tuple[str, bool]:
        """Handle failed step via recovery heuristics and ResultEvaluator. Returns `(action, paused)` where action is 'continue'|'break'|'abort'."""
        task_id = task.task_id
        fresh_state = await self.state_manager.get_task(task_id)
        trace = fresh_state.execution_trace
        allow_recovery = FailureRecoveryPolicy.can_allow_trailing_recovery(step, task, trace)

        if FailureRecoveryPolicy.is_uncertain_halt(res, allow_recovery, trace):
            err = f"Step {step.step_id} failed with UNCERTAIN outcome: {res.error}. Halted safely without retry."
            logger.error(err)
            await self.state_manager.transition_state(task_id, TaskStatus.FAILED, error_message=err)
            return "abort", False

        logger.info("Consulting ResultEvaluator for step %d failure...", step.step_id)
        decision = await self.evaluator.evaluate_failure(task, step, res)

        if decision.can_recover and decision.revised_tool_call:
            logger.info("Attempting recovery for step %d: %s", step.step_id, decision.explanation)
            step.tool_call = decision.revised_tool_call
            res_rev, is_paused = await self.executor.execute_step(task, step)
            if is_paused:
                return "abort", True
            if not res_rev or res_rev.status != StepStatus.FAILED:
                return "continue", False

            trace_rev = (await self.state_manager.get_task(task_id)).execution_trace
            if (
                step.tool_call.tool_name == "app_get_details"
                and "invalid pid" in str(res_rev.error or "").lower()
            ):
                recovered_pid = FailureRecoveryPolicy.extract_recovered_pid(trace_rev)
                if recovered_pid is not None:
                    logger.info("Resolved integer PID %d for app_get_details recovery.", recovered_pid)
                    step.tool_call.arguments["pid"] = recovered_pid
                    res_pid, is_paused_pid = await self.executor.execute_step(task, step)
                    if is_paused_pid:
                        return "abort", True
                    if res_pid and res_pid.status == StepStatus.SUCCEEDED:
                        return "continue", False

            should_skip, is_last = FailureRecoveryPolicy.should_skip_after_recovery_miss(
                step, task, res_rev, trace_rev
            )
            if should_skip:
                return ("break" if is_last else "continue"), False

            err = f"Recovery attempt failed for step {step.step_id}: {res_rev.error}"
            await self.state_manager.transition_state(task_id, TaskStatus.FAILED, error_message=err)
            return "abort", False

        should_skip, has_evidence, is_last = FailureRecoveryPolicy.should_skip_unrecoverable_step(
            step, task, res, decision, allow_recovery, trace
        )
        if should_skip and has_evidence:
            logger.info("Skipping failed step %d: %s", step.step_id, decision.explanation)
            return ("break" if is_last else "continue"), False

        err = (
            f"Step {step.step_id} failed and no prior evidence exists to synthesize: {res.error}"
            if should_skip
            else f"Step {step.step_id} failed and cannot be recovered: {res.error} ({decision.explanation})"
        )
        logger.error(err)
        await self.state_manager.transition_state(task_id, TaskStatus.FAILED, error_message=err)
        return "abort", False

    async def _finalize_task(self, task: AgentTask) -> None:
        task_id = task.task_id
        fresh_task = await self.state_manager.get_task(task_id)
        if (
            self.evaluator
            and hasattr(self.evaluator, "synthesize_result")
            and not fresh_task.result_summary
            and any(r.status == StepStatus.SUCCEEDED and r.output not in (None, "") for r in fresh_task.execution_trace)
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
        logger.info("Task %s completed successfully (%d steps).", task_id, len(task.plan.steps) if task.plan else 0)

    async def run_task(self, task_id: str, pre_authorized_step_id: int | None = None) -> None:
        """Execute or resume an agent task through the complete lifecycle."""
        start_time = time.perf_counter()
        task = await self.state_manager.get_task(task_id)
        task = await self._plan_if_submitted(task_id, task)
        if task is None:
            return

        if task.fleet_plan and self.fleet_coordinator:
            await self._execute_fleet_and_finalize(task_id, task.fleet_plan)
            return

        if not task.plan:
            await self.state_manager.transition_state(task_id, TaskStatus.FAILED, error_message="Task has no plan.")
            return

        for step in task.plan.steps:
            elapsed = time.perf_counter() - start_time
            if elapsed > self.settings.MAX_EXECUTION_DURATION_SECONDS:
                logger.error("Task %s exceeded maximum execution duration (%.1fs)", task_id, elapsed)
                await self.state_manager.transition_state(
                    task_id,
                    TaskStatus.FAILED,
                    error_message=f"Execution duration exceeded limit of {self.settings.MAX_EXECUTION_DURATION_SECONDS}s",
                )
                return

            current_task = await self.state_manager.get_task(task_id)
            if current_task.status == TaskStatus.CANCELLED:
                logger.info("Task %s was cancelled by user.", task_id)
                return

            if current_task.iterations_used >= self.settings.MAX_EXECUTION_ITERATIONS:
                logger.error("Task %s exceeded max execution iterations (%d)", task_id, self.settings.MAX_EXECUTION_ITERATIONS)
                await self.state_manager.transition_state(
                    task_id,
                    TaskStatus.FAILED,
                    error_message=f"Exceeded maximum execution iterations limit ({self.settings.MAX_EXECUTION_ITERATIONS})",
                )
                return

            if step.status == StepStatus.SUCCEEDED:
                continue

            if not all(
                (dep := next((s for s in task.plan.steps if s.step_id == dep_id), None))
                and dep.status == StepStatus.SUCCEEDED
                for dep_id in step.dependencies
            ):
                err = f"Step {step.step_id} cannot run because dependencies were not satisfied."
                logger.error(err)
                await self.state_manager.transition_state(task_id, TaskStatus.FAILED, error_message=err)
                return

            is_pre_authorized = pre_authorized_step_id is not None and step.step_id == pre_authorized_step_id
            latest_task_state = await self.state_manager.get_task(task_id)
            resolve_step_placeholders(step, latest_task_state.execution_trace or [])

            res, is_paused = await self.executor.execute_step(task, step, pre_authorized=is_pre_authorized)
            if is_paused:
                logger.info("Task %s paused at step %d for approval.", task_id, step.step_id)
                return
            pre_authorized_step_id = None

            if res and res.status == StepStatus.FAILED:
                action, _ = await self._handle_step_failure(task, step, res)
                if action == "abort":
                    return
                if action == "break":
                    break

        await self._finalize_task(task)

    async def run_fleet_task(self, task_id: str, fleet_plan: FleetPlan) -> FleetResult:
        """Explicitly run a task using FleetCoordinator."""
        await self.state_manager.update_fleet_plan(task_id, fleet_plan)
        return await self._execute_fleet_and_finalize(task_id, fleet_plan)
