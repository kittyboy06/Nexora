"""Durable conversation management facade coordinating storage, sync, context, and dispatch."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import datetime, timezone
import logging
from typing import Any
from fastapi import BackgroundTasks

from backend.app.conversation.context_builder import (
    DEFAULT_CHAT_SYSTEM_INSTRUCTION,
    ConversationContextBuilder,
)
from backend.app.conversation.dispatcher import WorkItemDispatcher
from backend.app.conversation.intent_classifier import IntentClassificationResult, IntentClassifier
from backend.app.conversation.mcp_draft_parser import McpDraftParser
from backend.app.conversation.repository import ConversationRepository
from backend.app.conversation.work_item_sync import WorkItemSyncService
from backend.app.core.config import Settings
from backend.app.core.guard import InferenceGuard
from backend.app.core.security_scrubber import scrub_secrets
from backend.app.models.chat import ChatRequest
from backend.app.models.conversation import (
    AuthorizationState,
    ChatMode,
    Conversation,
    ConversationMessage,
    ConversationWorkItem,
    WorkItemIntent,
    WorkItemStatus,
)
from backend.app.services.model_provider import ModelProvider

logger = logging.getLogger("nexora.conversation.service")

_CONFIRM_PHRASES = frozenset({
    "proceed", "confirm", "yes", "y", "ok", "okay",
    "go ahead", "continue", "approve", "do it", "yes please", "run it",
})
_REJECT_PHRASES = frozenset({"cancel", "dismiss", "no", "n", "stop", "abort", "reject", "never mind"})


class ConversationService:
    """Manages persistent conversations, messages, streaming turns, and work-item handoffs."""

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
        memory_service: Any = None,
        rag_service: Any = None,
        cache_service: Any = None,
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
        self.memory_service = memory_service
        self.rag_service = rag_service
        self.cache_service = cache_service
        self.data_dir = settings.get_conversation_data_dir()
        self._lock = asyncio.Lock()
        self._active_generations: dict[str, asyncio.Event] = {}

        self._repository = ConversationRepository(
            self.data_dir,
            self._lock,
            rag_service=rag_service,
            cache_service=cache_service,
        )
        self._sync_service = WorkItemSyncService(task_manager)
        self._context_builder = ConversationContextBuilder(
            settings,
            task_manager=task_manager,
            skill_importer=skill_importer,
            mcp_onboarding=mcp_onboarding,
            rag_service=rag_service,
            memory_service=memory_service,
        )
        self._dispatcher = WorkItemDispatcher(
            self._repository,
            self._lock,
            task_manager=task_manager,
            skill_importer=skill_importer,
            mcp_onboarding=mcp_onboarding,
            desktop_service=desktop_service,
            autonomy_controller=autonomy_controller,
            scheduler_service=scheduler_service,
        )

    @classmethod
    def _parse_mcp_draft_from_text(cls, text: str, source_url: str | None = None) -> dict[str, Any]:
        return McpDraftParser.parse_from_text(text, source_url=source_url)

    @staticmethod
    def _derive_dynamic_title(user_text: str, model_summary: str | None = None) -> str | None:
        return ConversationContextBuilder.derive_dynamic_title(user_text, model_summary)

    def _build_live_awareness_block(
        self,
        conv: Conversation,
        mode: ChatMode = ChatMode.AUTO,
        target_model: str | None = None,
    ) -> str:
        return self._context_builder.build_live_awareness_block(conv, mode=mode, target_model=target_model)

    def _build_answer_messages(
        self,
        conv: Conversation,
        mode: ChatMode = ChatMode.AUTO,
        target_model: str | None = None,
        current_query: str = "",
    ):
        return self._context_builder.build_answer_messages(
            conv, mode=mode, target_model=target_model, current_query=current_query
        )

    async def list_conversations(self) -> list[Conversation]:
        """List all non-archived conversations sorted by updated_at descending."""
        async with self._lock:
            return self._repository.list_active()

    async def get_conversation(self, conversation_id: str) -> Conversation:
        """Retrieve a conversation by ID and synchronize linked work-item states."""
        async with self._lock:
            conv = self._repository.get_or_load(conversation_id)
            changed, content_updated = await self._sync_service.sync(conv)
            if changed:
                conv.updated_at = datetime.now(timezone.utc)
                self._repository.persist_atomic(conv)
                if content_updated:
                    self._repository.index_conversation_safe(conv)
            return conv

    async def get_conversation_title(self, conversation_id: str) -> str:
        """Read a conversation's title without triggering a full task sync."""
        async with self._lock:
            return self._repository.get_or_load(conversation_id).title

    async def create_conversation(self, title: str | None = None) -> Conversation:
        """Create and persist a new conversation."""
        async with self._lock:
            conv = Conversation(title=title or "New Conversation")
            self._repository.persist_atomic(conv)
            logger.info("Created conversation %s", conv.conversation_id)
            return conv

    async def delete_conversation(self, conversation_id: str) -> bool:
        """Delete a conversation from disk, memory cache, and search indexes."""
        async with self._lock:
            return self._repository.delete_file_and_cache(conversation_id)

    async def _try_handle_pending_draft_reply(
        self,
        conv: Conversation,
        user_msg: ConversationMessage,
        scrubbed_content: str,
        background_tasks: BackgroundTasks | None = None,
    ) -> tuple[ConversationMessage, ConversationWorkItem] | None:
        pending = next(
            (
                w
                for w in reversed(conv.work_items)
                if w.status == WorkItemStatus.DRAFT
                and w.authorization_state == AuthorizationState.CONFIRMATION_NEEDED
            ),
            None,
        )
        if pending is None:
            return None

        normalized = scrubbed_content.strip().lower().rstrip(".!")
        if normalized in _CONFIRM_PHRASES or normalized in _REJECT_PHRASES:
            updated, status_msg = await self.confirm_work_item(
                conv.conversation_id,
                pending.work_item_id,
                approved=normalized in _CONFIRM_PHRASES,
                background_tasks=background_tasks,
            )
            return (status_msg or user_msg), updated

        if pending.intent == WorkItemIntent.MCP_ONBOARD:
            mcp_draft_existing = (pending.routing or {}).get("mcp_draft") or {}
            if not (mcp_draft_existing.get("command") or mcp_draft_existing.get("url")):
                source_url = mcp_draft_existing.get("source_url") or None
                updated_draft = McpDraftParser.parse_from_text(scrubbed_content, source_url=source_url)
                if updated_draft.get("command") or updated_draft.get("url"):
                    pending.routing = {**(pending.routing or {}), "mcp_draft": updated_draft}
                    pending.summary = f"MCP setup: {updated_draft['name'] or updated_draft['id']}"
                    pending.updated_at = datetime.now(timezone.utc)
                    if updated_draft.get("command"):
                        args_str = " ".join(updated_draft.get("args") or [])
                        target_line = f"- **Command**: `{updated_draft['command']} {args_str}`".strip()
                    else:
                        target_line = f"- **URL**: `{updated_draft['url']}` (`{updated_draft.get('transport', 'http')}`)"
                    reply_text = (
                        f"Updated **MCP server setup** for `{updated_draft['name'] or updated_draft['id']}` (`{updated_draft['id']}`):\n"
                        f"{target_line}\n\n"
                        "Click **Confirm** below (or reply **Proceed**) to register it in **MCP**, or **Dismiss** to cancel."
                    )
                    assistant_msg = ConversationMessage(
                        conversation_id=conv.conversation_id,
                        role="assistant",
                        content=reply_text,
                        mode=user_msg.mode,
                        model=user_msg.model,
                        work_item_ids=[pending.work_item_id],
                    )
                    async with self._lock:
                        conv.messages.append(assistant_msg)
                        conv.updated_at = assistant_msg.created_at
                        self._repository.persist_atomic(conv)
                    return assistant_msg, pending

        return None

    async def _prepare_turn(
        self,
        conversation_id: str,
        content: str,
        mode: ChatMode,
        model_override: str | None,
        background_tasks: BackgroundTasks | None,
    ) -> tuple[
        Conversation,
        str,
        tuple[ConversationMessage, ConversationWorkItem] | None,
        IntentClassificationResult | None,
        str | None,
    ]:
        """Persist user message, handle pending draft confirmations, or classify intent + target model."""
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
            self._repository.persist_atomic(conv)

        handled_pending = await self._try_handle_pending_draft_reply(
            conv, user_msg, scrubbed_content, background_tasks=background_tasks
        )
        if handled_pending is not None:
            return conv, scrubbed_content, handled_pending, None, None

        recent_ctx = self._context_builder.build_recent_classifier_context(conv)
        classification = await self.intent_classifier.classify(
            scrubbed_content, mode=mode, model=model_override, recent_context=recent_ctx
        )
        logger.info(
            "Classified intent for %s: %s (confidence: %.2f)",
            conversation_id,
            classification.intent.value,
            classification.confidence,
        )
        target_model = model_override or await self.model_service.resolve_active_model()
        return conv, scrubbed_content, None, classification, target_model

    async def _finalize_turn_locked(
        self,
        conv: Conversation,
        scrubbed_content: str,
        model_summary: str,
        assistant_msg: ConversationMessage,
        work_item: ConversationWorkItem | None = None,
    ) -> None:
        async with self._lock:
            if conv.title in ("New Conversation", "Conversation", ""):
                dynamic_title = self._derive_dynamic_title(
                    user_text=scrubbed_content,
                    model_summary=model_summary,
                )
                if dynamic_title:
                    conv.title = dynamic_title
            if work_item is not None:
                conv.work_items.append(work_item)
            conv.messages.append(assistant_msg)
            conv.updated_at = assistant_msg.created_at
            self._repository.persist_atomic(conv)
            self._repository.index_conversation_safe(conv)

    async def process_user_turn(
        self,
        conversation_id: str,
        content: str,
        mode: ChatMode = ChatMode.AUTO,
        model_override: str | None = None,
        background_tasks: BackgroundTasks | None = None,
    ) -> tuple[ConversationMessage, ConversationWorkItem | None]:
        """Record user message, classify intent, execute action or reply, and record turn."""
        conv, scrubbed_content, pending, classification, target_model = await self._prepare_turn(
            conversation_id, content, mode, model_override, background_tasks
        )
        if pending is not None:
            return pending

        assert classification is not None
        user_msg = conv.messages[-1]

        if classification.intent == WorkItemIntent.ANSWER:
            messages_payload = self._build_answer_messages(
                conv, mode=mode, target_model=target_model, current_query=scrubbed_content
            )
            async with self.guard.acquire():
                resp = await self.model_service.generate_chat(
                    ChatRequest(model=target_model, temperature=0.7, messages=messages_payload)
                )
            assistant_msg = ConversationMessage(
                conversation_id=conversation_id,
                role="assistant",
                content=scrub_secrets(resp.message.content),
                mode=mode,
                model=target_model,
            )
            created_work_item = None
            summary_for_title = classification.summary
        else:
            created_work_item, reply_text, summary_for_title = await self._dispatcher.create_work_item_for_intent(
                conv,
                user_msg,
                classification.intent,
                classification.summary,
                scrubbed_content,
                background_tasks=background_tasks,
            )
            assistant_msg = ConversationMessage(
                conversation_id=conversation_id,
                role="assistant",
                content=reply_text,
                mode=mode,
                model=target_model,
                work_item_ids=[created_work_item.work_item_id],
            )

        await self._finalize_turn_locked(conv, scrubbed_content, summary_for_title, assistant_msg, created_work_item)
        return assistant_msg, created_work_item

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
        conv, scrubbed_content, pending, classification, target_model = await self._prepare_turn(
            conversation_id, content, mode, model_override, background_tasks
        )
        if pending is not None:
            pending_msg, pending_item = pending
            yield {"type": "work_item", "work_item": pending_item.model_dump(mode="json")}
            yield {"type": "token", "delta": pending_msg.content}
            yield {
                "type": "done",
                "message": pending_msg.model_dump(mode="json"),
                "work_item": pending_item.model_dump(mode="json"),
                "conversation_title": conv.title,
            }
            return

        assert classification is not None
        user_msg = conv.messages[-1]

        if classification.intent != WorkItemIntent.ANSWER:
            created_work_item, reply_text, summary_for_title = await self._dispatcher.create_work_item_for_intent(
                conv,
                user_msg,
                classification.intent,
                classification.summary,
                scrubbed_content,
                background_tasks=background_tasks,
            )
            assistant_msg = ConversationMessage(
                conversation_id=conversation_id,
                role="assistant",
                content=reply_text,
                mode=mode,
                model=target_model,
                work_item_ids=[created_work_item.work_item_id],
            )
            await self._finalize_turn_locked(conv, scrubbed_content, summary_for_title, assistant_msg, created_work_item)
            yield {"type": "work_item", "work_item": created_work_item.model_dump(mode="json")}
            yield {"type": "token", "delta": reply_text}
            yield {
                "type": "done",
                "message": assistant_msg.model_dump(mode="json"),
                "work_item": created_work_item.model_dump(mode="json"),
                "conversation_title": conv.title,
            }
            return

        prior_event = self._active_generations.get(conversation_id)
        if prior_event is not None:
            prior_event.set()
        cancel_event = asyncio.Event()
        self._active_generations[conversation_id] = cancel_event
        chunks: list[str] = []
        try:
            messages_payload = self._build_answer_messages(
                conv, mode=mode, target_model=target_model, current_query=scrubbed_content
            )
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
            await self._finalize_turn_locked(conv, scrubbed_content, classification.summary, assistant_msg)
            yield {
                "type": event_type,
                "message": assistant_msg.model_dump(mode="json"),
                "work_item": None,
                "conversation_title": conv.title,
            }
        finally:
            if self._active_generations.get(conversation_id) is cancel_event:
                self._active_generations.pop(conversation_id, None)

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
        return await self._dispatcher.confirm_work_item(
            conv,
            work_item_id,
            approved=approved,
            payload=payload,
            background_tasks=background_tasks,
        )
