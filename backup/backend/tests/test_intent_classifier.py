"""Unit tests for model-driven IntentClassifier and dynamic mode/confidence handling."""

import json
import pytest

from backend.app.core.config import Settings
from backend.app.core.guard import InferenceGuard
from backend.app.conversation.intent_classifier import IntentClassifier
from backend.app.models.chat import ChatMessage, ChatRequest, ChatResponse
from backend.app.models.conversation import ChatMode, WorkItemIntent
from backend.tests.conftest import FakeLocalModelService


@pytest.mark.asyncio
async def test_classifier_uses_model_output_dynamically(tmp_path):
    settings = Settings(MODELS_DIR=str(tmp_path / "models"))
    observed_prompts: list[str] = []

    def handler(req: ChatRequest) -> ChatResponse:
        user_msg = req.messages[-1].content
        observed_prompts.append(user_msg)
        if "nexora" in user_msg.lower():
            payload = {"intent": "answer", "summary": "NEXORA capabilities", "confidence": 0.98}
        elif "import" in user_msg.lower():
            payload = {"intent": "skill_import", "summary": "Import skill package", "confidence": 0.95}
        else:
            payload = {"intent": "task", "summary": "Create workspace file", "confidence": 0.92}
        return ChatResponse(
            message=ChatMessage(role="assistant", content=json.dumps(payload)),
            model="qwen3.5-2b.gguf",
            done=True,
        )

    fake = FakeLocalModelService(settings=settings, installed=["qwen3.5-2b.gguf"], chat_handler=handler)
    classifier = IntentClassifier(model_service=fake, guard=InferenceGuard())

    res1 = await classifier.classify("So what can nexora do", mode=ChatMode.AUTO)
    assert res1.intent == WorkItemIntent.ANSWER
    assert res1.summary == "NEXORA capabilities"

    res2 = await classifier.classify("Import skill from C:/skills/foo", mode=ChatMode.AUTO)
    assert res2.intent == WorkItemIntent.SKILL_IMPORT

    res3 = await classifier.classify("Create hello.txt", mode=ChatMode.AUTO)
    assert res3.intent == WorkItemIntent.TASK
    assert len(observed_prompts) == 3


@pytest.mark.asyncio
async def test_low_confidence_or_model_failure_defaults_safely_to_answer(tmp_path):
    settings = Settings(MODELS_DIR=str(tmp_path / "models"))
    fake_low = FakeLocalModelService(
        settings=settings,
        installed=["qwen3.5-2b.gguf"],
        chat_handler=lambda _req: ChatResponse(
            message=ChatMessage(
                role="assistant",
                content=json.dumps({"intent": "skill_import", "summary": "Uncertain", "confidence": 0.45}),
            ),
            model="qwen3.5-2b.gguf",
            done=True,
        ),
    )
    classifier = IntentClassifier(model_service=fake_low, guard=InferenceGuard())
    assert (await classifier.classify("Anything ambiguous")).intent == WorkItemIntent.ANSWER

    # When no model is installed at all, classifier falls back safely to ANSWER
    fake_empty = FakeLocalModelService(settings=settings, installed=[])
    classifier_empty = IntentClassifier(model_service=fake_empty, guard=InferenceGuard())
    assert (await classifier_empty.classify("Hello there")).intent == WorkItemIntent.ANSWER


@pytest.mark.asyncio
async def test_explicit_mode_overrides_bypass_classifier_model(tmp_path):
    settings = Settings(MODELS_DIR=str(tmp_path / "models"))
    fake = FakeLocalModelService(settings=settings, installed=[])
    classifier = IntentClassifier(model_service=fake, guard=InferenceGuard())

    assert (await classifier.classify("anything", mode=ChatMode.ANSWER_ONLY)).intent == WorkItemIntent.ANSWER
    assert (await classifier.classify("anything", mode=ChatMode.TASK)).intent == WorkItemIntent.TASK
    assert (await classifier.classify("anything", mode=ChatMode.RESEARCH)).intent == WorkItemIntent.RESEARCH
    assert (await classifier.classify("anything", mode=ChatMode.DESKTOP_VISION)).intent == WorkItemIntent.DESKTOP_VISION
    assert (await classifier.classify("anything", mode=ChatMode.SCHEDULE)).intent == WorkItemIntent.SCHEDULE
