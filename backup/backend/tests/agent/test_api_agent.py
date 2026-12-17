import asyncio
import json
import httpx
from httpx import ASGITransport
import pytest

from backend.app.api.dependencies import get_local_model_service
from backend.app.core.config import get_settings
from backend.app.main import create_app
from backend.app.models.agent import TaskStatus
from backend.app.models.chat import ChatMessage, ChatResponse
from backend.tests.conftest import FakeLocalModelService


@pytest.mark.asyncio
async def test_agent_api_endpoints():
    app = create_app()
    settings = get_settings()

    ws = settings.get_workspace_dir()
    ws.mkdir(parents=True, exist_ok=True)
    test_file = ws / "test_delete.txt"
    test_file.write_text("to be deleted", encoding="utf-8")

    plan_json = json.dumps({
        "plan_id": "plan_test_api",
        "goal": "Delete temporary test file",
        "steps": [
            {
                "step_id": 1,
                "description": "Delete temporary file",
                "tool_call": {
                    "tool_name": "file_delete",
                    "arguments": {"path": "test_delete.txt", "recursive": False},
                },
                "dependencies": [],
            }
        ],
    })

    fake_service = FakeLocalModelService(
        settings=settings,
        installed=["qwen3.5-9b.gguf"],
        chat_handler=lambda _req: ChatResponse(
            message=ChatMessage(role="assistant", content=plan_json),
            model="qwen3.5-9b.gguf",
            done=True,
        ),
    )
    app.dependency_overrides[get_local_model_service] = lambda: fake_service

    async with app.router.lifespan_context(app):
        app.state.local_model_service = fake_service
        app.state.task_manager.orchestrator.planner.model_service = fake_service
        app.state.task_manager.orchestrator.evaluator.model_service = fake_service

        async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            res = await client.post("/api/agent/tasks", json={"prompt": "Delete the test file"})
            assert res.status_code == 201
            task_id = res.json()["task"]["task_id"]

            for _ in range(10):
                await asyncio.sleep(0.05)
                get_res = await client.get(f"/api/agent/tasks/{task_id}")
                if get_res.json()["task"]["status"] == TaskStatus.WAITING_APPROVAL:
                    break

            task_data = get_res.json()["task"]
            assert task_data["status"] == TaskStatus.WAITING_APPROVAL
            approval = task_data["pending_approval"]
            assert approval is not None

            appr_res = await client.post(
                f"/api/agent/tasks/{task_id}/approve",
                json={"approval_id": approval["approval_id"], "approved": True},
            )
            assert appr_res.status_code == 200

            for _ in range(10):
                await asyncio.sleep(0.05)
                get_res = await client.get(f"/api/agent/tasks/{task_id}")
                if get_res.json()["task"]["status"] == TaskStatus.COMPLETED:
                    break

            assert get_res.json()["task"]["status"] == TaskStatus.COMPLETED

            res2 = await client.post("/api/agent/tasks", json={"prompt": "Delete another file"})
            task_id2 = res2.json()["task"]["task_id"]

            for _ in range(10):
                await asyncio.sleep(0.05)
                get_res2 = await client.get(f"/api/agent/tasks/{task_id2}")
                if get_res2.json()["task"]["status"] == TaskStatus.WAITING_APPROVAL:
                    break

            cancel_res = await client.post(f"/api/agent/tasks/{task_id2}/cancel")
            assert cancel_res.status_code == 200
            assert cancel_res.json()["task"]["status"] == TaskStatus.CANCELLED
