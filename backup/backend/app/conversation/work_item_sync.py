"""Synchronizes ConversationWorkItem states against live TaskManager progress."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from backend.app.agent.result_evaluator import format_tool_outputs_as_text
from backend.app.models.agent import StepStatus, TaskStatus
from backend.app.models.conversation import (
    AuthorizationState,
    Conversation,
    ConversationWorkItem,
    WorkItemStatus,
)

_FAILED_AUTH_MAP = {
    TaskStatus.REJECTED: AuthorizationState.REJECTED,
    TaskStatus.EXPIRED: AuthorizationState.EXPIRED,
}

_STEP_MARKER = {
    StepStatus.SUCCEEDED: "✓",
    StepStatus.RUNNING: "→",
    StepStatus.FAILED: "✗",
}


class WorkItemSyncService:
    """Projects background AgentTask execution progress onto conversation work items."""

    def __init__(self, task_manager: Any):
        self.task_manager = task_manager

    def _resolve_progress(self, item: ConversationWorkItem, task: Any) -> tuple[
        WorkItemStatus, AuthorizationState, int, str | None, str | None
    ]:
        next_pct = item.progress_percent
        next_label = item.progress_label
        next_result = item.result_summary

        if task.status == TaskStatus.COMPLETED:
            next_auth = (
                AuthorizationState.APPROVED
                if item.authorization_state == AuthorizationState.APPROVAL_PENDING
                else item.authorization_state
            )
            summary_text = (getattr(task, "result_summary", None) or "").strip()
            if not summary_text and getattr(task, "execution_trace", None):
                formatted = format_tool_outputs_as_text(
                    getattr(task, "prompt", "") or "",
                    task.execution_trace,
                )
                if formatted:
                    summary_text = formatted[:2500]
            if summary_text:
                next_result = summary_text
            return WorkItemStatus.COMPLETED, next_auth, 100, "Completed", next_result

        if task.status in {
            TaskStatus.FAILED,
            TaskStatus.REJECTED,
            TaskStatus.EXPIRED,
            TaskStatus.INTERRUPTED,
        }:
            next_auth = _FAILED_AUTH_MAP.get(task.status, item.authorization_state)
            err_text = (
                getattr(task, "result_summary", None)
                or getattr(task, "error_message", None)
                or ""
            ).strip()
            if err_text:
                next_result = err_text
            return WorkItemStatus.FAILED, next_auth, 100, "Failed", next_result

        if task.status == TaskStatus.CANCELLED:
            return WorkItemStatus.CANCELLED, item.authorization_state, next_pct, "Cancelled", next_result

        if task.status == TaskStatus.WAITING_APPROVAL:
            return (
                WorkItemStatus.WAITING_APPROVAL,
                AuthorizationState.APPROVAL_PENDING,
                max(item.progress_percent, 35),
                "Waiting for approval",
                next_result,
            )

        if task.status == TaskStatus.SUBMITTED:
            q_pos = (
                self.task_manager.get_queue_position(task.task_id)
                if hasattr(self.task_manager, "get_queue_position")
                else 0
            )
            label = f"Queued (#{q_pos} in queue)..." if q_pos > 0 else "Queued..."
            return WorkItemStatus.RUNNING, item.authorization_state, 5, label, next_result

        if task.status == TaskStatus.PARSING:
            return WorkItemStatus.RUNNING, item.authorization_state, 12, "Parsing request...", next_result
        if task.status == TaskStatus.PLANNING:
            return WorkItemStatus.RUNNING, item.authorization_state, 22, "Planning steps...", next_result

        if task.plan and task.plan.steps:
            total_steps = len(task.plan.steps)
            done_steps = sum(1 for s in task.plan.steps if s.status == StepStatus.SUCCEEDED)
            if done_steps >= total_steps:
                return WorkItemStatus.RUNNING, item.authorization_state, 92, "Synthesizing explanation...", next_result
            active_step = next(
                (s for s in task.plan.steps if s.status == StepStatus.RUNNING), None
            ) or next((s for s in task.plan.steps if s.status == StepStatus.PENDING), None)
            step_desc = (getattr(active_step, "description", "") or "").strip() if active_step else ""
            label = step_desc or f"Step {min(done_steps + 1, total_steps)} of {total_steps}..."
            pct = 25 + int(round((done_steps / total_steps) * 65))
            return WorkItemStatus.RUNNING, item.authorization_state, pct, label, next_result

        return WorkItemStatus.RUNNING, item.authorization_state, 30, "Working...", next_result

    async def sync(self, conv: Conversation) -> tuple[bool, bool]:
        """Sync work items with TaskManager. Returns `(changed, content_updated)`."""
        if not self.task_manager or not getattr(self.task_manager, "state_manager", None):
            return False, False

        changed = False
        content_updated = False
        for item in conv.work_items:
            if not item.target_id or not item.target_id.startswith("task_"):
                continue
            if item.status == WorkItemStatus.CANCELLED:
                continue
            if (
                item.status in {WorkItemStatus.COMPLETED, WorkItemStatus.FAILED}
                and item.progress_percent == 100
                and item.result_summary is not None
            ):
                continue
            try:
                task = await self.task_manager.state_manager.get_task(item.target_id)
            except Exception:
                continue

            next_status, next_auth, next_pct, next_label, next_result = self._resolve_progress(item, task)
            live_thought = (getattr(task, "live_thinking", None) or "").strip()
            step_lines: list[str] = []
            if task.plan and task.plan.steps:
                for st in task.plan.steps:
                    st_desc = (getattr(st, "description", "") or "").strip()
                    st_tool = getattr(getattr(st, "tool_call", None), "tool_name", "") or ""
                    marker = _STEP_MARKER.get(st.status, "•")
                    step_lines.append(f"{marker} {st_desc or st_tool or f'Step {st.step_id}'}")

            existing_routing = dict(item.routing or {})
            routing_changed = (
                (bool(live_thought) and existing_routing.get("live_thinking") != live_thought)
                or (bool(step_lines) and existing_routing.get("thinking_log") != step_lines)
            )

            if (
                item.status != next_status
                or item.authorization_state != next_auth
                or item.progress_percent != next_pct
                or item.progress_label != next_label
                or item.result_summary != next_result
                or routing_changed
            ):
                routing = dict(item.routing or {})
                if live_thought:
                    routing["live_thinking"] = live_thought
                if step_lines:
                    routing["thinking_log"] = step_lines[-25:]
                elif next_label:
                    log = list(routing.get("thinking_log") or [])
                    if not log or log[-1] != next_label:
                        log.append(next_label)
                        routing["thinking_log"] = log[-25:]
                if item.result_summary != next_result and next_result:
                    content_updated = True
                item.routing = routing
                item.status = next_status
                item.authorization_state = next_auth
                item.progress_percent = next_pct
                item.progress_label = next_label
                item.result_summary = next_result
                item.updated_at = datetime.now(timezone.utc)
                changed = True

            if next_result and next_status in {WorkItemStatus.COMPLETED, WorkItemStatus.FAILED}:
                for msg in conv.messages:
                    if (
                        msg.role == "assistant"
                        and item.work_item_id in (msg.work_item_ids or [])
                        and msg.content != next_result
                    ):
                        msg.content = next_result
                        changed = True
                        content_updated = True

        return changed, content_updated
