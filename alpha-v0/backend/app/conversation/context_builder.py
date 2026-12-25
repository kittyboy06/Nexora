"""Builds LLM prompt context, live runtime awareness, and dynamic titles."""

from __future__ import annotations

import logging
import re
from typing import Any

from backend.app.core.config import Settings
from backend.app.core.security_scrubber import scrub_secrets
from backend.app.models.chat import ChatMessage
from backend.app.models.conversation import ChatMode, Conversation

logger = logging.getLogger("nexora.conversation.context")

_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>\s*", re.DOTALL)

DEFAULT_CHAT_SYSTEM_INSTRUCTION = (
    "You are NEXORA, a local-first AI assistant and autonomous Windows control plane running directly on the user's machine. "
    "You have real local capabilities: file & directory operations, terminal command execution, Windows app control, "
    "Markdown Skills, Universal MCP tool servers (stdio and remote HTTP/SSE), web research, isolated Python code sandboxing, "
    "persistent memory, Desktop Vision UI automation, and background scheduling. "
    "Never claim you are 'simulating' or 'lack file/system access'. You are grounded in your live runtime state below. "
    "In Chat mode, answer directly and conversationally using your live state; if the user wants you to execute local actions right now, "
    "let them know they can switch the chat mode dropdown to Auto or Work (or confirm the prepared action)."
)

_GENERIC_TITLES = frozenset({
    "greeting",
    "greetings",
    "conversational reply",
    "conversational inquiry",
    "conversational answer requested",
    "",
})


def strip_thinking_blocks(text: str) -> str:
    """Remove <think>...</think> reasoning blocks while preserving markdown content."""
    return _THINK_BLOCK_RE.sub("", text or "").strip()


class ConversationContextBuilder:
    """Assembles classifier context, live state blocks, answer prompts, and titles."""

    def __init__(
        self,
        settings: Settings,
        *,
        task_manager: Any = None,
        skill_importer: Any = None,
        mcp_onboarding: Any = None,
        rag_service: Any = None,
        memory_service: Any = None,
    ):
        self.settings = settings
        self.task_manager = task_manager
        self.skill_importer = skill_importer
        self.mcp_onboarding = mcp_onboarding
        self.rag_service = rag_service
        self.memory_service = memory_service

    @staticmethod
    def build_recent_classifier_context(conv: Conversation) -> str:
        """Build a brief summary of the last 3 turns (excluding the current one)."""
        prior = conv.messages[:-1][-3:]
        if not prior:
            return ""
        lines: list[str] = []
        for m in prior:
            clean = strip_thinking_blocks(m.content)
            if clean:
                lines.append(f"{m.role}: {clean[:200]}")
        return "\n".join(lines)

    @staticmethod
    def derive_dynamic_title(user_text: str, model_summary: str | None = None) -> str | None:
        """Use the model-generated summary (skipping pure greetings) as the conversation title."""
        candidate = scrub_secrets((model_summary or "").strip()).strip(" .?!\"'")
        lowered = candidate.casefold()
        if lowered in _GENERIC_TITLES:
            if lowered in ("greeting", "greetings"):
                return None
            candidate = scrub_secrets(user_text.strip()).strip(" .?!\"'")

        words = candidate.split()[:6]
        if not words:
            return None
        title = " ".join(words)
        if len(title) > 48:
            title = title[:45].rstrip() + "..."
        return title[0].upper() + title[1:] if len(title) > 1 else title.upper()

    def build_live_awareness_block(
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
                lines.append(f"- Built-in/registered tools: {len(registry.get_specs())} available")
        except Exception:
            pass

        try:
            skill_mgr = getattr(self.skill_importer, "manager", None)
            if skill_mgr is not None and callable(getattr(skill_mgr, "list_skills", None)):
                enabled_skills = skill_mgr.list_skills(enabled_only=True)
                sample_ids = ", ".join(s.id for s in enabled_skills[:12])
                more = f" (+{len(enabled_skills) - 12} more)" if len(enabled_skills) > 12 else ""
                lines.append(
                    f"- Enabled skills ({len(enabled_skills)}): {sample_ids}{more}"
                    if enabled_skills
                    else "- Enabled skills: 0"
                )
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

    def build_answer_messages(
        self,
        conv: Conversation,
        mode: ChatMode = ChatMode.AUTO,
        target_model: str | None = None,
        current_query: str = "",
    ) -> list[ChatMessage]:
        """Build system + live awareness + RAG/memory recall + recent-turn context messages."""
        awareness = self.build_live_awareness_block(conv, mode=mode, target_model=target_model)
        messages_payload = [
            ChatMessage(role="system", content=f"{DEFAULT_CHAT_SYSTEM_INSTRUCTION}\n\n{awareness}")
        ]

        query_text = current_query.strip()
        if not query_text:
            last_user = next((m for m in reversed(conv.messages) if m.role == "user"), None)
            query_text = last_user.content if last_user else ""

        if self.memory_service is not None and query_text:
            try:
                if mem_ctx := self.memory_service.format_planner_prompt_context(query_text):
                    messages_payload.append(ChatMessage(role="system", content=mem_ctx))
            except Exception as exc:
                logger.debug("Memory recall skipped in chat context: %s", exc)

        if self.rag_service is not None and (query_text or len(conv.messages) > 6):
            try:
                if rag_ctx := self.rag_service.format_conversation_context(
                    conv=conv, query_text=query_text, recent_window=6, max_tokens=1200
                ):
                    messages_payload.append(ChatMessage(role="system", content=rag_ctx))
                if query_text and hasattr(self.rag_service, "format_capability_guidance"):
                    if cap_ctx := self.rag_service.format_capability_guidance(
                        query_text, max_tools=5, max_mcp=2, max_tokens=400
                    ):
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
            clean_content = strip_thinking_blocks(m.content) or m.content
            messages_payload.append(ChatMessage(role=m.role, content=clean_content))
        return messages_payload
