"""Integration tests for Phase 15 Conversation REST API and Intent Routing."""

import json
import httpx
from httpx import ASGITransport
import pytest

from backend.app.api.dependencies import get_local_model_service
from backend.app.core.config import get_settings
from backend.app.main import create_app
from backend.app.models.chat import ChatMessage, ChatRequest, ChatResponse
from backend.tests.conftest import FakeLocalModelService


@pytest.mark.asyncio
async def test_conversation_lifecycle_and_modes():
    app = create_app()
    settings = get_settings()

    def chat_handler(req: ChatRequest) -> ChatResponse:
        joined = " ".join(m.content for m in req.messages)
        if "NEXORA's intent classifier" in joined:
            return ChatResponse(
                message=ChatMessage(
                    role="assistant",
                    content=json.dumps({
                        "intent": "answer",
                        "summary": "Conversational reply",
                        "confidence": 0.95,
                    }),
                ),
                model="mock-model.gguf",
                done=True,
            )
        return ChatResponse(
            message=ChatMessage(
                role="assistant",
                content="Hello! I am NEXORA, your local autonomous assistant.",
            ),
            model="mock-model.gguf",
            done=True,
        )

    fake_service = FakeLocalModelService(
        settings=settings,
        installed=["mock-model.gguf"],
        chat_handler=chat_handler,
    )
    app.dependency_overrides[get_local_model_service] = lambda: fake_service

    async with app.router.lifespan_context(app):
        app.state.local_model_service = fake_service
        if hasattr(app.state, "conversation_service"):
            app.state.conversation_service.model_service = fake_service
            app.state.conversation_service.intent_classifier.model_service = fake_service

        async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            create_res = await client.post("/api/conversations", json={"title": "General Inquiries"})
            assert create_res.status_code == 201
            conv_data = create_res.json()["conversation"]
            conv_id = conv_data["conversation_id"]
            assert conv_id.startswith("conv_")
            assert conv_data["title"] == "General Inquiries"

            list_res = await client.get("/api/conversations")
            assert list_res.status_code == 200
            assert any(c["conversation_id"] == conv_id for c in list_res.json()["conversations"])

            msg_res = await client.post(
                f"/api/conversations/{conv_id}/messages",
                json={"content": "Hello, how are you today?", "mode": "auto"},
            )
            assert msg_res.status_code == 200
            body = msg_res.json()
            assert body["message"]["role"] == "assistant"
            assert "NEXORA" in body["message"]["content"]
            assert body["work_item"] is None

            get_res = await client.get(f"/api/conversations/{conv_id}")
            assert get_res.status_code == 200
            conv = get_res.json()["conversation"]
            assert len(conv["messages"]) == 2
            assert len(conv["work_items"]) == 0

            res_msg = await client.post(
                f"/api/conversations/{conv_id}/messages",
                json={"content": "Search the web for local LLM benchmarks", "mode": "research"},
            )
            assert res_msg.status_code == 200
            res_body = res_msg.json()
            assert res_body["work_item"] is not None
            assert res_body["work_item"]["intent"] == "research"
            assert res_body["work_item"]["target_module"] == "research"

            sec_res = await client.post(
                f"/api/conversations/{conv_id}/messages",
                json={"content": "My secret is sk-abcdef1234567890abcdef123456", "mode": "answer_only"},
            )
            assert sec_res.status_code == 200
            conv_updated = (await client.get(f"/api/conversations/{conv_id}")).json()["conversation"]
            last_user_msg = [m for m in conv_updated["messages"] if m["role"] == "user"][-1]
            assert "sk-" not in last_user_msg["content"]
            assert "[REDACTED_SECRET]" in last_user_msg["content"]

            del_res = await client.delete(f"/api/conversations/{conv_id}")
            assert del_res.status_code == 200
            assert del_res.json()["status"] == "ok"
