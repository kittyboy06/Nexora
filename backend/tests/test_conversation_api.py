"""Integration tests for Phase 15 Conversation REST API and Intent Routing."""

import asyncio
import json
import httpx
from httpx import ASGITransport
import pytest

from backend.app.api.dependencies import get_local_model_service
from backend.app.core.config import get_settings
from backend.app.core.exceptions import InferenceTimeoutException
from backend.app.main import create_app
from backend.app.models.chat import ChatMessage, ChatRequest, ChatResponse
from backend.tests.conftest import FakeLocalModelService


@pytest.mark.asyncio
async def test_conversation_lifecycle_and_modes():
    app = create_app()
    settings = get_settings()

    def chat_handler(req: ChatRequest) -> ChatResponse:
        joined = " ".join(m.content for m in req.messages)
        user_last = req.messages[-1].content.lower()
        if "intent classifier" in joined.lower():
            if "sqlite wal" in user_last:
                payload = {"intent": "answer", "summary": "SQLite WAL checkpointing", "confidence": 0.96}
            elif "hi!" in user_last:
                payload = {"intent": "answer", "summary": "Greeting", "confidence": 0.99}
            else:
                payload = {"intent": "answer", "summary": "Conversational reply", "confidence": 0.95}
            return ChatResponse(
                message=ChatMessage(role="assistant", content=json.dumps(payload)),
                model="mock-model.gguf",
                done=True,
            )
        if "autonomous task planner" in joined.lower():
            plan_payload = {
                "plan_id": "plan_test1",
                "goal": "Research local LLM benchmarks",
                "steps": [
                    {
                        "step_id": 1,
                        "description": "Search for local LLM benchmarks",
                        "tool_call": {
                            "tool_name": "web_search",
                            "arguments": {"query": "local LLM benchmarks", "max_results": 3},
                        },
                        "dependencies": [],
                    }
                ],
            }
            return ChatResponse(
                message=ChatMessage(role="assistant", content=json.dumps(plan_payload)),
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
        if hasattr(app.state, "task_manager") and hasattr(app.state.task_manager, "orchestrator"):
            app.state.task_manager.orchestrator.planner.model_service = fake_service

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
            research_task_id = res_body["work_item"]["target_id"]
            assert research_task_id is not None and research_task_id.startswith("task_")
            assert res_body["work_item"]["status"] in ("running", "waiting_approval", "completed", "failed")

            task_res = await client.get(f"/api/agent/tasks/{research_task_id}")
            assert task_res.status_code == 200
            assert task_res.json()["task"]["task_id"] == research_task_id

            sec_res = await client.post(
                f"/api/conversations/{conv_id}/messages",
                json={"content": "My secret is sk-abcdef1234567890abcdef123456", "mode": "answer_only"},
            )
            assert sec_res.status_code == 200
            conv_updated = (await client.get(f"/api/conversations/{conv_id}")).json()["conversation"]
            last_user_msg = [m for m in conv_updated["messages"] if m["role"] == "user"][-1]
            assert "sk-" not in last_user_msg["content"]
            assert "[REDACTED_SECRET]" in last_user_msg["content"]

            # Verify get_conversation syncs linked task status from StateManager
            from backend.app.models.agent import TaskStatus
            from backend.app.models.conversation import WorkItemStatus

            task_obj = await app.state.task_manager.state_manager.get_task(research_task_id)
            task_obj.status = TaskStatus.PLANNING
            app.state.task_manager.state_manager._persist_atomic(task_obj)
            conv_mem = await app.state.conversation_service.get_conversation(conv_id)
            for wi in conv_mem.work_items:
                if wi.target_id == research_task_id:
                    wi.status = WorkItemStatus.RUNNING
                    wi.progress_percent = 5
                    wi.result_summary = None

            planning_conv = (await client.get(f"/api/conversations/{conv_id}")).json()["conversation"]
            planning_wi = next(w for w in planning_conv["work_items"] if w["target_id"] == research_task_id)
            assert planning_wi["status"] == "running"
            assert planning_wi["progress_percent"] == 22
            assert planning_wi["progress_label"] == "Planning steps..."

            task_obj.status = TaskStatus.COMPLETED
            task_obj.result_summary = "Benchmark summary"
            app.state.task_manager.state_manager._persist_atomic(task_obj)

            synced_conv = (await client.get(f"/api/conversations/{conv_id}")).json()["conversation"]
            synced_wi = next(w for w in synced_conv["work_items"] if w["target_id"] == research_task_id)
            assert synced_wi["status"] == "completed"
            assert synced_wi["progress_percent"] == 100
            assert synced_wi["result_summary"] == "Benchmark summary"

            del_res = await client.delete(f"/api/conversations/{conv_id}")
            assert del_res.status_code == 200
            assert del_res.json()["status"] == "ok"

            # 7. Dynamic conversation title skips pure greetings and updates on first substantive message
            dyn_conv = (await client.post("/api/conversations", json={})).json()["conversation"]
            dyn_id = dyn_conv["conversation_id"]
            assert dyn_conv["title"] == "New Conversation"

            greet_res = await client.post(
                f"/api/conversations/{dyn_id}/messages",
                json={"content": "hi!", "mode": "auto"},
            )
            assert greet_res.status_code == 200
            assert greet_res.json()["conversation_title"] == "New Conversation"

            topic_res = await client.post(
                f"/api/conversations/{dyn_id}/messages",
                json={"content": "Can you explain how SQLite WAL checkpointing works?", "mode": "auto"},
            )
            assert topic_res.status_code == 200
            assert topic_res.json()["conversation_title"] == "SQLite WAL checkpointing"
            await client.delete(f"/api/conversations/{dyn_id}")


async def _create_test_conv(client: httpx.AsyncClient) -> str:
    resp = await client.post("/api/conversations", json={"title": "Error Guard Test"})
    assert resp.status_code == 201
    return resp.json()["conversation"]["conversation_id"]


@pytest.mark.asyncio
async def test_conversation_message_validation_error_empty_content(app_with_mock_models):
    app, _ = app_with_mock_models()
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        conv_id = await _create_test_conv(client)
        try:
            resp = await client.post(f"/api/conversations/{conv_id}/messages", json={"content": ""})
            assert resp.status_code == 422
            assert resp.json()["error"]["code"] == "VALIDATION_ERROR"
        finally:
            await client.delete(f"/api/conversations/{conv_id}")


@pytest.mark.asyncio
async def test_conversation_no_models_installed_returns_404(app_with_mock_models):
    app, _ = app_with_mock_models(installed=[])
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        conv_id = await _create_test_conv(client)
        try:
            resp = await client.post(
                f"/api/conversations/{conv_id}/messages",
                json={"content": "Ping", "mode": "answer_only"},
            )
            assert resp.status_code == 404
            assert resp.json()["error"]["code"] == "MODEL_NOT_INSTALLED"
        finally:
            await client.delete(f"/api/conversations/{conv_id}")


@pytest.mark.asyncio
async def test_conversation_model_not_found_returns_404(app_with_mock_models):
    app, _ = app_with_mock_models(installed=["different-model.gguf"])
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        conv_id = await _create_test_conv(client)
        try:
            resp = await client.post(
                f"/api/conversations/{conv_id}/messages",
                json={"content": "Ping", "mode": "answer_only", "model_override": "missing-model.gguf"},
            )
            assert resp.status_code == 404
            assert resp.json()["error"]["code"] == "MODEL_NOT_FOUND"
        finally:
            await client.delete(f"/api/conversations/{conv_id}")


@pytest.mark.asyncio
async def test_conversation_inference_timeout_returns_504(app_with_mock_models):
    def timeout_handler(_req):
        raise InferenceTimeoutException(timeout_seconds=2.0)

    app, _ = app_with_mock_models(chat_handler=timeout_handler)
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        conv_id = await _create_test_conv(client)
        try:
            resp = await client.post(
                f"/api/conversations/{conv_id}/messages",
                json={"content": "Long task", "mode": "answer_only"},
            )
            assert resp.status_code == 504
            assert resp.json()["error"]["code"] == "INFERENCE_TIMEOUT"
        finally:
            await client.delete(f"/api/conversations/{conv_id}")


@pytest.mark.asyncio
async def test_conversation_concurrency_busy_returns_503(app_with_mock_models):
    async def slow_handler(_req):
        await asyncio.sleep(0.3)
        return ChatResponse(
            message=ChatMessage(role="assistant", content="Finished"),
            model="qwen3.5-9b-q4_k_m.gguf",
            done=True,
        )

    app, _ = app_with_mock_models(chat_handler=slow_handler)
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        conv_id = await _create_test_conv(client)
        try:
            payload = {"content": "Concurrent 1", "mode": "answer_only"}
            res1, res2 = await asyncio.gather(
                client.post(f"/api/conversations/{conv_id}/messages", json=payload),
                client.post(f"/api/conversations/{conv_id}/messages", json=payload),
            )
            statuses = [res1.status_code, res2.status_code]
            assert 200 in statuses
            assert 503 in statuses
            busy_res = res1 if res1.status_code == 503 else res2
            assert busy_res.json()["error"]["code"] == "INFERENCE_BUSY"
        finally:
            await client.delete(f"/api/conversations/{conv_id}")
