"""Autonomous Integration Tests for Phase 3 Real-World Tool Operations."""

import asyncio
import json
import httpx
from httpx import ASGITransport
import pytest

from backend.app.api.dependencies import get_local_model_service, get_settings
from backend.app.main import create_app
from backend.app.models.agent import TaskStatus
from backend.app.models.chat import ChatMessage, ChatResponse
from backend.tests.conftest import FakeLocalModelService


@pytest.mark.asyncio
async def test_phase3_autonomous_multi_tool_workflow():
    """Test autonomous plan execution: file_create -> terminal_run_script -> file_read."""
    app = create_app()
    settings = get_settings()

    workspace = settings.get_workspace_dir()
    test_script = workspace / "calc_pi_workflow.py"
    if test_script.exists():
        test_script.unlink()

    plan_response = {
        "plan_id": "plan_phase3_multi",
        "goal": "Compute pi and verify code",
        "steps": [
            {
                "step_id": 1,
                "description": "Create python script",
                "tool_call": {
                    "tool_name": "file_create",
                    "arguments": {
                        "path": "calc_pi_workflow.py",
                        "content": "import math\nprint(f'RESULT={round(math.pi, 4)}')\n",
                        "overwrite": False,
                    },
                },
                "risk_level": "CONTROLLED",
                "dependencies": [],
            },
            {
                "step_id": 2,
                "description": "Execute python script",
                "tool_call": {
                    "tool_name": "terminal_run_script",
                    "arguments": {"script_path": "calc_pi_workflow.py"},
                },
                "risk_level": "CONTROLLED",
                "dependencies": [1],
            },
            {
                "step_id": 3,
                "description": "Read back python script",
                "tool_call": {
                    "tool_name": "file_read",
                    "arguments": {"path": "calc_pi_workflow.py"},
                },
                "risk_level": "SAFE",
                "dependencies": [2],
            },
        ],
    }

    fake_service = FakeLocalModelService(
        settings=settings,
        installed=["qwen3.5-9b.gguf"],
        chat_handler=lambda _req: ChatResponse(
            message=ChatMessage(role="assistant", content=json.dumps(plan_response)),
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
            res = await client.post("/api/agent/tasks", json={"prompt": "Compute pi and verify code"})
            assert res.status_code == 201
            task_id = res.json()["task"]["task_id"]

            final_task = None
            for _ in range(50):
                await asyncio.sleep(0.1)
                get_res = await client.get(f"/api/agent/tasks/{task_id}")
                task_data = get_res.json()["task"]
                if task_data["status"] in (TaskStatus.COMPLETED, TaskStatus.FAILED):
                    final_task = task_data
                    break

            assert final_task is not None
            assert final_task["status"] == TaskStatus.COMPLETED
            assert len(final_task["execution_trace"]) == 3
            assert "RESULT=3.1416" in final_task["execution_trace"][1]["output"]["stdout"]
            assert "import math" in final_task["execution_trace"][2]["output"]["content"]


@pytest.mark.asyncio
async def test_phase3_sensitive_tool_approval_and_resumption():
    """Test task execution pausing for SENSITIVE file_delete tool, approving, and completing."""
    app = create_app()
    settings = get_settings()

    workspace = settings.get_workspace_dir()
    deleted_file = workspace / "temp_to_delete.txt"
    if deleted_file.exists():
        deleted_file.unlink()

    plan_response = {
        "plan_id": "plan_phase3_sensitive",
        "goal": "Create and delete temporary file",
        "steps": [
            {
                "step_id": 1,
                "description": "Create temp file",
                "tool_call": {
                    "tool_name": "file_create",
                    "arguments": {
                        "path": "temp_to_delete.txt",
                        "content": "temporary content",
                        "overwrite": False,
                    },
                },
                "risk_level": "CONTROLLED",
                "dependencies": [],
            },
            {
                "step_id": 2,
                "description": "Delete temp file",
                "tool_call": {
                    "tool_name": "file_delete",
                    "arguments": {"path": "temp_to_delete.txt"},
                },
                "risk_level": "SENSITIVE",
                "dependencies": [1],
            },
        ],
    }

    fake_service = FakeLocalModelService(
        settings=settings,
        installed=["qwen3.5-9b.gguf"],
        chat_handler=lambda _req: ChatResponse(
            message=ChatMessage(role="assistant", content=json.dumps(plan_response)),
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
            res = await client.post("/api/agent/tasks", json={"prompt": "Create and delete temporary file"})
            assert res.status_code == 201
            task_id = res.json()["task"]["task_id"]

            waiting_task = None
            for _ in range(30):
                await asyncio.sleep(0.1)
                get_res = await client.get(f"/api/agent/tasks/{task_id}")
                task_data = get_res.json()["task"]
                if task_data["status"] == TaskStatus.WAITING_APPROVAL:
                    waiting_task = task_data
                    break

            assert waiting_task is not None
            assert waiting_task["pending_approval"] is not None
            approval_id = waiting_task["pending_approval"]["approval_id"]
            assert waiting_task["pending_approval"]["tool_name"] == "file_delete"

            approve_res = await client.post(
                f"/api/agent/tasks/{task_id}/approve",
                json={"approval_id": approval_id, "approved": True},
            )
            assert approve_res.status_code == 200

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
            assert len(final_task["execution_trace"]) == 2
            assert not deleted_file.exists()
