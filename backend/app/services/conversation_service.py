"""Durable conversation management, streaming replies, and intent handoffs."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
from typing import Any
from fastapi import BackgroundTasks

from backend.app.agent.result_evaluator import format_tool_outputs_as_text
from backend.app.conversation.intent_classifier import IntentClassifier
from backend.app.core.config import Settings
from backend.app.core.exceptions import ConversationNotFoundException
from backend.app.core.guard import InferenceGuard
from backend.app.core.security_scrubber import scrub_secrets
from backend.app.models.agent import StepStatus, TaskStatus
from backend.app.models.chat import ChatMessage, ChatRequest
from backend.app.models.conversation import (
    AuthorizationState,
    ChatMode,
    Conversation,
    ConversationEvent,
    ConversationMessage,
    ConversationWorkItem,
    WorkItemIntent,
    WorkItemStatus,
)
from backend.app.services.model_provider import ModelProvider

logger = logging.getLogger("nexora.conversation.service")

DEFAULT_CHAT_SYSTEM_INSTRUCTION = (
    "You are NEXORA, a privacy-first local AI assistant and autonomous Windows control plane. "
    "Your capabilities include: local GGUF chat, multi-step file/terminal/app agent tasks with human approvals, "
    "Markdown Skills, Universal MCP tool integration, web research, isolated Python code sandboxing, "
    "persistent memory, Desktop Vision UI automation, and background scheduling. "
    "Answer questions directly and conversationally. Do not invent tool calls or task plans unless asked."
)


class ConversationService:
    """Manages persistent conversations, messages, and work-item creation."""

    def __init__(
        self,
        settings: Settings,
        model_service: ModelProvider,
        guard: InferenceGuard,
        intent_classifier: IntentClassifier,
        task_manager: Any = None,
        skill_importer: Any = None,
        mcp_onboarding: Any = None,
        desktop_service: Any = None,
        autonomy_controller: Any = None,
        scheduler_service: Any = None,
    ):
        self.settings = settings
        self.model_service = model_service
        self.guard = guard
        self.intent_classifier = intent_classifier
        self.task_manager = task_manager
        self.skill_importer = skill_importer
        self.mcp_onboarding = mcp_onboarding
        self.desktop_service = desktop_service
        self.autonomy_controller = autonomy_controller
        self.scheduler_service = scheduler_service
        self.data_dir = settings.get_conversation_data_dir()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._conversations: dict[str, Conversation] = {}
        self._lock = asyncio.Lock()
        self._active_tasks: dict[str, asyncio.Task] = {}
        self._active_generations: dict[str, asyncio.Event] = {}

    def _persist_atomic(self, conv: Conversation) -> None:
        """Write conversation state atomically to disk."""
        conv_file = self.data_dir / f"{conv.conversation_id}.json"
        tmp_file = self.data_dir / f"{conv.conversation_id}.json.tmp"
        try:
            tmp_file.write_text(conv.model_dump_json(indent=2), encoding="utf-8")
            tmp_file.replace(conv_file)
        except Exception as exc:
            logger.error("Failed to persist conversation %s: %s", conv.conversation_id, exc)
            if tmp_file.exists():
                tmp_file.unlink(missing_ok=True)
            raise

    async def _load_from_disk(self, conversation_id: str) -> Conversation:
        """Load conversation from disk if not present in memory."""
        conv_file = self.data_dir / f"{conversation_id}.json"
        if not conv_file.exists():
            raise ConversationNotFoundException(conversation_id)
        try:
            data = json.loads(conv_file.read_text(encoding="utf-8"))
            conv = Conversation.model_validate(data)
            self._conversations[conversation_id] = conv
            return conv
        except Exception as exc:
            logger.error("Failed reading conversation file %s: %s", conv_file, exc)
            raise ConversationNotFoundException(conversation_id, details={"error": str(exc)})

    async def list_conversations(self) -> list[Conversation]:
        """List all non-archived conversations sorted by updated_at descending."""
        async with self._lock:
            # Discover any files on disk not yet loaded
            for f in self.data_dir.glob("conv_*.json"):
                cid = f.stem
                if cid not in self._conversations:
                    try:
                        await self._load_from_disk(cid)
                    except Exception:
                        pass

            active = [c for c in self._conversations.values() if not c.archived]
            active.sort(key=lambda c: c.updated_at, reverse=True)
            return active

    async def _sync_work_items(self, conv: Conversation) -> bool:
        """Synchronize work-item status, progress percentage, and final output with TaskManager state."""
        if not self.task_manager or not getattr(self.task_manager, "state_manager", None):
            return False

        changed = False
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

            next_pct = item.progress_percent
            next_label = item.progress_label
            next_result = item.result_summary

            if task.status == TaskStatus.COMPLETED:
                next_status = WorkItemStatus.COMPLETED
                next_auth = (
                    AuthorizationState.APPROVED
                    if item.authorization_state == AuthorizationState.APPROVAL_PENDING
                    else item.authorization_state
                )
                next_pct = 100
                next_label = "Completed"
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
            elif task.status in {
                TaskStatus.FAILED,
                TaskStatus.REJECTED,
                TaskStatus.EXPIRED,
                TaskStatus.INTERRUPTED,
            }:
                next_status = WorkItemStatus.FAILED
                if task.status == TaskStatus.REJECTED:
                    next_auth = AuthorizationState.REJECTED
                elif task.status == TaskStatus.EXPIRED:
                    next_auth = AuthorizationState.EXPIRED
                else:
                    next_auth = item.authorization_state
                next_pct = 100
                next_label = "Failed"
                err_text = (getattr(task, "result_summary", None) or getattr(task, "error_message", None) or "").strip()
                if err_text:
                    next_result = err_text
            elif task.status == TaskStatus.CANCELLED:
                next_status = WorkItemStatus.CANCELLED
                next_auth = item.authorization_state
                next_label = "Cancelled"
            elif task.status == TaskStatus.WAITING_APPROVAL:
                next_status = WorkItemStatus.WAITING_APPROVAL
                next_auth = AuthorizationState.APPROVAL_PENDING
                next_pct = max(item.progress_percent, 35)
                next_label = "Waiting for approval"
            else:
                next_status = WorkItemStatus.RUNNING
                next_auth = item.authorization_state
                if task.status == TaskStatus.SUBMITTED:
                    next_pct, next_label = 5, "Queued..."
                elif task.status == TaskStatus.PARSING:
                    next_pct, next_label = 12, "Parsing request..."
                elif task.status == TaskStatus.PLANNING:
                    next_pct, next_label = 22, "Planning steps..."
                elif task.plan and task.plan.steps:
                    total_steps = len(task.plan.steps)
                    done_steps = sum(1 for s in task.plan.steps if s.status == StepStatus.SUCCEEDED)
                    if done_steps >= total_steps:
                        next_pct = 92
                        next_label = "Synthesizing explanation..."
                    else:
                        next_pct = 25 + int(round((done_steps / total_steps) * 65))
                        active_step = next(
                            (s for s in task.plan.steps if s.status == StepStatus.RUNNING),
                            None,
                        ) or next((s for s in task.plan.steps if s.status == StepStatus.PENDING), None)
                        step_desc = (getattr(active_step, "description", "") or "").strip() if active_step else ""
                        next_label = step_desc or f"Step {min(done_steps + 1, total_steps)} of {total_steps}..."
                else:
                    next_pct, next_label = 30, "Working..."

            if (
                item.status != next_status
                or item.authorization_state != next_auth
                or item.progress_percent != next_pct
                or item.progress_label != next_label
                or item.result_summary != next_result
            ):
                item.status = next_status
                item.authorization_state = next_auth
                item.progress_percent = next_pct
                item.progress_label = next_label
                item.result_summary = next_result
                item.updated_at = datetime.now(timezone.utc)
                changed = True

            # Update the linked assistant chat message inline so output appears right above the next prompt
            if next_result and next_status in {WorkItemStatus.COMPLETED, WorkItemStatus.FAILED}:
                for msg in conv.messages:
                    if (
                        msg.role == "assistant"
                        and item.work_item_id in (msg.work_item_ids or [])
                        and msg.content != next_result
                    ):
                        msg.content = next_result
                        changed = True

        if changed:
            conv.updated_at = datetime.now(timezone.utc)
            self._persist_atomic(conv)
        return changed

    async def get_conversation(self, conversation_id: str) -> Conversation:
        """Retrieve a conversation by ID."""
        async with self._lock:
            if conversation_id in self._conversations:
                conv = self._conversations[conversation_id]
            else:
                conv = await self._load_from_disk(conversation_id)
            await self._sync_work_items(conv)
            return conv

    async def create_conversation(self, title: str | None = None) -> Conversation:
        """Create and persist a new conversation."""
        async with self._lock:
            conv = Conversation(title=title or "New Conversation")
            self._conversations[conv.conversation_id] = conv
            self._persist_atomic(conv)
            logger.info("Created conversation %s", conv.conversation_id)
            return conv

    async def delete_conversation(self, conversation_id: str) -> bool:
        """Archive and delete a conversation from active memory."""
        async with self._lock:
            conv = self._conversations.get(conversation_id)
            if not conv:
                try:
                    conv = await self._load_from_disk(conversation_id)
                except ConversationNotFoundException:
                    return False
            conv.archived = True
            self._persist_atomic(conv)
            self._conversations.pop(conversation_id, None)
            conv_file = self.data_dir / f"{conversation_id}.json"
            if conv_file.exists():
                conv_file.unlink(missing_ok=True)
            logger.info("Deleted conversation %s", conversation_id)
            return True

    async def process_user_turn(
        self,
        conversation_id: str,
        content: str,
        mode: ChatMode = ChatMode.AUTO,
        model_override: str | None = None,
        background_tasks: BackgroundTasks | None = None,
    ) -> tuple[ConversationMessage, ConversationWorkItem | None]:
        """Record user message, classify intent, execute action or reply, and record turn."""
        conv = await self.get_conversation(conversation_id)

        scrubbed_content = scrub_secrets(content.strip())
        user_msg = ConversationMessage(
            conversation_id=conversation_id,
            role="user",
            content=scrubbed_content,
            mode=mode,
            model=model_override,
        )

        async with self._lock:
            conv.messages.append(user_msg)
            conv.updated_at = user_msg.created_at
            self._persist_atomic(conv)

        # 1. Classify Intent
        classification = await self.intent_classifier.classify(
            scrubbed_content, mode=mode, model=model_override
        )
        logger.info(
            "Classified intent for %s: %s (confidence: %.2f)",
            conversation_id, classification.intent.value, classification.confidence
        )

        assistant_msg: ConversationMessage
        created_work_item: ConversationWorkItem | None = None

        target_model = model_override or await self.model_service.resolve_active_model()

        # 2. Handle Intent
        if classification.intent == WorkItemIntent.ANSWER:
            # Conversational Response
            messages_payload = [ChatMessage(role="system", content=DEFAULT_CHAT_SYSTEM_INSTRUCTION)]
            # Include last 6 turns for context
            completed_summaries = [
                f"[Completed {w.intent.value}: {w.summary}]\n{w.result_summary[:1800]}"
                for w in conv.work_items[-3:]
                if w.result_summary
            ]
            if completed_summaries:
                messages_payload.append(
                    ChatMessage(
                        role="system",
                        content="Recent research/task findings in this conversation:\n\n" + "\n\n".join(completed_summaries),
                    )
                )
            for m in conv.messages[-6:]:
                messages_payload.append(ChatMessage(role=m.role, content=m.content))

            async with self.guard.acquire():
                resp = await self.model_service.generate_chat(
                    ChatRequest(
                        model=target_model,
                        temperature=0.7,
                        messages=messages_payload,
                    )
                )

            reply_text = scrub_secrets(resp.message.content)
            assistant_msg = ConversationMessage(
                conversation_id=conversation_id,
                role="assistant",
                content=reply_text,
                mode=mode,
                model=target_model,
            )

        elif classification.intent in (
            WorkItemIntent.TASK,
            WorkItemIntent.RESEARCH,
            WorkItemIntent.DESKTOP_VISION,
            WorkItemIntent.SCHEDULE,
        ):
            # Actionable Task, Research, Desktop Vision, or Schedule workflow backed by TaskManager
            is_research = classification.intent == WorkItemIntent.RESEARCH
            module_names = {
                WorkItemIntent.RESEARCH: "research",
                WorkItemIntent.DESKTOP_VISION: "vision",
                WorkItemIntent.SCHEDULE: "scheduler",
            }
            target_module = module_names.get(classification.intent, "tasks")
            profile_id = "research-planner" if is_research else None

            created_work_item = ConversationWorkItem(
                conversation_id=conversation_id,
                source_message_id=user_msg.message_id,
                intent=classification.intent,
                target_module=target_module,
                summary=classification.summary,
                status=WorkItemStatus.RUNNING,
                authorization_state=AuthorizationState.NONE,
                progress_percent=5,
                progress_label="Queued...",
            )

            task_id = "pending_task"
            if self.task_manager and background_tasks is not None:
                try:
                    agent_task = await self.task_manager.create_and_start_task(
                        scrubbed_content,
                        background_tasks=background_tasks,
                        model_profile_id=profile_id,
                    )
                    task_id = agent_task.task_id
                    created_work_item.target_id = task_id
                except Exception as exc:
                    logger.warning("Failed to start background task for work item: %s", exc)
                    created_work_item.status = WorkItemStatus.FAILED
                    created_work_item.summary += f" (Creation failed: {exc})"
            else:
                created_work_item.status = WorkItemStatus.DRAFT
                created_work_item.authorization_state = AuthorizationState.CONFIRMATION_NEEDED

            reply_text = (
                f"Working on {classification.summary}...\n\n"
                "Your response will appear here as soon as it is ready."
            )
            assistant_msg = ConversationMessage(
                conversation_id=conversation_id,
                role="assistant",
                content=reply_text,
                mode=mode,
                model=target_model,
                work_item_ids=[created_work_item.work_item_id],
            )

        else:
            # Other Modules (Skill Import, MCP Onboarding, Desktop Vision, Scheduler)
            module_map = {
                WorkItemIntent.SKILL_IMPORT: "skills",
                WorkItemIntent.MCP_ONBOARD: "mcp",
                WorkItemIntent.DESKTOP_VISION: "vision",
                WorkItemIntent.SCHEDULE: "scheduler",
            }
            target_module = module_map.get(classification.intent, "tasks")

            created_work_item = ConversationWorkItem(
                conversation_id=conversation_id,
                source_message_id=user_msg.message_id,
                intent=classification.intent,
                target_module=target_module,
                summary=classification.summary,
                status=WorkItemStatus.DRAFT,
                authorization_state=AuthorizationState.CONFIRMATION_NEEDED,
            )

            reply_text = (
                f"Prepared **{classification.summary}**.\n\n"
                "Review and confirm below to proceed."
            )
            assistant_msg = ConversationMessage(
                conversation_id=conversation_id,
                role="assistant",
                content=reply_text,
                mode=mode,
                model=target_model,
                work_item_ids=[created_work_item.work_item_id],
            )

        # 3. Use model-derived topic summary for dynamic conversation title, then persist turn
        async with self._lock:
            if conv.title in ("New Conversation", "Conversation", ""):
                dynamic_title = self._derive_dynamic_title(
                    user_text=scrubbed_content,
                    model_summary=classification.summary,
                )
                if dynamic_title:
                    conv.title = dynamic_title
            if created_work_item:
                conv.work_items.append(created_work_item)
            conv.messages.append(assistant_msg)
            conv.updated_at = assistant_msg.created_at
            self._persist_atomic(conv)

        return assistant_msg, created_work_item

    @staticmethod
    def _build_answer_messages(conv: Conversation) -> list[ChatMessage]:
        """Build the system + recent-turn context messages for an answer-only turn."""
        messages_payload = [ChatMessage(role="system", content=DEFAULT_CHAT_SYSTEM_INSTRUCTION)]
        completed_summaries = [
            f"[Completed {w.intent.value}: {w.summary}]\n{w.result_summary[:1800]}"
            for w in conv.work_items[-3:]
            if w.result_summary
        ]
        if completed_summaries:
            messages_payload.append(
                ChatMessage(
                    role="system",
                    content="Recent research/task findings in this conversation:\n\n" + "\n\n".join(completed_summaries),
                )
            )
        for m in conv.messages[-6:]:
            messages_payload.append(ChatMessage(role=m.role, content=m.content))
        return messages_payload

    async def cancel_generation(self, conversation_id: str) -> bool:
        """Signal any active streaming generation for a conversation to stop."""
        event = self._active_generations.get(conversation_id)
        if event is None:
            return False
        event.set()
        return True

    async def stream_user_turn(
        self,
        conversation_id: str,
        content: str,
        mode: ChatMode = ChatMode.AUTO,
        model_override: str | None = None,
        background_tasks: BackgroundTasks | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """Stream an assistant reply via SSE events, or dispatch an operational work item."""
        conv = await self.get_conversation(conversation_id)
        scrubbed_content = scrub_secrets(content.strip())
        user_msg = ConversationMessage(
            conversation_id=conversation_id,
            role="user",
            content=scrubbed_content,
            mode=mode,
            model=model_override,
        )

        async with self._lock:
            conv.messages.append(user_msg)
            conv.updated_at = user_msg.created_at
            self._persist_atomic(conv)

        classification = await self.intent_classifier.classify(
            scrubbed_content, mode=mode, model=model_override
        )
        target_model = model_override or await self.model_service.resolve_active_model()

        if classification.intent != WorkItemIntent.ANSWER:
            created_work_item: ConversationWorkItem
            if classification.intent in (WorkItemIntent.TASK, WorkItemIntent.RESEARCH):
                is_research = classification.intent == WorkItemIntent.RESEARCH
                target_module = "research" if is_research else "tasks"
                profile_id = "research-planner" if is_research else None
                created_work_item = ConversationWorkItem(
                    conversation_id=conversation_id,
                    source_message_id=user_msg.message_id,
                    intent=classification.intent,
                    target_module=target_module,
                    summary=classification.summary,
                    status=WorkItemStatus.RUNNING,
                    authorization_state=AuthorizationState.NONE,
                    progress_percent=5,
                    progress_label="Queued...",
                )
                if self.task_manager and background_tasks is not None:
                    try:
                        agent_task = await self.task_manager.create_and_start_task(
                            scrubbed_content,
                            background_tasks=background_tasks,
                            model_profile_id=profile_id,
                        )
                        created_work_item.target_id = agent_task.task_id
                    except Exception as exc:
                        created_work_item.status = WorkItemStatus.FAILED
                        created_work_item.summary += f" (Creation failed: {exc})"
                else:
                    created_work_item.status = WorkItemStatus.DRAFT
                    created_work_item.authorization_state = AuthorizationState.CONFIRMATION_NEEDED
                reply_text = (
                    f"Working on {classification.summary}...\n\n"
                    "Your response will appear here as soon as it is ready."
                )
            else:
                module_map = {
                    WorkItemIntent.SKILL_IMPORT: "skills",
                    WorkItemIntent.MCP_ONBOARD: "mcp",
                    WorkItemIntent.DESKTOP_VISION: "vision",
                    WorkItemIntent.SCHEDULE: "scheduler",
                }
                created_work_item = ConversationWorkItem(
                    conversation_id=conversation_id,
                    source_message_id=user_msg.message_id,
                    intent=classification.intent,
                    target_module=module_map.get(classification.intent, "tasks"),
                    summary=classification.summary,
                    status=WorkItemStatus.DRAFT,
                    authorization_state=AuthorizationState.CONFIRMATION_NEEDED,
                )
                reply_text = (
                    f"Prepared **{classification.summary}**.\n\n"
                    "Review and confirm below to proceed."
                )

            assistant_msg = ConversationMessage(
                conversation_id=conversation_id,
                role="assistant",
                content=reply_text,
                mode=mode,
                model=target_model,
                work_item_ids=[created_work_item.work_item_id],
            )
            async with self._lock:
                if conv.title in ("New Conversation", "Conversation", ""):
                    dynamic_title = self._derive_dynamic_title(scrubbed_content, classification.summary)
                    if dynamic_title:
                        conv.title = dynamic_title
                conv.work_items.append(created_work_item)
                conv.messages.append(assistant_msg)
                conv.updated_at = assistant_msg.created_at
                self._persist_atomic(conv)

            yield {"type": "work_item", "work_item": created_work_item.model_dump(mode="json")}
            yield {"type": "token", "delta": reply_text}
            yield {
                "type": "done",
                "message": assistant_msg.model_dump(mode="json"),
                "work_item": created_work_item.model_dump(mode="json"),
                "conversation_title": conv.title,
            }
            return

        cancel_event = asyncio.Event()
        self._active_generations[conversation_id] = cancel_event
        chunks: list[str] = []
        try:
            messages_payload = self._build_answer_messages(conv)
            chat_req = ChatRequest(model=target_model, temperature=0.7, messages=messages_payload)
            async with self.guard.acquire():
                if hasattr(self.model_service, "stream_chat"):
                    async for delta in self.model_service.stream_chat(chat_req, cancel_event=cancel_event):
                        if cancel_event.is_set():
                            break
                        chunks.append(delta)
                        yield {"type": "token", "delta": delta}
                else:
                    resp = await self.model_service.generate_chat(chat_req)
                    chunks.append(resp.message.content)
                    yield {"type": "token", "delta": resp.message.content}

            raw_reply = "".join(chunks).strip()
            if cancel_event.is_set():
                reply_text = scrub_secrets(raw_reply) if raw_reply else "[Generation cancelled]"
                event_type = "cancelled"
            else:
                reply_text = scrub_secrets(raw_reply) or " "
                event_type = "done"

            assistant_msg = ConversationMessage(
                conversation_id=conversation_id,
                role="assistant",
                content=reply_text,
                mode=mode,
                model=target_model,
            )
            async with self._lock:
                if conv.title in ("New Conversation", "Conversation", ""):
                    dynamic_title = self._derive_dynamic_title(scrubbed_content, classification.summary)
                    if dynamic_title:
                        conv.title = dynamic_title
                conv.messages.append(assistant_msg)
                conv.updated_at = assistant_msg.created_at
                self._persist_atomic(conv)

            yield {
                "type": event_type,
                "message": assistant_msg.model_dump(mode="json"),
                "work_item": None,
                "conversation_title": conv.title,
            }
        finally:
            self._active_generations.pop(conversation_id, None)

    @staticmethod
    def _derive_dynamic_title(user_text: str, model_summary: str | None = None) -> str | None:
        """Use the model-generated summary (skipping pure greetings) as the conversation title."""
        candidate = scrub_secrets((model_summary or "").strip()).strip(" .?!\"'")
        if candidate.casefold() in (
            "greeting",
            "greetings",
            "conversational reply",
            "conversational inquiry",
            "conversational answer requested",
            "",
        ):
            if candidate.casefold() in ("greeting", "greetings"):
                return None
            candidate = scrub_secrets(user_text.strip()).strip(" .?!\"'")

        words = candidate.split()[:6]
        if not words:
            return None

        title = " ".join(words)
        if len(title) > 48:
            title = title[:45].rstrip() + "..."
        return title[0].upper() + title[1:] if len(title) > 1 else title.upper()

    async def record_event(self, event: ConversationEvent) -> None:
        """Record an operational lifecycle event and update work item if linked."""
        async with self._lock:
            conv = self._conversations.get(event.conversation_id)
            if not conv:
                try:
                    conv = await self._load_from_disk(event.conversation_id)
                except ConversationNotFoundException:
                    return

            if event.work_item_id:
                item = next((w for w in conv.work_items if w.work_item_id == event.work_item_id), None)
                if item:
                    # Sync work item status based on event
                    if event.event_type == "task_completed":
                        item.status = WorkItemStatus.COMPLETED
                    elif event.event_type == "task_failed":
                        item.status = WorkItemStatus.FAILED
                    elif event.event_type == "task_cancelled":
                        item.status = WorkItemStatus.CANCELLED
                    elif event.event_type == "approval_required":
                        item.status = WorkItemStatus.WAITING_APPROVAL
                        item.authorization_state = AuthorizationState.APPROVAL_PENDING
                    elif event.event_type == "task_approved":
                        item.authorization_state = AuthorizationState.APPROVED

            self._persist_atomic(conv)

    async def confirm_work_item(
        self,
        conversation_id: str,
        work_item_id: str,
        approved: bool = True,
        payload: dict[str, Any] | None = None,
        background_tasks: BackgroundTasks | None = None,
    ) -> tuple[ConversationWorkItem, ConversationMessage | None]:
        """Confirm or reject a draft work item and dispatch it to the target module."""
        conv = await self.get_conversation(conversation_id)
        item = next((w for w in conv.work_items if w.work_item_id == work_item_id), None)
        if item is None:
            raise ConversationNotFoundException(
                conversation_id,
                details={"work_item_id": work_item_id, "reason": "work_item_not_found"},
            )

        if item.status in (WorkItemStatus.RUNNING, WorkItemStatus.COMPLETED, WorkItemStatus.CANCELLED):
            return item, None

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
                conversation_id=conversation_id,
                role="assistant",
                content=f"Cancelled **{item.summary}**.",
                work_item_ids=[item.work_item_id],
            )
            async with self._lock:
                conv.messages.append(status_msg)
                conv.updated_at = now
                self._persist_atomic(conv)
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
                    )
                    item.target_id = agent_task.task_id
                    item.status = WorkItemStatus.RUNNING
                    item.authorization_state = AuthorizationState.APPROVED
                    item.progress_percent = 5
                    item.progress_label = "Queued..."
                    reply_text = f"Started **{item.summary}** (`{agent_task.task_id}`)."
                else:
                    item.status = WorkItemStatus.FAILED
                    item.result_summary = "TaskManager or background runner unavailable."
                    reply_text = f"Unable to start **{item.summary}**: TaskManager unavailable."

            elif item.intent == WorkItemIntent.SKILL_IMPORT:
                folder_path = extra.get("folder_path")
                skill_md = extra.get("skill_md")
                if self.skill_importer and folder_path:
                    bundle = self.skill_importer.import_folder(str(folder_path))
                    item.target_id = bundle.skill_id
                    item.status = WorkItemStatus.COMPLETED
                    item.authorization_state = AuthorizationState.APPROVED
                    item.progress_percent = 100
                    item.progress_label = "Imported (disabled)"
                    item.result_summary = f"Imported skill '{bundle.skill_id}' (disabled by default for review)."
                    reply_text = item.result_summary
                elif self.skill_importer and skill_md:
                    bundle = self.skill_importer.import_paste(
                        manifest_json=extra.get("manifest_json"),
                        skill_md=str(skill_md),
                    )
                    item.target_id = bundle.skill_id
                    item.status = WorkItemStatus.COMPLETED
                    item.authorization_state = AuthorizationState.APPROVED
                    item.progress_percent = 100
                    item.progress_label = "Imported (disabled)"
                    item.result_summary = f"Imported skill '{bundle.skill_id}' from pasted draft (disabled by default)."
                    reply_text = item.result_summary
                else:
                    item.status = WorkItemStatus.AWAITING_CONFIRMATION
                    item.authorization_state = AuthorizationState.APPROVED
                    item.progress_label = "Ready in Skills workspace"
                    reply_text = (
                        f"Confirmed **{item.summary}**. Open the **Skills** workspace to select a local folder, "
                        "paste a `SKILL.md` draft, or preview a GitHub repository."
                    )

            elif item.intent == WorkItemIntent.MCP_ONBOARD:
                command = extra.get("command")
                if self.mcp_onboarding and command:
                    from backend.app.mcp.models import McpServerCreateRequest
                    req = McpServerCreateRequest(
                        server_id=str(extra.get("server_id") or f"mcp_{item.work_item_id[-6:]}"),
                        name=str(extra.get("name") or item.summary[:40]),
                        command=str(command),
                        args=list(extra.get("args") or []),
                    )
                    report = self.mcp_onboarding.inspect_manifest(req)
                    item.target_id = req.server_id
                    item.status = WorkItemStatus.AWAITING_CONFIRMATION
                    item.authorization_state = AuthorizationState.APPROVAL_PENDING
                    item.progress_label = "Manifest inspected (approval required)"
                    item.result_summary = f"Inspected MCP draft '{req.server_id}' (fingerprint: {report.fingerprint[:12]})."
                    reply_text = item.result_summary
                else:
                    item.status = WorkItemStatus.AWAITING_CONFIRMATION
                    item.authorization_state = AuthorizationState.APPROVED
                    item.progress_label = "Ready in MCP workspace"
                    reply_text = (
                        f"Confirmed **{item.summary}**. Open the **MCP** workspace to inspect the server manifest, "
                        "test connection, and approve its launch fingerprint."
                    )

            elif item.intent == WorkItemIntent.DESKTOP_VISION:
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
                        reply_text = f"Started bounded Desktop Vision session `{state.session_id}` on HWND `{hwnd}`."
                    else:
                        item.status = WorkItemStatus.AWAITING_CONFIRMATION
                        item.authorization_state = AuthorizationState.APPROVED
                        item.progress_label = "Bind target window in Desktop Vision"
                        reply_text = (
                            f"Confirmed **{item.summary}**. Open **Desktop Vision** to bind a target window "
                            "and start the bounded autonomous session."
                        )
                else:
                    item.status = WorkItemStatus.AWAITING_CONFIRMATION
                    item.authorization_state = AuthorizationState.APPROVED
                    item.progress_label = "Ready in Desktop Vision"
                    reply_text = f"Confirmed **{item.summary}**. Open **Desktop Vision** to bind a target window."

            elif item.intent == WorkItemIntent.SCHEDULE:
                if self.scheduler_service:
                    from backend.app.scheduler.models import RecurrenceType, ScheduleCreateRequest
                    cron_expr = str(extra.get("cron") or "0 9 * * *")
                    sched = self.scheduler_service.create_schedule(
                        ScheduleCreateRequest(
                            name=item.summary[:60],
                            prompt=prompt_text,
                            recurrence_type=RecurrenceType.CRON,
                            cron_expression=cron_expr,
                            enabled=bool(extra.get("enabled", False)),
                        )
                    )
                    item.target_id = sched.schedule_id
                    item.status = WorkItemStatus.COMPLETED
                    item.authorization_state = AuthorizationState.APPROVED
                    item.progress_percent = 100
                    item.progress_label = "Schedule created"
                    item.result_summary = f"Created schedule '{sched.name}' (`{sched.schedule_id}`, cron `{cron_expr}`)."
                    reply_text = item.result_summary
                else:
                    item.status = WorkItemStatus.AWAITING_CONFIRMATION
                    item.authorization_state = AuthorizationState.APPROVED
                    item.progress_label = "Ready in Scheduler"
                    reply_text = f"Confirmed **{item.summary}**. Open **Scheduler** to finalize recurrence and enable."
        except Exception as exc:
            logger.warning("Work item dispatch failed for %s: %s", work_item_id, exc)
            item.status = WorkItemStatus.FAILED
            item.result_summary = scrub_secrets(str(exc))
            reply_text = f"Failed to dispatch **{item.summary}**: {item.result_summary}"

        item.updated_at = now
        status_msg = ConversationMessage(
            conversation_id=conversation_id,
            role="assistant",
            content=scrub_secrets(reply_text),
            work_item_ids=[item.work_item_id],
        )
        async with self._lock:
            conv.messages.append(status_msg)
            conv.updated_at = now
            self._persist_atomic(conv)

        return item, status_msg
