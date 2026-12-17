"""Dispatches conversation work items safely to Tasks, Skills, MCP, Desktop Vision, and Scheduler."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
import logging
from typing import Any

from fastapi import BackgroundTasks

from backend.app.conversation.mcp_draft_parser import McpDraftParser, slugify_server_id
from backend.app.conversation.repository import ConversationRepository
from backend.app.core.json_utils import parse_markdown_frontmatter
from backend.app.core.security_scrubber import scrub_secrets
from backend.app.models.conversation import (
    AuthorizationState,
    Conversation,
    ConversationMessage,
    ConversationWorkItem,
    WorkItemIntent,
    WorkItemStatus,
)

logger = logging.getLogger("nexora.conversation.dispatcher")

_MODULE_MAP = {
    WorkItemIntent.TASK: "tasks",
    WorkItemIntent.RESEARCH: "research",
    WorkItemIntent.SKILL_IMPORT: "skills",
    WorkItemIntent.MCP_ONBOARD: "mcp",
    WorkItemIntent.DESKTOP_VISION: "vision",
    WorkItemIntent.SCHEDULE: "scheduler",
}


class WorkItemDispatcher:
    """Creates, confirms, rejects, and dispatches conversation work items."""

    def __init__(
        self,
        repository: ConversationRepository,
        lock: asyncio.Lock,
        *,
        task_manager: Any = None,
        skill_importer: Any = None,
        mcp_onboarding: Any = None,
        desktop_service: Any = None,
        autonomy_controller: Any = None,
        scheduler_service: Any = None,
    ):
        self.repository = repository
        self._lock = lock
        self.task_manager = task_manager
        self.skill_importer = skill_importer
        self.mcp_onboarding = mcp_onboarding
        self.desktop_service = desktop_service
        self.autonomy_controller = autonomy_controller
        self.scheduler_service = scheduler_service
        self._dispatching_ids: set[str] = set()

    def apply_task_dispatch_feedback(
        self,
        work_item: ConversationWorkItem,
        summary: str,
        agent_task: Any,
        error_text: str | None,
    ) -> str:
        """Populate progress/queue metadata and reply text for a dispatched AgentTask."""
        if error_text:
            work_item.progress_label = "Failed"
            work_item.result_summary = error_text
            return f"Unable to start **{summary}**: {error_text}"

        if agent_task is not None and self.task_manager and hasattr(self.task_manager, "get_queue_position"):
            q_pos = self.task_manager.get_queue_position(agent_task.task_id)
            if q_pos > 0:
                work_item.progress_label = f"Queued (#{q_pos} in queue)..."
                live_thought = (getattr(agent_task, "live_thinking", None) or "").strip()
                if live_thought:
                    work_item.routing = {**(work_item.routing or {}), "live_thinking": live_thought}
                return (
                    f"Queued **{summary}** (#{q_pos} in queue).\n\n"
                    "Another task is currently running — this task will start automatically as soon as it finishes."
                )

        if agent_task is not None:
            work_item.progress_label = "Starting..."
        return f"Working on {summary}...\n\nYour response will appear here as soon as it is ready."

    async def create_work_item_for_intent(
        self,
        conv: Conversation,
        user_msg: ConversationMessage,
        intent: WorkItemIntent,
        summary: str,
        scrubbed_content: str,
        background_tasks: BackgroundTasks | None = None,
    ) -> tuple[ConversationWorkItem, str, str]:
        """Build (and auto-start if TASK/RESEARCH) a work item, returning `(item, reply_text, final_summary)`."""
        target_module = _MODULE_MAP.get(intent, "tasks")
        if intent in (WorkItemIntent.TASK, WorkItemIntent.RESEARCH):
            profile_id = "research-planner" if intent == WorkItemIntent.RESEARCH else None
            work_item = ConversationWorkItem(
                conversation_id=conv.conversation_id,
                source_message_id=user_msg.message_id,
                intent=intent,
                target_module=target_module,
                summary=summary,
                status=WorkItemStatus.RUNNING,
                authorization_state=AuthorizationState.NONE,
                progress_percent=5,
                progress_label="Queued...",
            )
            dispatch_err: str | None = None
            agent_task = None
            if self.task_manager and background_tasks is not None:
                try:
                    agent_task = await self.task_manager.create_and_start_task(
                        scrubbed_content,
                        background_tasks=background_tasks,
                        model_profile_id=profile_id,
                        queue_if_busy=True,
                    )
                    work_item.target_id = agent_task.task_id
                except Exception as exc:
                    logger.warning("Failed to start background task for work item: %s", exc)
                    dispatch_err = str(exc)
                    work_item.status = WorkItemStatus.FAILED
                    work_item.summary += f" (Creation failed: {exc})"
            else:
                work_item.status = WorkItemStatus.DRAFT
                work_item.authorization_state = AuthorizationState.CONFIRMATION_NEEDED

            reply_text = self.apply_task_dispatch_feedback(work_item, summary, agent_task, dispatch_err)
            return work_item, reply_text, summary

        routing_data: dict[str, Any] | None = None
        updated_summary = summary
        if intent == WorkItemIntent.MCP_ONBOARD:
            mcp_draft, reply_text = await McpDraftParser.prepare_draft(scrubbed_content, summary)
            routing_data = {"mcp_draft": mcp_draft}
            if mcp_draft.get("command"):
                updated_summary = f"MCP setup: {mcp_draft.get('name') or mcp_draft.get('id')}"
        else:
            reply_text = (
                f"Prepared **{summary}**.\n\n"
                "Click **Confirm** below (or reply **Proceed**) to continue, or **Dismiss** to cancel."
            )

        work_item = ConversationWorkItem(
            conversation_id=conv.conversation_id,
            source_message_id=user_msg.message_id,
            intent=intent,
            target_module=target_module,
            summary=updated_summary,
            routing=routing_data,
            status=WorkItemStatus.DRAFT,
            authorization_state=AuthorizationState.CONFIRMATION_NEEDED,
        )
        return work_item, reply_text, updated_summary

    def _dispatch_skill_import(self, item: ConversationWorkItem, extra: dict[str, Any]) -> str:
        folder_path = extra.get("folder_path")
        skill_md = extra.get("skill_md")
        if self.skill_importer and folder_path:
            import_fn = getattr(self.skill_importer, "import_from_folder", None) or getattr(
                self.skill_importer, "import_folder"
            )
            bundle = import_fn(str(folder_path))
            skill_id = self._extract_skill_id(bundle)
            item.target_id = skill_id
            item.status = WorkItemStatus.COMPLETED
            item.authorization_state = AuthorizationState.APPROVED
            item.progress_percent = 100
            item.progress_label = "Imported (disabled)"
            item.result_summary = f"Imported skill '{skill_id}' (disabled by default for review)."
            return item.result_summary

        if self.skill_importer and skill_md:
            manifest_yaml = self._build_manifest_yaml(item, str(skill_md), extra.get("manifest_json"))
            paste_fn = getattr(self.skill_importer, "import_from_paste", None) or getattr(
                self.skill_importer, "import_paste"
            )
            bundle = paste_fn(manifest_yaml=manifest_yaml, instructions=str(skill_md))
            skill_id = self._extract_skill_id(bundle)
            item.target_id = skill_id
            item.status = WorkItemStatus.COMPLETED
            item.authorization_state = AuthorizationState.APPROVED
            item.progress_percent = 100
            item.progress_label = "Imported (disabled)"
            item.result_summary = f"Imported skill '{skill_id}' from pasted draft (disabled by default)."
            return item.result_summary

        item.status = WorkItemStatus.AWAITING_CONFIRMATION
        item.authorization_state = AuthorizationState.APPROVED
        item.progress_label = "Ready in Skills workspace"
        return (
            f"Confirmed **{item.summary}**. Open the **Skills** workspace to select a local folder, "
            "paste a `SKILL.md` draft, or preview a GitHub repository."
        )

    @staticmethod
    def _extract_skill_id(bundle: Any) -> str:
        manifest = getattr(bundle, "manifest", None)
        sid = getattr(manifest, "id", None) if manifest is not None else None
        return str(sid or getattr(bundle, "skill_id", None) or "")

    @staticmethod
    def _build_manifest_yaml(item: ConversationWorkItem, skill_md: str, manifest_override: Any) -> str:
        fm, _body = parse_markdown_frontmatter(skill_md)
        data: dict[str, Any] = dict(fm)
        if isinstance(manifest_override, dict):
            data.update(manifest_override)
        elif isinstance(manifest_override, str) and manifest_override.strip():
            try:
                parsed = json.loads(manifest_override)
                if isinstance(parsed, dict):
                    data.update(parsed)
            except Exception:
                return manifest_override

        raw_name = str(data.get("name") or item.summary or "Imported Skill").strip()[:100]
        data.setdefault("id", slugify_server_id(str(data.get("id") or raw_name), "imported-skill"))
        data.setdefault("name", raw_name)
        data.setdefault("version", "1.0.0")
        data.setdefault("description", str(data.get("description") or item.summary or raw_name)[:500])
        return json.dumps(data)

    def _dispatch_mcp_onboard(self, item: ConversationWorkItem, extra: dict[str, Any]) -> str:
        mcp_draft = (item.routing or {}).get("mcp_draft") if isinstance(item.routing, dict) else {}
        if not isinstance(mcp_draft, dict):
            mcp_draft = {}
        command = str(extra.get("command") or mcp_draft.get("command") or "").strip()
        url = str(extra.get("url") or mcp_draft.get("url") or "").strip()
        transport = str(
            extra.get("transport") or mcp_draft.get("transport") or ("http" if url and not command else "stdio")
        ).strip().lower()
        if transport not in ("stdio", "http", "sse"):
            transport = "http" if url and not command else "stdio"

        if self.mcp_onboarding and (command or url):
            from backend.app.mcp.models import McpServerConfig

            raw_id = str(extra.get("server_id") or mcp_draft.get("id") or f"mcp_{item.work_item_id[-6:]}")
            server_id = slugify_server_id(raw_id, f"mcp_{item.work_item_id[-6:]}")
            raw_args = extra.get("args") if extra.get("args") is not None else (mcp_draft.get("args") or [])
            raw_env = extra.get("env") if extra.get("env") is not None else (mcp_draft.get("env") or {})
            raw_headers = extra.get("headers") if extra.get("headers") is not None else (mcp_draft.get("headers") or {})
            config = McpServerConfig(
                id=server_id,
                name=str(extra.get("name") or mcp_draft.get("name") or item.summary[:40]),
                description=str(extra.get("description") or mcp_draft.get("description") or ""),
                transport=transport,  # type: ignore[arg-type]
                command=command,
                args=[str(a) for a in raw_args],
                env={str(k): str(v) for k, v in raw_env.items()} if isinstance(raw_env, dict) else {},
                working_dir=extra.get("working_dir") or mcp_draft.get("working_dir"),
                url=url or None,
                headers={str(k): str(v) for k, v in raw_headers.items()} if isinstance(raw_headers, dict) else {},
            )
            report = self.mcp_onboarding.inspect_manifest(config)
            registry = getattr(self.mcp_onboarding, "registry", None)
            if registry is not None and callable(getattr(registry, "register_server", None)):
                registry.register_server(config)
            item.target_id = config.id
            item.status = WorkItemStatus.COMPLETED
            item.authorization_state = AuthorizationState.APPROVAL_PENDING
            item.progress_percent = 100
            item.progress_label = "Registered in MCP (approve & connect)"
            fp_short = getattr(report, "fingerprint", "")[:12]
            invocation = f"{command} {' '.join(config.args)}".strip() if command else (config.url or "")
            item.result_summary = (
                f"Registered MCP server `{config.id}` (`{invocation}`). "
                f"Fingerprint: `{fp_short}`. Open **MCP → Servers** to approve and connect."
            )
            return (
                f"Registered MCP server `{config.id}` (`{invocation}`).\n"
                f"Fingerprint: `{fp_short}`. Open **MCP → Servers** to approve and connect."
            )

        item.status = WorkItemStatus.AWAITING_CONFIRMATION
        item.authorization_state = AuthorizationState.APPROVED
        item.progress_label = "Configure in MCP workspace"
        src_url = mcp_draft.get("source_url") or ""
        src_note = f" for {src_url}" if src_url else ""
        return (
            f"Open **MCP → Add server** to enter the command and arguments{src_note}, "
            "then click **Inspect** and **Approve & add**."
        )

    def _dispatch_desktop_vision(self, item: ConversationWorkItem, prompt_text: str, extra: dict[str, Any]) -> str:
        if self.autonomy_controller and self.desktop_service:
            binding = self.desktop_service.get_active_binding()
            hwnd = extra.get("hwnd") or (binding.hwnd if binding else None)
            if hwnd:
                from backend.app.desktop.models import AutonomousSessionConfig

                cfg = AutonomousSessionConfig(
                    session_id=f"sess_{item.work_item_id[-8:]}",
                    goal=prompt_text,
                    allowed_hwnds=[int(hwnd)],
                    max_actions=int(extra.get("max_actions") or 10),
                    max_duration_seconds=float(extra.get("max_duration_seconds") or 60.0),
                )
                state = self.autonomy_controller.start_session(cfg)
                item.target_id = state.session_id
                item.status = WorkItemStatus.RUNNING
                item.authorization_state = AuthorizationState.APPROVED
                item.progress_percent = 10
                item.progress_label = "Autonomous session active"
                return f"Started bounded Desktop Vision session `{state.session_id}` on HWND `{hwnd}`."

            item.status = WorkItemStatus.AWAITING_CONFIRMATION
            item.authorization_state = AuthorizationState.APPROVED
            item.progress_label = "Bind target window in Desktop Vision"
            return (
                f"Confirmed **{item.summary}**. Open **Desktop Vision** to bind a target window "
                "and start the bounded autonomous session."
            )

        item.status = WorkItemStatus.AWAITING_CONFIRMATION
        item.authorization_state = AuthorizationState.APPROVED
        item.progress_label = "Ready in Desktop Vision"
        return f"Confirmed **{item.summary}**. Open **Desktop Vision** to bind a target window."

    def _dispatch_schedule(self, item: ConversationWorkItem, prompt_text: str, extra: dict[str, Any]) -> str:
        if self.scheduler_service:
            from backend.app.scheduler.models import ScheduleCreate, TriggerType

            cron_expr = str(extra.get("cron") or "0 9 * * *")
            sched = self.scheduler_service.create_schedule(
                ScheduleCreate(
                    name=item.summary[:60] or "Scheduled Task",
                    prompt_template=prompt_text,
                    trigger_type=TriggerType.CRON,
                    trigger_expression=cron_expr,
                )
            )
            sched_id = str(getattr(sched, "id", None) or getattr(sched, "schedule_id", None) or "")
            if not bool(extra.get("enabled", False)) and sched_id and hasattr(self.scheduler_service, "pause_schedule"):
                self.scheduler_service.pause_schedule(sched_id)
            item.target_id = sched_id
            item.status = WorkItemStatus.COMPLETED
            item.authorization_state = AuthorizationState.APPROVED
            item.progress_percent = 100
            item.progress_label = "Schedule created"
            item.result_summary = f"Created schedule '{sched.name}' (`{sched_id}`, cron `{cron_expr}`)."
            return item.result_summary

        item.status = WorkItemStatus.AWAITING_CONFIRMATION
        item.authorization_state = AuthorizationState.APPROVED
        item.progress_label = "Ready in Scheduler"
        return f"Confirmed **{item.summary}**. Open **Scheduler** to finalize recurrence and enable."

    async def confirm_work_item(
        self,
        conv: Conversation,
        work_item_id: str,
        *,
        approved: bool = True,
        payload: dict[str, Any] | None = None,
        background_tasks: BackgroundTasks | None = None,
    ) -> tuple[ConversationWorkItem, ConversationMessage | None]:
        """Confirm or reject a draft work item atomically and dispatch it to its target module."""
        async with self._lock:
            item = next((w for w in conv.work_items if w.work_item_id == work_item_id), None)
            if item is None:
                from backend.app.core.exceptions import ConversationNotFoundException
                raise ConversationNotFoundException(
                    conv.conversation_id,
                    details={"work_item_id": work_item_id, "reason": "work_item_not_found"},
                )
            if (
                item.status in (WorkItemStatus.RUNNING, WorkItemStatus.COMPLETED, WorkItemStatus.CANCELLED)
                or work_item_id in self._dispatching_ids
            ):
                return item, None
            self._dispatching_ids.add(work_item_id)

        try:
            extra = payload or {}
            source_msg = next((m for m in conv.messages if m.message_id == item.source_message_id), None)
            prompt_text = str(extra.get("prompt") or (source_msg.content if source_msg else item.summary))
            now = datetime.now(timezone.utc)

            if not approved:
                item.status = WorkItemStatus.CANCELLED
                item.authorization_state = AuthorizationState.REJECTED
                item.progress_label = "Cancelled by operator"
                item.updated_at = now
                status_msg = ConversationMessage(
                    conversation_id=conv.conversation_id,
                    role="assistant",
                    content=f"Cancelled **{item.summary}**.",
                    work_item_ids=[item.work_item_id],
                )
                async with self._lock:
                    conv.messages.append(status_msg)
                    conv.updated_at = now
                    self.repository.persist_atomic(conv)
                return item, status_msg

            reply_text = f"Dispatched **{item.summary}** to `{item.target_module}`."
            try:
                if item.intent in (WorkItemIntent.TASK, WorkItemIntent.RESEARCH):
                    if self.task_manager and background_tasks is not None:
                        profile_id = "research-planner" if item.intent == WorkItemIntent.RESEARCH else None
                        agent_task = await self.task_manager.create_and_start_task(
                            prompt_text,
                            background_tasks=background_tasks,
                            model_profile_id=profile_id,
                            queue_if_busy=True,
                        )
                        item.target_id = agent_task.task_id
                        item.status = WorkItemStatus.RUNNING
                        item.authorization_state = AuthorizationState.APPROVED
                        item.progress_percent = 5
                        reply_text = self.apply_task_dispatch_feedback(item, item.summary, agent_task, None)
                    else:
                        item.status = WorkItemStatus.FAILED
                        item.result_summary = "TaskManager or background runner unavailable."
                        reply_text = f"Unable to start **{item.summary}**: TaskManager unavailable."
                elif item.intent == WorkItemIntent.SKILL_IMPORT:
                    reply_text = self._dispatch_skill_import(item, extra)
                elif item.intent == WorkItemIntent.MCP_ONBOARD:
                    reply_text = self._dispatch_mcp_onboard(item, extra)
                elif item.intent == WorkItemIntent.DESKTOP_VISION:
                    reply_text = self._dispatch_desktop_vision(item, prompt_text, extra)
                elif item.intent == WorkItemIntent.SCHEDULE:
                    reply_text = self._dispatch_schedule(item, prompt_text, extra)
            except Exception as exc:
                logger.warning("Work item dispatch failed for %s: %s", work_item_id, exc)
                item.status = WorkItemStatus.FAILED
                item.result_summary = scrub_secrets(str(exc))
                reply_text = f"Failed to dispatch **{item.summary}**: {item.result_summary}"

            item.updated_at = now
            status_msg = ConversationMessage(
                conversation_id=conv.conversation_id,
                role="assistant",
                content=scrub_secrets(reply_text),
                work_item_ids=[item.work_item_id],
            )
            async with self._lock:
                conv.messages.append(status_msg)
                conv.updated_at = now
                self.repository.persist_atomic(conv)
                self.repository.index_conversation_safe(conv)

            return item, status_msg
        finally:
            self._dispatching_ids.discard(work_item_id)
