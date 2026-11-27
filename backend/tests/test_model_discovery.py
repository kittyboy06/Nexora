from pathlib import Path
from unittest.mock import patch
import httpx
from httpx import ASGITransport
import pytest

from backend.app.core.config import Settings
from backend.app.core.guard import InferenceGuard
from backend.app.models.chat import ChatMessage, ChatRequest
from backend.app.models.model_profile import TaskKind
from backend.app.services.local_model_service import LocalModelService
from backend.app.services.model_registry import HybridModelRouter, ModelProfileRegistry
from backend.tests.conftest import FakeLocalModelService


@pytest.mark.asyncio
async def test_model_matches_dynamic_keywords():
    service = LocalModelService(settings=Settings())

    assert service.model_matches("auto", ["llama3.2-3b.gguf", "mistral.gguf"]) is True
    assert service.model_matches("*", ["mistral.gguf"]) is True
    assert service.model_matches("any", ["phi3-mini.gguf"]) is True
    assert service.model_matches("", ["llama3.2-3b.gguf"]) is True

    assert service.model_matches("auto", []) is False
    assert service.model_matches("", []) is False

    assert service.model_matches("llama3.2-3b.gguf", ["llama3.2-3b.gguf"]) is True
    assert service.model_matches("llama3.2-3b", ["llama3.2-3b.gguf"]) is True
    assert service.model_matches("llama3.2-3b.gguf", ["owner--repo/llama3.2-3b.gguf"]) is True
    assert service.model_matches("unknown_model", ["llama3.2-3b.gguf"]) is False


@pytest.mark.asyncio
async def test_resolve_active_model_auto_discovery(tmp_path: Path):
    models_dir = tmp_path / "models"
    models_dir.mkdir(parents=True, exist_ok=True)
    (models_dir / "deepseek-coder-6.7b.gguf").write_bytes(b"GGUF\x03\x00\x00\x00\x00\x00\x00\x00")
    (models_dir / "llama3.2-3b.gguf").write_bytes(b"GGUF\x03\x00\x00\x00\x00\x00\x00\x00")

    settings = Settings(MODELS_DIR=str(models_dir), QUARANTINE_DATA_DIR=str(tmp_path / "q"), ACTIVE_MODEL="")
    service = LocalModelService(settings=settings)

    active = await service.resolve_active_model()
    assert active == "deepseek-coder-6.7b.gguf"

    status = await service.get_status()
    assert status.model_available is True
    assert status.active_model == "deepseek-coder-6.7b.gguf"
    assert "deepseek-coder-6.7b.gguf" in status.installed_models

    service.set_active_model("llama3.2-3b.gguf")
    assert await service.resolve_active_model() == "llama3.2-3b.gguf"


@pytest.mark.asyncio
async def test_active_model_api_endpoints(app_with_mock_models):
    app, _ = app_with_mock_models(installed=["mistral-7b.gguf", "phi3-mini.gguf"])
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        resp = await ac.get("/api/models/active")
        assert resp.status_code == 200
        assert resp.json()["status"] == "ok"

        resp_post = await ac.post("/api/models/active", json={"model": "phi3-mini.gguf"})
        assert resp_post.status_code == 200
        assert resp_post.json()["active_model"] == "phi3-mini.gguf"

        resp_after = await ac.get("/api/models/active")
        assert resp_after.json()["active_model"] == "phi3-mini.gguf"


@pytest.mark.asyncio
async def test_hybrid_router_resolves_auto_profile(tmp_path: Path):
    settings = Settings(MODELS_DIR=str(tmp_path / "models"), ACTIVE_MODEL="", MODEL_ROUTER_MODEL="")
    fake = FakeLocalModelService(
        settings=settings,
        installed=["llama3.2-3b.gguf"],
        chat_handler=lambda req: type(
            "Resp",
            (),
            {"message": ChatMessage(role="assistant", content='{"task_kind":"code","confidence":0.95}')},
        )(),
    )
    registry = ModelProfileRegistry(settings=settings)
    guard = InferenceGuard(limit=1, timeout=1.0)
    router = HybridModelRouter(profiles=registry, settings=settings, model_provider=fake, guard=guard)

    selection = await router.route("Implement quicksort in Python")
    assert selection.profile_id == "coding-planner"
    assert selection.model == "llama3.2-3b.gguf"
    assert selection.task_kind == TaskKind.CODE


@pytest.mark.asyncio
async def test_chat_generation_auto_model_dispatch(tmp_path: Path):
    settings = Settings(MODELS_DIR=str(tmp_path / "models"), ACTIVE_MODEL="")
    dispatched_models: list[str | None] = []

    def handler(req: ChatRequest):
        dispatched_models.append(req.model)
        from backend.app.models.chat import ChatResponse
        return ChatResponse(
            message=ChatMessage(role="assistant", content="Hello from model"),
            model="mistral-small.gguf",
            done=True,
        )

    fake = FakeLocalModelService(settings=settings, installed=["mistral-small.gguf"], chat_handler=handler)
    resp = await fake.generate_chat(ChatRequest(model="auto", messages=[ChatMessage(role="user", content="Hi")]))
    assert resp.model == "mistral-small.gguf"
    resp2 = await fake.generate_chat(ChatRequest(model="", messages=[ChatMessage(role="user", content="Hi 2")]))
    assert resp2.model == "mistral-small.gguf"
    assert dispatched_models == ["auto", ""]
