"""Step placeholder substitution and failure-recovery heuristics for AgentOrchestrator."""

from __future__ import annotations

import logging
import re
from typing import Any

from backend.app.models.agent import (
    AgentTask,
    PlanStep,
    RetryClassification,
    StepResult,
    StepStatus,
    TaskPlan,
)

logger = logging.getLogger("nexora.orchestrator.recovery")

_STEP_TEMPLATE_RE = re.compile(r"\{\{\s*step_(\d+)\.([a-zA-Z0-9_.\[\]]+)\s*\}\}")
_ANGLE_STEP_RE = re.compile(r"<\s*([A-Z0-9_]+)_FROM_STEP_(\d+)\s*>")


def extract_field_from_output(output: Any, field: str) -> Any:
    """Extract a dynamic field (including indexed paths like results[0].url) from step output."""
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


def resolve_step_placeholders(step: PlanStep, trace: list[StepResult]) -> None:
    """Resolve `{{step_N.field}}` and `<FIELD_FROM_STEP_N>` placeholders from prior succeeded steps."""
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

        m_exact = _STEP_TEMPLATE_RE.fullmatch(val.strip())
        if m_exact:
            sid, field = int(m_exact.group(1)), m_exact.group(2)
            extracted = extract_field_from_output(by_step[sid], field) if sid in by_step else None
            if extracted is None and field.lower().endswith(("pid", "hwnd")):
                for prev_out in reversed(list(by_step.values())):
                    extracted = extract_field_from_output(prev_out, field)
                    if extracted is not None:
                        break
            if extracted is not None:
                return extracted

        m_angle = _ANGLE_STEP_RE.fullmatch(val.strip())
        if m_angle:
            field, sid = m_angle.group(1), int(m_angle.group(2))
            if sid in by_step:
                extracted = extract_field_from_output(by_step[sid], field)
                if extracted is not None:
                    return extracted

        out = _STEP_TEMPLATE_RE.sub(
            lambda m: str(extract_field_from_output(by_step[int(m.group(1))], m.group(2)))
            if int(m.group(1)) in by_step and extract_field_from_output(by_step[int(m.group(1))], m.group(2)) is not None
            else m.group(0),
            val,
        )
        return _ANGLE_STEP_RE.sub(
            lambda m: str(extract_field_from_output(by_step.get(int(m.group(2))), m.group(1)) or m.group(0)),
            out,
        )

    step.tool_call.arguments = {k: _resolve_val(v) for k, v in step.tool_call.arguments.items()}


