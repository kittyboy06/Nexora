"""Model-driven intent classifier distinguishing conversational queries from operational goals."""

from __future__ import annotations

import logging

from typing import Any

from backend.app.cache.models import CacheNamespace
from backend.app.cache.store import make_cache_key
from backend.app.core.guard import InferenceGuard
from backend.app.core.json_utils import extract_json_object
from backend.app.models.chat import ChatMessage, ChatRequest
from backend.app.models.conversation import ChatMode, WorkItemIntent
from backend.app.services.model_provider import ModelProvider

logger = logging.getLogger("nexora.conversation.intent")

CLASSIFIER_SYSTEM_PROMPT = (
    "You are NEXORA's intent classifier. Classify the user message into exactly one intent and output JSON ONLY.\n"
    "Intents:\n"
    "- answer: pure general-knowledge questions, greetings, explanations, follow-ups about earlier chat messages, or concept discussions needing no new local file edits, terminal runs, or live web.\n"
    "- task: commands to read/list/create/edit/delete/ingest local files (including large files via rag_ingest_file or file_read_chunk), search indexed knowledge (rag_query), run scripts/terminal commands, inspect Windows apps, query memory, list installed skills or MCP servers, or run multi-step workflows.\n"
    "- research: requests to search the live public internet / web or fetch https:// URLs. (Do NOT classify local file or installed software searches as 'research'.)\n"
    "- skill_import: requests to import, paste, or preview a NEW Markdown skill package.\n"
    "- mcp_onboard: requests to register, configure, install, or connect a NEW external MCP server command. (Simply listing existing skills or MCP servers is 'task'.)\n"
    "- desktop_vision: requests to inspect or automate GUI windows/elements on the screen.\n"
    "- schedule: requests to set up recurring, interval, or cron background jobs.\n\n"
    "Output JSON ONLY:\n"
    '{"intent": "answer", "summary": "brief 2-5 word topic title (use \'Greeting\' for pure greetings)", "confidence": 0.95}'
)


class IntentClassificationResult:
    def __init__(self, intent: WorkItemIntent, summary: str, confidence: float = 1.0):
        self.intent = intent
        self.summary = summary
        self.confidence = confidence


class IntentClassifier:
    """Classifies user messages dynamically using the local AI model."""

    def __init__(
        self,
        model_service: ModelProvider,
        guard: InferenceGuard,
        cache_service: Any = None,
        cache_ttl_seconds: float = 1800.0,
    ):
        self.model_service = model_service
        self.guard = guard
        self.cache_service = cache_service
        self.cache_ttl_seconds = cache_ttl_seconds

    async def classify(
        self,
        prompt: str,
        mode: ChatMode = ChatMode.AUTO,
        model: str | None = None,
        recent_context: str = "",
    ) -> IntentClassificationResult:
        """Classify user prompt dynamically via the local model while respecting explicit mode overrides."""
        # 1. Explicit Mode Overrides
        if mode == ChatMode.ANSWER_ONLY:
            return IntentClassificationResult(WorkItemIntent.ANSWER, "Conversational answer requested")
        if mode == ChatMode.TASK:
            return IntentClassificationResult(WorkItemIntent.TASK, f"Execute task: {prompt[:80]}")
        if mode == ChatMode.RESEARCH:
            return IntentClassificationResult(WorkItemIntent.RESEARCH, f"Web research: {prompt[:80]}")
        if mode == ChatMode.DESKTOP_VISION:
            return IntentClassificationResult(WorkItemIntent.DESKTOP_VISION, f"Desktop automation: {prompt[:80]}")
        if mode == ChatMode.SCHEDULE:
            return IntentClassificationResult(WorkItemIntent.SCHEDULE, f"Schedule workflow: {prompt[:80]}")

        # 2. Dynamic Model-Driven Classification (with deterministic LLM response cache)
        try:
            target_model = model or await self.model_service.resolve_active_model()
            cache_key = None
            if self.cache_service is not None:
                cache_key = make_cache_key(
                    "intent_classify",
                    target_model,
                    mode.value,
                    prompt.strip(),
                    recent_context.strip(),
                )
                cached = self.cache_service.get(CacheNamespace.LLM_RESPONSE, cache_key)
                if isinstance(cached, dict):
                    c_intent = str(cached.get("intent", "answer"))
                    c_summary = str(cached.get("summary") or prompt[:80])
                    c_conf = float(cached.get("confidence", 0.8))
                    for intent_enum in WorkItemIntent:
                        if intent_enum.value == c_intent:
                            return IntentClassificationResult(intent_enum, c_summary, c_conf)

            classifier_input = (
                f"Recent conversation context:\n{recent_context}\n\nLatest user message:\n{prompt}"
                if recent_context.strip()
                else prompt
            )
            async with self.guard.acquire():
                resp = await self.model_service.generate_chat(
                    ChatRequest(
                        model=target_model,
                        temperature=0.0,
                        messages=[
                            ChatMessage(
                                role="system",
                                content=CLASSIFIER_SYSTEM_PROMPT + "\nOutput ONLY the JSON object immediately.",
                            ),
                            ChatMessage(role="user", content=classifier_input),
                        ],
                    )
                )
            data = extract_json_object(resp.message.content)
            intent_str = str(data.get("intent", "answer")).casefold().strip()
            summary = str(data.get("summary") or prompt[:80]).strip()
            confidence = float(data.get("confidence", 0.8))

            for intent_enum in WorkItemIntent:
                if intent_enum.value == intent_str:
                    final_intent = (
                        WorkItemIntent.ANSWER
                        if (intent_enum != WorkItemIntent.ANSWER and confidence < 0.70)
                        else intent_enum
                    )
                    if self.cache_service is not None and cache_key is not None:
                        self.cache_service.set(
                            CacheNamespace.LLM_RESPONSE,
                            cache_key,
                            {
                                "intent": final_intent.value,
                                "summary": summary,
                                "confidence": confidence,
                            },
                            ttl_seconds=self.cache_ttl_seconds,
                        )
                    return IntentClassificationResult(final_intent, summary, confidence)
        except Exception as exc:
            logger.debug("Model-driven intent classification fell back to answer: %s", exc)

        # 3. Safe Fail-Closed Default: Answer in chat without spawning unrequested work items
        return IntentClassificationResult(WorkItemIntent.ANSWER, prompt[:80].strip(), confidence=0.5)
