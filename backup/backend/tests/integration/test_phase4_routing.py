"""Integration Tests for Phase 4: Model Registry, Hybrid Routing, and Diagnostics."""

import asyncio
import json
import httpx
from httpx import ASGITransport
import pytest

from backend.app.api.dependencies import get_local_model_service, get_settings
from backend.app.main import create_app
from backend.app.models.agent import TaskStatus
from backend.app.models.chat import ChatMessage, ChatRequest, ChatResponse
from backend.tests.conftest import FakeLocalModelService


@pytest.mark.asyncio
async def test_phase4_end_to_end_routing_diagnostics(tmp_path):
    """Test full task lifecycle records RouteSelection diagnostics on AgentTask."""
    app = create_app()
    settings = get_settings()

    simple_plan = {
        "plan_id": "plan_phase4_route",
        "goal": "List files",
        "steps": [
            {
                "step_id": 1,
                "description": "List workspace files",
                "tool_call": {"tool_name": "file_list", "arguments": {"path": "."}},
                "risk_level": "SAFE",
                "dependencies": [],
            }
        ],
    }

    calls: list[ChatRequest] = []

    def chat_handler(req: ChatRequest) -> ChatResponse:
        calls.append(req)
        if len(calls) == 1:
            return ChatResponse(
                message=ChatMessage(role="assistant", content=json.dumps({"task_kind": "code", "confidence": 0.95})),
                model="qwen3.5-9b.gguf",
                done=True,
            )
        return ChatResponse(
            message=ChatMessage(role="assistant", content=json.dumps(simple_plan)),
            model="qwen3.5-9b.gguf",
            done=True,
        )

    fake_service = FakeLocalModelService(settings=settings, installed=["qwen3.5-9b.gguf"], chat_handler=chat_handler)
    app.dependency_overrides[get_local_model_service] = lambda: fake_service

    async with app.router.lifespan_context(app):
        app.state.local_model_service = fake_service
        app.state.task_manager.orchestrator.planner.model_service = fake_service
        app.state.task_manager.orchestrator.evaluator.model_service = fake_service

        async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            res = await client.post("/api/agent/tasks", json={"prompt": "Implement a data parser in Python"})
            assert res.status_code == 201
            task_id = res.json()["task"]["task_id"]

            final_task = None
            for _ in range(40):
                await asyncio.sleep(0.1)
                get_res = await client.get(f"/api/agent/tasks/{task_id}")
                task_data = get_res.json()["task"]
                if task_data["status"] in (TaskStatus.COMPLETED, TaskStatus.FAILED):
                    final_task = task_data
                    break

            assert final_task is not None
            assert final_task["status"] == TaskStatus.COMPLETED
            assert final_task["routing"] is not None
            assert final_task["routing"]["profile_id"] == "coding-planner"
            assert final_task["routing"]["task_kind"] == "code"
            assert final_task["routing"]["model"] == "qwen3.5-9b.gguf"
            assert final_task["routing"]["escalated"] is False
            assert "classification" in final_task["routing"]["reason"]


@pytest.mark.asyncio
async def test_phase4_end_to_end_router_escalation():
    """Uncertain small router model escalates to distinct primary model before planning."""
    app = create_app()
    settings = get_settings()
    prev_router = settings.MODEL_ROUTER_MODEL
    prev_active = settings.ACTIVE_MODEL
    settings.MODEL_ROUTER_MODEL = "qwen2.5-1.5b.gguf"
    settings.ACTIVE_MODEL = "qwen3.5-9b.gguf"

    simple_plan = {
        "plan_id": "plan_escalate",
        "goal": "List files",
        "steps": [
            {
                "step_id": 1,
                "description": "List files",
                "tool_call": {"tool_name": "file_list", "arguments": {"path": "."}},
                "risk_level": "SAFE",
                "dependencies": [],
            }
        ],
    }

    chat_models_called: list[str | None] = []

    def chat_handler(req: ChatRequest) -> ChatResponse:
        chat_models_called.append(req.model)
        if len(chat_models_called) == 1:
            return ChatResponse(
                message=ChatMessage(role="assistant", content=json.dumps({"task_kind": "general", "confidence": 0.40})),
                model="qwen2.5-1.5b.gguf",
                done=True,
            )
        if len(chat_models_called) == 2:
            return ChatResponse(
                message=ChatMessage(role="assistant", content=json.dumps({"task_kind": "research", "confidence": 0.92})),
                model="qwen3.5-9b.gguf",
                done=True,
            )
        return ChatResponse(
            message=ChatMessage(role="assistant", content=json.dumps(simple_plan)),
            model="qwen3.5-9b.gguf",
            done=True,
        )

    try:
        fake_service = FakeLocalModelService(
            settings=settings,
            installed=["qwen2.5-1.5b.gguf", "qwen3.5-9b.gguf"],
            chat_handler=chat_handler,
        )
        app.dependency_overrides[get_local_model_service] = lambda: fake_service

        async with app.router.lifespan_context(app):
            app.state.local_model_service = fake_service
            app.state.task_manager.orchestrator.planner.model_service = fake_service
            app.state.task_manager.orchestrator.evaluator.model_service = fake_service

            async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                res = await client.post("/api/agent/tasks", json={"prompt": "Compare technical architectures"})
                assert res.status_code == 201
                task_id = res.json()["task"]["task_id"]

                final_task = None
                for _ in range(40):
                    await asyncio.sleep(0.1)
                    get_res = await client.get(f"/api/agent/tasks/{task_id}")
                    task_data = get_res.json()["task"]
                    if task_data["status"] in (TaskStatus.COMPLETED, TaskStatus.FAILED):
                        final_task = task_data
                        break

                assert final_task is not None
                assert final_task["status"] == TaskStatus.COMPLETED
                assert final_task["routing"] is not None
                assert final_task["routing"]["profile_id"] == "research-planner"
                assert final_task["routing"]["task_kind"] == "research"
                assert final_task["routing"]["escalated"] is True
                assert chat_models_called == ["qwen2.5-1.5b.gguf", "qwen3.5-9b.gguf", "qwen3.5-9b.gguf"]
    finally:
        settings.MODEL_ROUTER_MODEL = prev_router
        settings.ACTIVE_MODEL = prev_active


