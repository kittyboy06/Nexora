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
        user_last = req.messages[-1].content.lower()
        if "intent classifier" in joined.lower():
            if "hi!" in user_last:
                payload = {"intent": "answer", "summary": "Greeting", "confidence": 0.99}
            elif "sqlite wal" in user_last:
                payload = {"intent": "answer", "summary": "SQLite WAL checkpointing", "confidence": 0.96}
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
