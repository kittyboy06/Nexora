"""Tests for Phase 15 streaming chat, generation cancellation, export, and cross-module work-item dispatch."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from fastapi.testclient import TestClient
import pytest

from backend.app.api.dependencies import get_conversation_service
from backend.app.conversation.intent_classifier import IntentClassifier
from backend.app.core.config import Settings
from backend.app.core.guard import InferenceGuard
from backend.app.main import create_app
from backend.app.models.chat import ChatMessage, ChatResponse
from backend.app.models.conversation import (
    AuthorizationState,
    ChatMode,
    ConversationWorkItem,
    WorkItemIntent,
    WorkItemStatus,
)
from backend.app.services.conversation_service import ConversationService


class _FakeStreamingModelService:
    async def list_models(self):
        return []

    async def resolve_active_model(self) -> str:
        return "test-gguf.gguf"

    def model_matches(self, target: str, available_models: list[str]) -> bool:
        return target in available_models

    async def generate_chat(self, request):
        return ChatResponse(
            message=ChatMessage(role="assistant", content='{"intent":"answer","confidence":0.95,"summary":"General question"}'),
            model="test-gguf.gguf",
            done=True,
        )

    async def stream_chat(self, request, cancel_event: asyncio.Event | None = None):
        for token in ["Hello", " from", " GGUF", " stream!"]:
            if cancel_event is not None and cancel_event.is_set():
                break
            await asyncio.sleep(0.01)
            yield token


@pytest.fixture
def isolated_conv_service(tmp_path):
    settings = Settings(CONVERSATION_DATA_DIR=str(tmp_path / "conversations"))
    guard = InferenceGuard(limit=1)
    model_service = _FakeStreamingModelService()
    classifier = IntentClassifier(model_service=model_service, guard=guard)

    task_manager = MagicMock()
    task_manager.create_and_start_task = AsyncMock(
        return_value=SimpleNamespace(task_id="task_dispatched_1")
    )

    skill_importer = MagicMock()
    skill_importer.import_paste = MagicMock(return_value=SimpleNamespace(skill_id="skill_demo"))

    mcp_onboarding = MagicMock()
    mcp_onboarding.inspect_manifest = MagicMock(return_value=SimpleNamespace(fingerprint="fp_1234567890abcdef"))

    desktop_service = MagicMock()
    desktop_service.get_active_binding = MagicMock(return_value=SimpleNamespace(hwnd=4242))

    autonomy_controller = MagicMock()
    autonomy_controller.start_session = MagicMock(return_value=SimpleNamespace(session_id="sess_demo"))

    scheduler_service = MagicMock()
    scheduler_service.create_schedule = MagicMock(
        return_value=SimpleNamespace(schedule_id="sched_demo", name="Daily check")
    )

    service = ConversationService(
        settings=settings,
        model_service=model_service,
        guard=guard,
        intent_classifier=classifier,
        task_manager=task_manager,
        skill_importer=skill_importer,
        mcp_onboarding=mcp_onboarding,
        desktop_service=desktop_service,
        autonomy_controller=autonomy_controller,
        scheduler_service=scheduler_service,
    )
    return service


@pytest.mark.asyncio
async def test_stream_user_turn_and_cancel(isolated_conv_service):
    conv = await isolated_conv_service.create_conversation("Stream Test")

    tokens = []
    final_evt = None
    async for evt in isolated_conv_service.stream_user_turn(
        conv.conversation_id, "Hello there", mode=ChatMode.ANSWER_ONLY
    ):
        if evt["type"] == "token":
            tokens.append(evt["delta"])
        elif evt["type"] in ("done", "cancelled"):
            final_evt = evt

    assert "".join(tokens) == "Hello from GGUF stream!"
    assert final_evt is not None
    assert final_evt["type"] == "done"
    assert final_evt["message"]["content"] == "Hello from GGUF stream!"

    # Verify cancel_generation returns False when idle
    assert await isolated_conv_service.cancel_generation(conv.conversation_id) is False


@pytest.mark.asyncio
async def test_confirm_work_item_cross_module_dispatch_and_idempotency(isolated_conv_service):
    conv = await isolated_conv_service.create_conversation("Dispatch Test")

    intents = [
        (WorkItemIntent.SKILL_IMPORT, "skills", {"skill_md": "---\nname: demo\n---\nHello"}),
        (WorkItemIntent.MCP_ONBOARD, "mcp", {"command": "npx", "args": ["-y", "demo-mcp"]}),
        (WorkItemIntent.DESKTOP_VISION, "vision", {"max_actions": 5}),
        (WorkItemIntent.SCHEDULE, "scheduler", {"cron": "0 8 * * *"}),
    ]

    for intent, module, payload in intents:
        wi = ConversationWorkItem(
            conversation_id=conv.conversation_id,
            source_message_id="msg_seed",
            intent=intent,
            target_module=module,
            summary=f"Test {intent.value}",
            status=WorkItemStatus.DRAFT,
            authorization_state=AuthorizationState.CONFIRMATION_NEEDED,
        )
        conv.work_items.append(wi)
        updated, msg = await isolated_conv_service.confirm_work_item(
            conv.conversation_id, wi.work_item_id, approved=True, payload=payload
        )
        assert msg is not None
        assert updated.status != WorkItemStatus.DRAFT

    # Rejection flow
    reject_wi = ConversationWorkItem(
        conversation_id=conv.conversation_id,
        source_message_id="msg_seed",
        intent=WorkItemIntent.SCHEDULE,
        target_module="scheduler",
        summary="Rejected schedule",
        status=WorkItemStatus.DRAFT,
        authorization_state=AuthorizationState.CONFIRMATION_NEEDED,
    )
    conv.work_items.append(reject_wi)
    rejected, rmsg = await isolated_conv_service.confirm_work_item(
        conv.conversation_id, reject_wi.work_item_id, approved=False
    )
    assert rejected.status == WorkItemStatus.CANCELLED
    assert rejected.authorization_state == AuthorizationState.REJECTED
    assert rmsg is not None

    # Idempotency on already cancelled work item
    again, again_msg = await isolated_conv_service.confirm_work_item(
        conv.conversation_id, reject_wi.work_item_id, approved=True
    )
    assert again.status == WorkItemStatus.CANCELLED
    assert again_msg is None


def test_conversation_streaming_cancel_confirm_export_routes(isolated_conv_service):
    app = create_app()
    app.dependency_overrides[get_conversation_service] = lambda: isolated_conv_service

    with TestClient(app) as client:
        create_resp = client.post("/api/conversations", json={"title": "Route Test"})
        assert create_resp.status_code == 201
        conv_id = create_resp.json()["conversation"]["conversation_id"]

        # Stream endpoint
        with client.stream(
            "POST",
            f"/api/conversations/{conv_id}/messages/stream",
            json={"content": "Hi!", "mode": "answer_only"},
        ) as stream_resp:
            assert stream_resp.status_code == 200
            events = []
            for line in stream_resp.iter_lines():
                if line.startswith("data:"):
                    events.append(json.loads(line[5:].strip()))
            assert any(e["type"] == "token" for e in events)
            assert any(e["type"] == "done" for e in events)

        # Cancel endpoint (idle)
        cancel_resp = client.post(f"/api/conversations/{conv_id}/cancel")
        assert cancel_resp.status_code == 200
        assert cancel_resp.json()["status"] == "idle"

        # Export endpoint
        export_resp = client.get(f"/api/conversations/{conv_id}/export")
        assert export_resp.status_code == 200
        assert export_resp.json()["format"] == "markdown"
        assert "Hello from GGUF stream!" in export_resp.json()["content"]