class FailureRecoveryPolicy:
    """Encapsulates step retry, skip, and PID-recovery decisions on failure."""

    @staticmethod
    def is_redundant_print_or_summary(step: PlanStep) -> bool:
        tool_name = step.tool_call.tool_name
        args = step.tool_call.arguments
        if tool_name == "terminal_run_script":
            desc = (step.description or "").lower()
            script = str(args.get("script_path", "")).lower()
            return any(w in desc or w in script for w in ("summariz", "report", "explain"))
        if tool_name == "terminal_run_allowlisted":
            return str(args.get("command", "")).lower() in ("echo", "print", "printf")
        return False

    @classmethod
    def can_allow_trailing_recovery(cls, step: PlanStep, task: AgentTask, trace: list[StepResult]) -> bool:
        has_prior_evidence = any(r.status == StepStatus.SUCCEEDED for r in trace)
        has_prior_web = any(r.status == StepStatus.SUCCEEDED and r.tool_name.startswith("web_") for r in trace)
        is_last = bool(task.plan and task.plan.steps and step.step_id == task.plan.steps[-1].step_id)
        tool_name = step.tool_call.tool_name
        return (
            ((tool_name.startswith("file_") or tool_name == "terminal_run_script") and has_prior_web)
            or (has_prior_evidence and is_last and cls.is_redundant_print_or_summary(step))
        )

    @staticmethod
    def is_uncertain_halt(res: StepResult, allow_recovery: bool, trace: list[StepResult]) -> bool:
        has_prior_evidence = any(r.status == StepStatus.SUCCEEDED for r in trace)
        return (
            res.retry_classification == RetryClassification.UNCERTAIN
            and not allow_recovery
            and not has_prior_evidence
        )

    @staticmethod
    def extract_recovered_pid(trace: list[StepResult]) -> int | None:
        for prev in reversed(trace):
            if prev.status != StepStatus.SUCCEEDED or prev.output is None:
                continue
            if isinstance(prev.output, dict) and str(prev.output.get("pid", "")).isdigit():
                return int(prev.output["pid"])
            match_pid = re.search(
                r"(?:['\"]?pid['\"]?\s*[:=]\s*|\bPID[:\s]+)(\d+)",
                str(prev.output),
                re.IGNORECASE,
            )
            if match_pid:
                return int(match_pid.group(1))
        return None

    @staticmethod
    def has_later_reference(plan: TaskPlan | None, step_id: int) -> bool:
        return any(
            f"step_{step_id}." in str(s.tool_call.arguments)
            for s in (plan.steps if plan else [])
            if s.step_id > step_id
        )

    @classmethod
    def should_skip_after_recovery_miss(
        cls, step: PlanStep, task: AgentTask, res_recovery: StepResult, trace: list[StepResult]
    ) -> tuple[bool, bool]:
        """Return `(should_skip, is_last_step)` when a revised step also failed."""
        succeeded = any(r.status == StepStatus.SUCCEEDED for r in trace)
        later_refs = cls.has_later_reference(task.plan, step.step_id)
        is_last = bool(task.plan and task.plan.steps and step.step_id == task.plan.steps[-1].step_id)
        err_lower = str(res_recovery.error or "").lower()
        tool_name = step.tool_call.tool_name

        if succeeded and not later_refs and tool_name in {"file_list", "file_search"}:
            if "{{" in str(res_recovery.error or "") or "does not exist" in err_lower:
                logger.info("Skipping unreferenced failed discovery step %d after recovery miss: %s", step.step_id, res_recovery.error)
                return True, is_last
        if succeeded and is_last and tool_name in {"terminal_run_script", "terminal_run_allowlisted"}:
            if any(k in err_lower for k in ("not found", "echo", "scripts/")):
                logger.info("Skipping redundant trailing step %d after recovery miss: %s", step.step_id, res_recovery.error)
                return True, True
        return False, is_last

    @classmethod
    def should_skip_unrecoverable_step(
        cls,
        step: PlanStep,
        task: AgentTask,
        res: StepResult,
        decision: Any,
        allow_trailing_recovery: bool,
        trace: list[StepResult],
    ) -> tuple[bool, bool, bool]:
        """Return `(should_skip, has_prior_evidence, is_last_step)` when ResultEvaluator declines revision."""
        succeeded_names = {r.tool_name for r in trace if r.status == StepStatus.SUCCEEDED}
        is_last = bool(task.plan and task.plan.steps and step.step_id == task.plan.steps[-1].step_id)
        later_refs = cls.has_later_reference(task.plan, step.step_id)
        expl_lower = (getattr(decision, "explanation", "") or "").lower()
        tool_name = step.tool_call.tool_name

        evaluator_says_skip = bool(succeeded_names) and is_last and any(
            phrase in expl_lower
            for phrase in ("can be skipped", "is redundant and can be skipped", "task can be considered complete")
        )
        is_unreferenced_skippable = (
            bool(succeeded_names)
            and not later_refs
            and tool_name in {"file_list", "file_search"}
            and any(k in expl_lower for k in ("skip", "fabricated", "placeholder", "already been"))
        )
        is_redundant_sandbox = (
            is_last
            and tool_name == "sandbox_run_code"
            and bool(succeeded_names & {"file_read", "file_read_document"})
        )
        should_skip = (
            (getattr(decision, "can_recover", False) and getattr(decision, "skip_step", False))
            or evaluator_says_skip
            or (allow_trailing_recovery and any(k in str(res.error or "").lower() for k in ("not found", "echo")))
            or is_unreferenced_skippable
            or is_redundant_sandbox
        )
        return should_skip, bool(succeeded_names), is_last