@pytest.mark.asyncio
async def test_phase4_manual_profile_override_integration():
    """Manual model_profile_id override skips classification and uses specified profile."""
    app = create_app()
    settings = get_settings()

    simple_plan = {
        "plan_id": "plan_override",
        "goal": "Read file",
        "steps": [
            {
                "step_id": 1,
                "description": "Read file",
                "tool_call": {"tool_name": "file_read", "arguments": {"path": "phase4_output.txt"}},
                "risk_level": "SAFE",
                "dependencies": [],
            }
        ],
    }

    chat_calls: list[ChatRequest] = []

    def chat_handler(req: ChatRequest) -> ChatResponse:
        chat_calls.append(req)
        return ChatResponse(
            message=ChatMessage(role="assistant", content=json.dumps(simple_plan)),
            model="qwen3.5-9b.gguf",
            done=True,
        )

    fake_service = FakeLocalModelService(settings=settings, installed=["qwen3.5-9b.gguf"], chat_handler=chat_handler)
    app.dependency_overrides[get_local_model_service] = lambda: fake_service

    async with app.router.lifespan_context(app):
        app.state.local_model_service = fake_service
        app.state.task_manager.orchestrator.planner.model_service = fake_service
        app.state.task_manager.orchestrator.evaluator.model_service = fake_service

        async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            res = await client.post(
                "/api/agent/tasks",
                json={"prompt": "Analyze dataset", "model_profile_id": "reasoning-planner"},
            )
            assert res.status_code == 201
            task_id = res.json()["task"]["task_id"]

            final_task = None
            for _ in range(40):
                await asyncio.sleep(0.1)
                get_res = await client.get(f"/api/agent/tasks/{task_id}")
                task_data = get_res.json()["task"]
                if task_data["status"] in (TaskStatus.COMPLETED, TaskStatus.FAILED):
                    final_task = task_data
                    break

            assert final_task is not None
            assert final_task["routing"] is not None
            assert final_task["routing"]["profile_id"] == "reasoning-planner"
            assert final_task["routing"]["reason"] == "manual profile override"
            assert len(chat_calls) == 1


@pytest.mark.asyncio
async def test_phase4_no_local_models_transitions_to_failed_gracefully():
    """Missing local GGUF inventory during planning transitions task to FAILED cleanly."""
    app = create_app()
    settings = get_settings()

    fake_service = FakeLocalModelService(settings=settings, installed=[])
    app.dependency_overrides[get_local_model_service] = lambda: fake_service

    async with app.router.lifespan_context(app):
        app.state.local_model_service = fake_service
        app.state.task_manager.orchestrator.planner.model_service = fake_service
        app.state.task_manager.orchestrator.evaluator.model_service = fake_service

        async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            res = await client.post("/api/agent/tasks", json={"prompt": "Do work with no local models"})
            assert res.status_code == 201
            task_id = res.json()["task"]["task_id"]

            final_task = None
            for _ in range(30):
                await asyncio.sleep(0.1)
                get_res = await client.get(f"/api/agent/tasks/{task_id}")
                task_data = get_res.json()["task"]
                if task_data["status"] in (TaskStatus.FAILED, TaskStatus.COMPLETED):
                    final_task = task_data
                    break

            assert final_task is not None
            assert final_task["status"] == TaskStatus.FAILED
            assert final_task["error_message"] is not None

            task_file = settings.get_task_data_dir() / f"{task_id}.json"
            assert task_file.exists()
            persisted = json.loads(task_file.read_text(encoding="utf-8"))
            assert persisted["status"] == TaskStatus.FAILED


@pytest.mark.asyncio
async def test_phase4_profiles_api_list_and_reload():
    """Test GET /api/models/profiles and POST /api/models/profiles/reload."""
    app = create_app()
    settings = get_settings()

    fake_service = FakeLocalModelService(settings=settings, installed=["qwen3.5-9b.gguf"])
    app.dependency_overrides[get_local_model_service] = lambda: fake_service

    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        res = await client.get("/api/models/profiles")
        assert res.status_code == 200
        data = res.json()
        assert data["count"] >= 4
        profile_ids = [p["profile_id"] for p in data["profiles"]]
        assert "coding-planner" in profile_ids
        assert "general-planner" in profile_ids

        reload_res = await client.post("/api/models/profiles/reload")
        assert reload_res.status_code == 200
        assert reload_res.json()["count"] == data["count"]
