"""Durable conversation management, streaming replies, and intent handoffs."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import re
import shlex
from typing import Any
from urllib.parse import urlparse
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
    "You are NEXORA, a local-first AI assistant and autonomous Windows control plane running directly on the user's machine. "
    "You have real local capabilities: file & directory operations, terminal command execution, Windows app control, "
    "Markdown Skills, Universal MCP tool servers (stdio and remote HTTP/SSE), web research, isolated Python code sandboxing, "
    "persistent memory, Desktop Vision UI automation, and background scheduling. "
    "Never claim you are 'simulating' or 'lack file/system access'. You are grounded in your live runtime state below. "
    "In Chat mode, answer directly and conversationally using your live state; if the user wants you to execute local actions right now, "
    "let them know they can switch the chat mode dropdown to Auto or Work (or confirm the prepared action)."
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
                    q_pos = (
                        self.task_manager.get_queue_position(task.task_id)
                        if hasattr(self.task_manager, "get_queue_position")
                        else 0
                    )
                    next_pct = 5
                    next_label = f"Queued (#{q_pos} in queue)..." if q_pos > 0 else "Queued..."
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

            live_thought = (getattr(task, "live_thinking", None) or "").strip()
            step_lines: list[str] = []
            if task.plan and task.plan.steps:
                for st in task.plan.steps:
                    st_desc = (getattr(st, "description", "") or "").strip()
                    st_tool = getattr(getattr(st, "tool_call", None), "tool_name", "") or ""
                    marker = "✓" if st.status == StepStatus.SUCCEEDED else ("→" if st.status == StepStatus.RUNNING else ("✗" if st.status == StepStatus.FAILED else "•"))
                    label_part = st_desc or st_tool or f"Step {st.step_id}"
                    step_lines.append(f"{marker} {label_part}")

            existing_routing = dict(item.routing or {})
            routing_changed = (
                (live_thought and existing_routing.get("live_thinking") != live_thought)
                or (step_lines and existing_routing.get("thinking_log") != step_lines)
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
                item.routing = routing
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
            self._index_conversation_safe(conv)
        return changed

    def _index_conversation_safe(self, conv: Conversation) -> None:
        """Incrementally index conversation turns and work-item results into RAG."""
        if self.rag_service is None:
            return
        try:
            self.rag_service.ingest_conversation(conv)
        except Exception as exc:
            logger.debug("RAG conversation index skipped for %s: %s", conv.conversation_id, exc)

    def _delete_conversation_rag_safe(self, conversation_id: str) -> None:
        """Purge deleted conversation chunks from RAG and conversation context cache."""
        if self.rag_service is not None:
            try:
                self.rag_service.delete_by_source("conversation", conversation_id)
            except Exception as exc:
                logger.debug("RAG conversation delete skipped for %s: %s", conversation_id, exc)
        if self.cache_service is not None:
            try:
                from backend.app.cache.models import CacheNamespace
                self.cache_service.clear_namespace(CacheNamespace.CONVERSATION_CONTEXT)
            except Exception:
                pass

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
            self._delete_conversation_rag_safe(conversation_id)
            logger.info("Deleted conversation %s", conversation_id)
            return True

    _CONFIRM_PHRASES = frozenset(
        {"proceed", "confirm", "yes", "y", "ok", "okay", "go ahead", "continue", "approve", "do it", "yes please", "run it"}
    )
    _REJECT_PHRASES = frozenset({"cancel", "dismiss", "no", "n", "stop", "abort", "reject", "never mind"})
    _URL_PATTERN = re.compile(r"https?://[^\s<>()\"']+")
    _CMD_PATTERN = re.compile(r"(?:^|\n|\`)\s*((?:npx|uvx|uv|python|node|docker)\s+[^\n`]+)", re.IGNORECASE)

    @staticmethod
    def _slugify_server_id(raw: str, fallback: str = "mcp_server") -> str:
        slug = re.sub(r"[^a-z0-9\-_]+", "-", (raw or "").strip().lower()).strip("-_")
        return slug[:64] if slug else fallback

    @classmethod
    def _parse_mcp_draft_from_text(
        cls, text: str, source_url: str | None = None
    ) -> dict[str, Any]:
        """Extract runnable MCP stdio command/args/env from JSON blocks or CLI snippets."""
        draft: dict[str, Any] = {
            "id": "",
            "name": "",
            "description": f"Imported from {source_url}" if source_url else "",
            "transport": "stdio",
            "command": "",
            "args": [],
            "env": {},
            "url": "",
            "headers": {},
            "source_url": source_url or "",
        }

        def _populate_remote(cfg: dict[str, Any], default_key: str) -> bool:
            raw_url = str(cfg.get("url") or cfg.get("serverUrl") or "").strip()
            if not raw_url:
                return False
            raw_type = str(cfg.get("transport") or cfg.get("type") or "http").strip().lower()
            transport = raw_type if raw_type in ("http", "sse") else "http"
            raw_id = str(cfg.get("id") or cfg.get("name") or default_key or "mcp_server")
            draft["id"] = cls._slugify_server_id(raw_id, "mcp_server")
            draft["name"] = str(cfg.get("name") or default_key or draft["id"])
            draft["transport"] = transport
            draft["url"] = raw_url
            headers_raw = cfg.get("headers")
            if isinstance(headers_raw, dict):
                draft["headers"] = {str(k): str(v) for k, v in headers_raw.items()}
            return True

        for candidate in re.findall(r"\{[\s\S]{5,4000}\}", text or ""):
            try:
                parsed = json.loads(candidate)
            except Exception:
                continue
            if not isinstance(parsed, dict):
                continue

            servers_block = parsed.get("mcpServers") or parsed.get("servers")
            if isinstance(servers_block, dict) and servers_block:
                first_key, first_cfg = next(iter(servers_block.items()))
                if isinstance(first_cfg, dict):
                    if first_cfg.get("command"):
                        draft["id"] = cls._slugify_server_id(str(first_key), "mcp_server")
                        draft["name"] = str(first_key)
                        draft["command"] = str(first_cfg["command"]).strip()
                        draft["args"] = [str(a) for a in (first_cfg.get("args") or [])]
                        env_raw = first_cfg.get("env")
                        if isinstance(env_raw, dict):
                            draft["env"] = {str(k): str(v) for k, v in env_raw.items()}
                        return draft
                    if _populate_remote(first_cfg, str(first_key)):
                        return draft

            if parsed.get("command"):
                raw_id = str(parsed.get("id") or parsed.get("name") or "mcp_server")
                draft["id"] = cls._slugify_server_id(raw_id, "mcp_server")
                draft["name"] = str(parsed.get("name") or draft["id"])
                draft["command"] = str(parsed["command"]).strip()
                draft["args"] = [str(a) for a in (parsed.get("args") or [])]
                env_raw = parsed.get("env")
                if isinstance(env_raw, dict):
                    draft["env"] = {str(k): str(v) for k, v in env_raw.items()}
                return draft

            if _populate_remote(parsed, str(parsed.get("name") or "mcp_server")):
                return draft

        cmd_match = cls._CMD_PATTERN.search(text or "")
        if cmd_match:
            cmdline = cmd_match.group(1).strip()
            try:
                parts = shlex.split(cmdline)
            except ValueError:
                parts = cmdline.split()
            if parts:
                draft["command"] = parts[0]
                draft["args"] = parts[1:]
                inferred_name = next((p for p in parts[1:] if not p.startswith("-")), parts[0])
                inferred_name = inferred_name.split("/")[-1].lstrip("@")
                draft["id"] = cls._slugify_server_id(inferred_name, "mcp_server")
                draft["name"] = inferred_name

        if not draft["id"] and source_url:
            host = urlparse(source_url).netloc.split(":")[0]
            host_label = host.split(".")[0] if host else "mcp"
            draft["id"] = cls._slugify_server_id(f"{host_label}-mcp", "mcp_server")
            draft["name"] = f"{host_label} MCP"

        return draft

    @staticmethod
    async def _try_fetch_mcp_doc_text(url: str) -> tuple[str, str | None]:
        """Attempt a bounded fetch of an MCP documentation URL without stalling chat."""
        try:
            from backend.app.research.engines.http import HttpFetchEngine
            from backend.app.research.policy import validate_url_against_ssrf

            validate_url_against_ssrf(url)
            res = await asyncio.wait_for(HttpFetchEngine().fetch(url), timeout=8.0)
            content = (res.content or "").strip()
            title = (res.title or "").strip()
            if len(content) >= 120:
                return f"{title}\n{content}", None
            return content, f"page '{title or url}' is client-rendered or returned no readable setup text"
        except Exception as exc:
            return "", f"could not fetch {url}: {exc}"

    async def _prepare_mcp_onboard_draft(
        self, prompt_text: str, summary: str
    ) -> tuple[dict[str, Any], str]:
        """Build a detailed MCP onboarding draft and human-readable review prompt."""
        draft = self._parse_mcp_draft_from_text(prompt_text)
        urls = self._URL_PATTERN.findall(prompt_text or "")
        source_url = urls[0] if urls else None
        fetch_note: str | None = None

        if not draft["command"] and not draft["url"] and source_url:
            fetched_text, fetch_note = await self._try_fetch_mcp_doc_text(source_url)
            if fetched_text:
                draft = self._parse_mcp_draft_from_text(fetched_text, source_url=source_url)
            else:
                draft = self._parse_mcp_draft_from_text("", source_url=source_url)
        elif source_url:
            draft["source_url"] = source_url
            if not draft["description"]:
                draft["description"] = f"Configured from {source_url}"

        if fetch_note:
            draft["fetch_note"] = fetch_note

        if draft.get("command"):
            args_str = " ".join(draft.get("args") or [])
            invocation = f"{draft['command']} {args_str}".strip()
            env_keys = ", ".join(draft["env"].keys()) if draft.get("env") else "None"
            src_line = f"\n- **Source**: {draft['source_url']}" if draft.get("source_url") else ""
            reply = (
                f"Prepared **MCP server setup** for `{draft['name'] or draft['id']}` (`{draft['id']}`):\n"
                f"- **Command**: `{invocation}`\n"
                f"- **Environment keys**: `{env_keys}`{src_line}\n\n"
                "Click **Confirm** below (or reply **Proceed**) to register and inspect this server in **MCP**, or **Dismiss** to cancel."
            )
            return draft, reply

        if draft.get("url"):
            header_keys = ", ".join(draft["headers"].keys()) if draft.get("headers") else "None"
            reply = (
                f"Prepared **Remote MCP server setup** for `{draft['name'] or draft['id']}` (`{draft['id']}`):\n"
                f"- **Transport**: `{draft.get('transport', 'http')}`\n"
                f"- **URL**: `{draft['url']}`\n"
                f"- **Header keys**: `{header_keys}`\n\n"
                "Click **Confirm** below (or reply **Proceed**) to register and inspect this server in **MCP**, or **Dismiss** to cancel."
            )
            return draft, reply

        reason = f" ({fetch_note})" if fetch_note else ""
        src_hint = f" from {source_url}" if source_url else ""
        reply = (
            f"Prepared **MCP server setup** ({summary}), but no runnable MCP command (`npx`, `uvx`, or `mcpServers` JSON) "
            f"could be extracted automatically{src_hint}{reason}.\n\n"
            "To proceed:\n"
            "- Paste the `mcpServers` JSON or launch command (`npx ...` / `uvx ...`) here, **or**\n"
            "- Click **Confirm** below (or reply **Proceed**) to open **MCP → Add server** and configure it directly."
        )
        return draft, reply

    async def _try_handle_pending_draft_reply(
        self,
        conv: Conversation,
        user_msg: ConversationMessage,
        scrubbed_content: str,
        background_tasks: BackgroundTasks | None = None,
    ) -> tuple[ConversationMessage, ConversationWorkItem] | None:
        """Resolve 'Proceed'/'Cancel' replies or pasted MCP config against a pending draft."""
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
        if normalized in self._CONFIRM_PHRASES:
            updated, status_msg = await self.confirm_work_item(
                conv.conversation_id,
                pending.work_item_id,
                approved=True,
                background_tasks=background_tasks,
            )
            return (status_msg or user_msg), updated

        if normalized in self._REJECT_PHRASES:
            updated, status_msg = await self.confirm_work_item(
                conv.conversation_id,
                pending.work_item_id,
                approved=False,
                background_tasks=background_tasks,
            )
            return (status_msg or user_msg), updated

        if pending.intent == WorkItemIntent.MCP_ONBOARD:
            mcp_draft_existing = (pending.routing or {}).get("mcp_draft") or {}
            existing_target = mcp_draft_existing.get("command") or mcp_draft_existing.get("url")
            if not existing_target:
                source_url = mcp_draft_existing.get("source_url") or None
                updated_draft = self._parse_mcp_draft_from_text(scrubbed_content, source_url=source_url)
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
                        self._persist_atomic(conv)
                    return assistant_msg, pending

        return None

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

        # Resolve conversational confirmation ('Proceed'/'Cancel') or follow-up config against pending draft
        handled_pending = await self._try_handle_pending_draft_reply(
            conv, user_msg, scrubbed_content, background_tasks=background_tasks
        )
        if handled_pending is not None:
            return handled_pending

        # 1. Classify Intent
        recent_ctx = self._build_recent_classifier_context(conv)
        classification = await self.intent_classifier.classify(
            scrubbed_content, mode=mode, model=model_override, recent_context=recent_ctx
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
            messages_payload = self._build_answer_messages(
                conv,
                mode=mode,
                target_model=target_model,
                current_query=scrubbed_content,
            )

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
                    task_id = agent_task.task_id
                    created_work_item.target_id = task_id
                except Exception as exc:
                    logger.warning("Failed to start background task for work item: %s", exc)
                    dispatch_err = str(exc)
                    created_work_item.status = WorkItemStatus.FAILED
                    created_work_item.summary += f" (Creation failed: {exc})"
            else:
                created_work_item.status = WorkItemStatus.DRAFT
                created_work_item.authorization_state = AuthorizationState.CONFIRMATION_NEEDED

            reply_text = self._apply_task_dispatch_feedback(
                created_work_item, classification.summary, agent_task, dispatch_err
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
            routing_data: dict[str, Any] | None = None
            if classification.intent == WorkItemIntent.MCP_ONBOARD:
                mcp_draft, reply_text = await self._prepare_mcp_onboard_draft(
                    scrubbed_content, classification.summary
                )
                routing_data = {"mcp_draft": mcp_draft}
                if mcp_draft.get("command"):
                    classification.summary = f"MCP setup: {mcp_draft.get('name') or mcp_draft.get('id')}"
            else:
                reply_text = (
                    f"Prepared **{classification.summary}**.\n\n"
                    "Click **Confirm** below (or reply **Proceed**) to continue, or **Dismiss** to cancel."
                )

            created_work_item = ConversationWorkItem(
                conversation_id=conversation_id,
                source_message_id=user_msg.message_id,
                intent=classification.intent,
                target_module=target_module,
                summary=classification.summary,
                routing=routing_data,
                status=WorkItemStatus.DRAFT,
                authorization_state=AuthorizationState.CONFIRMATION_NEEDED,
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
            self._index_conversation_safe(conv)

        return assistant_msg, created_work_item

    def _apply_task_dispatch_feedback(
        self,
        work_item: ConversationWorkItem,
        summary: str,
        agent_task: Any,
        error_text: str | None,
    ) -> str:
        """Populate clear progress/queue metadata and user-facing reply text for a dispatched task."""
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
        return (
            f"Working on {summary}...\n\n"
            "Your response will appear here as soon as it is ready."
        )

    @staticmethod
    def _build_recent_classifier_context(conv: Conversation) -> str:
        """Build a brief summary of the last 3 turns (excluding the current one) for intent classification."""
        prior = conv.messages[:-1][-3:]
        if not prior:
            return ""
        lines = []
        for m in prior:
            clean = re.sub(r"<think>.*?</think>\s*", "", m.content, flags=re.DOTALL).strip()
            if clean:
                lines.append(f"{m.role}: {clean[:200]}")
        return "\n".join(lines)

    def _build_live_awareness_block(
        self,
        conv: Conversation,
        mode: ChatMode = ChatMode.AUTO,
        target_model: str | None = None,
    ) -> str:
        """Assemble live runtime awareness (mode, model, tools, skills, MCP servers, active work)."""
        lines = [
            "[LIVE NEXORA STATE]",
            f"- Mode: {mode.value} ({'conversational answer turn' if mode == ChatMode.ANSWER_ONLY else 'active'})",
            f"- Model: {target_model or 'local GGUF'}",
            f"- Workspace: {self.settings.get_workspace_dir()}",
        ]

        try:
            registry = getattr(getattr(getattr(self.task_manager, "orchestrator", None), "planner", None), "registry", None)
            if registry is not None and callable(getattr(registry, "get_specs", None)):
                specs = registry.get_specs()
                lines.append(f"- Built-in/registered tools: {len(specs)} available")
        except Exception:
            pass

        try:
            skill_mgr = getattr(self.skill_importer, "manager", None)
            if skill_mgr is not None and callable(getattr(skill_mgr, "list_skills", None)):
                enabled_skills = skill_mgr.list_skills(enabled_only=True)
                sample_ids = ", ".join(s.id for s in enabled_skills[:12])
                more = f" (+{len(enabled_skills) - 12} more)" if len(enabled_skills) > 12 else ""
                lines.append(f"- Enabled skills ({len(enabled_skills)}): {sample_ids}{more}" if enabled_skills else "- Enabled skills: 0")
        except Exception:
            pass

        try:
            mcp_reg = getattr(self.mcp_onboarding, "registry", None)
            if mcp_reg is not None and callable(getattr(mcp_reg, "list_servers", None)):
                servers = mcp_reg.list_servers()
                if servers:
                    srv_desc = ", ".join(
                        f"{s.config.id} ({s.config.transport}, {s.status.value}, {len(s.advertised_tools)} tools)"
                        for s in servers[:10]
                    )
                    lines.append(f"- MCP servers ({len(servers)}): {srv_desc}")
                else:
                    lines.append("- MCP servers: none registered yet")
        except Exception:
            pass

        if conv.work_items:
            recent_wi = [
                f"{w.intent.value} '{w.summary}' [{w.status.value}: {w.progress_label or f'{w.progress_percent}%'}]"
                for w in conv.work_items[-3:]
            ]
            lines.append("- Conversation work items: " + "; ".join(recent_wi))

        if self.rag_service is not None:
            try:
                rag_st = self.rag_service.get_status()
                lines.append(
                    f"- RAG knowledge index: {rag_st.document_count} documents, {rag_st.chunk_count} searchable chunks"
                )
            except Exception:
                pass

        return "\n".join(lines)

    def _build_answer_messages(
        self,
        conv: Conversation,
        mode: ChatMode = ChatMode.AUTO,
        target_model: str | None = None,
        current_query: str = "",
    ) -> list[ChatMessage]:
        """Build system + live awareness + RAG/memory recall + recent-turn context messages."""
        system_content = f"{DEFAULT_CHAT_SYSTEM_INSTRUCTION}\n\n{self._build_live_awareness_block(conv, mode=mode, target_model=target_model)}"
        messages_payload = [ChatMessage(role="system", content=system_content)]

        query_text = current_query.strip()
        if not query_text:
            last_user = next((m for m in reversed(conv.messages) if m.role == "user"), None)
            query_text = last_user.content if last_user else ""

        if self.memory_service is not None and query_text:
            try:
                mem_ctx = self.memory_service.format_planner_prompt_context(query_text)
                if mem_ctx:
                    messages_payload.append(ChatMessage(role="system", content=mem_ctx))
            except Exception as exc:
                logger.debug("Memory recall skipped in chat context: %s", exc)

        if self.rag_service is not None and (query_text or len(conv.messages) > 6):
            try:
                rag_ctx = self.rag_service.format_conversation_context(
                    conv=conv,
                    query_text=query_text,
                    recent_window=6,
                    max_tokens=1200,
                )
                if rag_ctx:
                    messages_payload.append(ChatMessage(role="system", content=rag_ctx))
                if query_text and hasattr(self.rag_service, "format_capability_guidance"):
                    cap_ctx = self.rag_service.format_capability_guidance(
                        query_text, max_tools=5, max_mcp=2, max_tokens=400
                    )
                    if cap_ctx:
                        messages_payload.append(ChatMessage(role="system", content=cap_ctx))
            except Exception as exc:
                logger.debug("RAG recall skipped in chat context: %s", exc)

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
            clean_content = re.sub(r"<think>.*?</think>\s*", "", m.content, flags=re.DOTALL).strip() or m.content
            messages_payload.append(ChatMessage(role=m.role, content=clean_content))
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

        handled_pending = await self._try_handle_pending_draft_reply(
            conv, user_msg, scrubbed_content, background_tasks=background_tasks
        )
        if handled_pending is not None:
            pending_msg, pending_item = handled_pending
            yield {"type": "work_item", "work_item": pending_item.model_dump(mode="json")}
            yield {"type": "token", "delta": pending_msg.content}
            yield {
                "type": "done",
                "message": pending_msg.model_dump(mode="json"),
                "work_item": pending_item.model_dump(mode="json"),
                "conversation_title": conv.title,
            }
            return

        recent_ctx = self._build_recent_classifier_context(conv)
        classification = await self.intent_classifier.classify(
            scrubbed_content, mode=mode, model=model_override, recent_context=recent_ctx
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
                        created_work_item.target_id = agent_task.task_id
                    except Exception as exc:
                        dispatch_err = str(exc)
                        created_work_item.status = WorkItemStatus.FAILED
                        created_work_item.summary += f" (Creation failed: {exc})"
                else:
                    created_work_item.status = WorkItemStatus.DRAFT
                    created_work_item.authorization_state = AuthorizationState.CONFIRMATION_NEEDED
                reply_text = self._apply_task_dispatch_feedback(
                    created_work_item, classification.summary, agent_task, dispatch_err
                )
            else:
                module_map = {
                    WorkItemIntent.SKILL_IMPORT: "skills",
                    WorkItemIntent.MCP_ONBOARD: "mcp",
                    WorkItemIntent.DESKTOP_VISION: "vision",
                    WorkItemIntent.SCHEDULE: "scheduler",
                }
                routing_data = None
                if classification.intent == WorkItemIntent.MCP_ONBOARD:
                    mcp_draft, reply_text = await self._prepare_mcp_onboard_draft(
                        scrubbed_content, classification.summary
                    )
                    routing_data = {"mcp_draft": mcp_draft}
                    if mcp_draft.get("command"):
                        classification.summary = f"MCP setup: {mcp_draft.get('name') or mcp_draft.get('id')}"
                else:
                    reply_text = (
                        f"Prepared **{classification.summary}**.\n\n"
                        "Click **Confirm** below (or reply **Proceed**) to continue, or **Dismiss** to cancel."
                    )

                created_work_item = ConversationWorkItem(
                    conversation_id=conversation_id,
                    source_message_id=user_msg.message_id,
                    intent=classification.intent,
                    target_module=module_map.get(classification.intent, "tasks"),
                    summary=classification.summary,
                    routing=routing_data,
                    status=WorkItemStatus.DRAFT,
                    authorization_state=AuthorizationState.CONFIRMATION_NEEDED,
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
                self._index_conversation_safe(conv)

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
            messages_payload = self._build_answer_messages(
                conv,
                mode=mode,
                target_model=target_model,
                current_query=scrubbed_content,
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
            async with self._lock:
                if conv.title in ("New Conversation", "Conversation", ""):
                    dynamic_title = self._derive_dynamic_title(scrubbed_content, classification.summary)
                    if dynamic_title:
                        conv.title = dynamic_title
                conv.messages.append(assistant_msg)
                conv.updated_at = assistant_msg.created_at
                self._persist_atomic(conv)
                self._index_conversation_safe(conv)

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
                        queue_if_busy=True,
                    )
                    item.target_id = agent_task.task_id
                    item.status = WorkItemStatus.RUNNING
                    item.authorization_state = AuthorizationState.APPROVED
                    item.progress_percent = 5
                    reply_text = self._apply_task_dispatch_feedback(item, item.summary, agent_task, None)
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
                mcp_draft = (item.routing or {}).get("mcp_draft") if isinstance(item.routing, dict) else {}
                if not isinstance(mcp_draft, dict):
                    mcp_draft = {}
                command = str(extra.get("command") or mcp_draft.get("command") or "").strip()
                url = str(extra.get("url") or mcp_draft.get("url") or "").strip()
                transport = str(extra.get("transport") or mcp_draft.get("transport") or ("http" if url and not command else "stdio")).strip().lower()
                if transport not in ("stdio", "http", "sse"):
                    transport = "http" if url and not command else "stdio"
                if self.mcp_onboarding and (command or url):
                    from backend.app.mcp.models import McpServerConfig

                    raw_server_id = str(
                        extra.get("server_id") or mcp_draft.get("id") or f"mcp_{item.work_item_id[-6:]}"
                    )
                    server_id = self._slugify_server_id(raw_server_id, f"mcp_{item.work_item_id[-6:]}")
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
                    reply_text = (
                        f"Registered MCP server `{config.id}` (`{invocation}`).\n"
                        f"Fingerprint: `{fp_short}`. Open **MCP → Servers** to approve and connect."
                    )
                else:
                    item.status = WorkItemStatus.AWAITING_CONFIRMATION
                    item.authorization_state = AuthorizationState.APPROVED
                    item.progress_label = "Configure in MCP workspace"
                    src_url = mcp_draft.get("source_url") or ""
                    src_note = f" for {src_url}" if src_url else ""
                    reply_text = (
                        f"Open **MCP → Add server** to enter the command and arguments{src_note}, "
                        "then click **Inspect** and **Approve & add**."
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
            self._index_conversation_safe(conv)

        return item, status_msg
