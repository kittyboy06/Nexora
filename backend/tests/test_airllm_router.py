"""Unit tests for optional AirLLMService, ModelRouterService, and /api/models/airllm endpoints."""

from __future__ import annotations

import asyncio
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from fastapi.testclient import TestClient
import pytest

from backend.app.core.config import Settings
from backend.app.core.exceptions import ModelLoadException, ModelNotFoundException
from backend.app.main import app
from backend.app.models.chat import ChatMessage, ChatRequest
from backend.app.services.airllm_service import AirLLMService
from backend.app.services.local_model_service import LocalModelService
from backend.app.services.model_router_service import ModelRouterService


def _make_settings(tmp_path: Path) -> Settings:
    return Settings(
        MODELS_DIR=str(tmp_path / "models"),
        QUARANTINE_DATA_DIR=str(tmp_path / "quarantine"),
        AIRLLM_MODELS_FILE=str(tmp_path / "airllm_models.json"),
        AIRLLM_INFERENCE_TIMEOUT_SECONDS=10.0,
    )


@pytest.mark.asyncio
async def test_airllm_register_list_delete_persistence(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    svc = AirLLMService(settings)

    item, _ = await svc.register_model("meta-llama/Meta-Llama-3-70B-Instruct", compression="4bit")
    assert item.name == "meta-llama/Meta-Llama-3-70B-Instruct"
    assert item.runtime == "airllm"
    assert item.compression == "4bit"

    # Reload from disk to verify persistence
    svc2 = AirLLMService(settings)
    items = await svc2.list_models()
    assert len(items) == 1
    assert items[0].repo_id == "meta-llama/Meta-Llama-3-70B-Instruct"
    assert svc2.has_model("Meta-Llama-3-70B-Instruct")

    deleted = await svc2.delete_model("meta-llama/Meta-Llama-3-70B-Instruct")
    assert deleted is True
    assert await svc2.list_models() == []


@pytest.mark.asyncio
async def test_airllm_register_rejects_invalid_repo_id(tmp_path: Path) -> None:
    svc = AirLLMService(_make_settings(tmp_path))
    with pytest.raises(ModelLoadException):
        await svc.register_model("not-a-repo")


@pytest.mark.asyncio
async def test_airllm_missing_dependencies_fails_gracefully(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    svc = AirLLMService(_make_settings(tmp_path))
    await svc.register_model("Qwen/Qwen2.5-72B-Instruct")
    monkeypatch.setattr(AirLLMService, "runtime_available", classmethod(lambda cls: (False, "missing airllm")))

    with pytest.raises(ModelLoadException, match="missing airllm"):
        await svc.activate_and_load("Qwen/Qwen2.5-72B-Instruct")


@pytest.mark.asyncio
async def test_airllm_generate_and_stream_with_mocked_runtime(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    svc = AirLLMService(_make_settings(tmp_path))
    await svc.register_model("Qwen/Qwen2.5-72B-Instruct")

    class _FakeTensor:
        shape = (1, 3)

        def __getitem__(self, idx):
            return [101, 102, 103, 201, 202]

        def cuda(self):
            return self

    class _FakeModel:
        def generate(self, input_ids, **kwargs):
            if "streamer" in kwargs:
                raise TypeError("streamer unsupported in mock")
            return SimpleNamespace(sequences=[_FakeTensor()])

    class _FakeTokenizer:
        def apply_chat_template(self, messages, tokenize=False, add_generation_prompt=True):
            return "User: hi\nAssistant:"

        def __call__(self, texts, **kwargs):
            return {"input_ids": _FakeTensor()}

        def decode(self, ids, skip_special_tokens=True):
            return "Hello from AirLLM!"

    fake_airllm = ModuleType("airllm")
    fake_airllm.AutoModel = SimpleNamespace(from_pretrained=lambda *a, **kw: _FakeModel())
    fake_torch = ModuleType("torch")
    fake_torch.cuda = SimpleNamespace(is_available=lambda: False, empty_cache=lambda: None)
    fake_transformers = ModuleType("transformers")
    fake_transformers.AutoTokenizer = SimpleNamespace(from_pretrained=lambda *a, **kw: _FakeTokenizer())
    fake_transformers.TextIteratorStreamer = None

    monkeypatch.setitem(sys.modules, "airllm", fake_airllm)
    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    monkeypatch.setitem(sys.modules, "transformers", fake_transformers)
    monkeypatch.setattr(AirLLMService, "runtime_available", classmethod(lambda cls: (True, None)))

    req = ChatRequest(model="Qwen/Qwen2.5-72B-Instruct", messages=[ChatMessage(role="user", content="hi")])
    resp = await svc.generate_chat(req)
    assert resp.message.content == "Hello from AirLLM!"
    assert resp.model == "Qwen/Qwen2.5-72B-Instruct"

    chunks: list[str] = []
    async for tok in svc.stream_chat(req):
        chunks.append(tok)
    assert "".join(chunks) == "Hello from AirLLM!"


@pytest.mark.asyncio
async def test_model_router_unloads_inactive_runtime_on_switch(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    gguf_dir = settings.get_models_dir()
    gguf_dir.mkdir(parents=True, exist_ok=True)
    gguf_file = gguf_dir / "tiny.gguf"
    gguf_file.write_bytes(b"GGUF" + b"\x00" * 64)

    local_svc = LocalModelService(settings)
    airllm_svc = AirLLMService(settings)
    await airllm_svc.register_model("Qwen/Qwen2.5-72B-Instruct")

    local_svc.activate_and_load = AsyncMock(return_value=("tiny.gguf", True, "cpu"))
    local_svc.unload_model = AsyncMock()
    airllm_svc.activate_and_load = AsyncMock(return_value=("Qwen/Qwen2.5-72B-Instruct", True, "cuda"))
    airllm_svc.unload_model = AsyncMock()

    router = ModelRouterService(settings=settings, local_service=local_svc, airllm_service=airllm_svc)
    items = await router.list_models()
    assert {m.name for m in items} == {"tiny.gguf", "Qwen/Qwen2.5-72B-Instruct"}

    resolved, loaded, backend, runtime = await router.activate_and_load("Qwen/Qwen2.5-72B-Instruct")
    assert (resolved, loaded, backend, runtime) == ("Qwen/Qwen2.5-72B-Instruct", True, "cuda", "airllm")
    local_svc.unload_model.assert_awaited_once()

    resolved2, loaded2, backend2, runtime2 = await router.activate_and_load("tiny.gguf")
    assert (resolved2, loaded2, backend2, runtime2) == ("tiny.gguf", True, "cpu", "gguf")
    airllm_svc.unload_model.assert_awaited_once()

    with pytest.raises(ModelNotFoundException):
        await router.activate_and_load("nonexistent/model")


def test_models_airllm_api_endpoints(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    local_svc = LocalModelService(settings)
    airllm_svc = AirLLMService(settings)
    router_svc = ModelRouterService(settings=settings, local_service=local_svc, airllm_service=airllm_svc)

    with TestClient(app) as client:
        app.state.local_model_service = local_svc
        app.state.airllm_service = airllm_svc
        app.state.model_router_service = router_svc

        reg = client.post(
            "/api/models/airllm/register",
            json={"repo_id": "meta-llama/Meta-Llama-3-70B-Instruct", "compression": "4bit"},
        )
        assert reg.status_code == 200
        body = reg.json()
        assert body["model"]["name"] == "meta-llama/Meta-Llama-3-70B-Instruct"
        assert body["model"]["runtime"] == "airllm"

        listed = client.get("/api/models")
        assert listed.status_code == 200
        names = [m["name"] for m in listed.json()["models"]]
        assert "meta-llama/Meta-Llama-3-70B-Instruct" in names

        deleted = client.delete("/api/models/item", params={"model": "meta-llama/Meta-Llama-3-70B-Instruct"})
        assert deleted.status_code == 200
