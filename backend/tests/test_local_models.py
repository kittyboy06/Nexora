"""Unit and API tests for local GGUF scanning, lifecycle, and /api/models endpoints."""

import json
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import httpx
from httpx import ASGITransport
import pytest

from backend.app.core.config import Settings
from backend.app.models.chat import ChatMessage, ChatRequest
from backend.app.services.local_model_service import LocalModelService
from backend.app.services.model_scanner import ModelDirectoryScanner, infer_quantization, is_valid_gguf_file


def _write_dummy_gguf(path: Path, size_extra: int = 16) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"GGUF" + b"\x03\x00\x00\x00" + (b"\x00" * size_extra))


def test_scanner_validates_gguf_header_and_shards(tmp_path: Path):
    models_dir = tmp_path / "models"
    _write_dummy_gguf(models_dir / "qwen" / "qwen2.5-3b-instruct-q4_k_m.gguf", size_extra=100)
    (models_dir / "qwen" / "qwen2.5-3b-instruct-q4_k_m.gguf.meta.json").write_text(
        json.dumps({"repo_id": "Qwen/Qwen2.5-3B-Instruct-GGUF", "sha256": "deadbeef"}),
        encoding="utf-8",
    )

    # Corrupt non-GGUF file should be ignored
    (models_dir / "corrupt.gguf").write_bytes(b"NOT_GGUF_DATA")

    # Complete split shard group
    _write_dummy_gguf(models_dir / "big-model-Q5_K_M-00001-of-00002.gguf", size_extra=20)
    _write_dummy_gguf(models_dir / "big-model-Q5_K_M-00002-of-00002.gguf", size_extra=30)

    # Incomplete split shard group (missing shard 2) should be ignored
    _write_dummy_gguf(models_dir / "incomplete-00001-of-00002.gguf", size_extra=20)

    scanner = ModelDirectoryScanner(models_dir)
    items = scanner.scan()

    names = [i.name for i in items]
    assert "qwen/qwen2.5-3b-instruct-q4_k_m.gguf" in names
    assert "big-model-Q5_K_M-00001-of-00002.gguf" in names
    assert all("corrupt" not in n and "incomplete" not in n for n in names)

    qwen = next(i for i in items if "qwen" in i.name)
    assert qwen.quantization == "Q4_K_M"
    assert qwen.repo_id == "Qwen/Qwen2.5-3B-Instruct-GGUF"
    assert qwen.digest == "deadbeef"

    big = next(i for i in items if "big-model" in i.name)
    assert big.shard_count == 2
    assert big.quantization == "Q5_K_M"
    assert is_valid_gguf_file(Path(big.path))
    assert infer_quantization("Llama-3-8B.IQ4_XS.gguf") == "IQ4_XS"


@pytest.mark.asyncio
async def test_local_model_service_lazy_load_gpu_fallback_and_switch(tmp_path: Path):
    models_dir = tmp_path / "models"
    _write_dummy_gguf(models_dir / "model-a-Q4_K_M.gguf")
    _write_dummy_gguf(models_dir / "model-b-Q8_0.gguf")

    settings = Settings(
        MODELS_DIR=str(models_dir),
        QUARANTINE_DATA_DIR=str(tmp_path / "quarantine"),
        ACTIVE_MODEL="",
        MODEL_N_GPU_LAYERS=-1,
    )
    service = LocalModelService(settings)

    load_calls: list[dict] = []

    class FakeLlama:
        def __init__(self, **kwargs):
            load_calls.append(kwargs)
            if kwargs.get("n_gpu_layers", 0) != 0:
                raise RuntimeError("Vulkan init failed")
            self.closed = False

        def create_chat_completion(self, **kwargs):
            return {
                "choices": [{"message": {"role": "assistant", "content": "Local GGUF reply"}}],
                "usage": {"completion_tokens": 7},
            }

        def close(self):
            self.closed = True

    fake_mod = SimpleNamespace(Llama=FakeLlama)
    with patch.dict(sys.modules, {"llama_cpp": fake_mod}), patch.object(
        service, "_query_gpu_vram_mb", return_value=(8192.0, 8192.0)
    ):
        resp1 = await service.generate_chat(
            ChatRequest(messages=[ChatMessage(role="user", content="Hello")])
        )
        assert resp1.message.content == "Local GGUF reply"
        assert resp1.eval_count == 7
        assert service._accel_backend == "cpu"  # Fell back cleanly from -1 to 0
        assert len(load_calls) == 3

        # Re-using the same active model reuses resident instance
        await service.generate_chat(ChatRequest(messages=[ChatMessage(role="user", content="Again")]))
        assert len(load_calls) == 3

        # Switching model unloads model-a and loads model-b
        first_instance = service._llama
        service.set_active_model("model-b-Q8_0.gguf")
        await service.generate_chat(ChatRequest(messages=[ChatMessage(role="user", content="Switch")]))
        assert first_instance.closed is True
        assert service._loaded_model_id == "model-b-Q8_0.gguf"

        # Delete active model unloads and removes file
        deleted = await service.delete_model("model-b-Q8_0.gguf")
        assert deleted is True
        assert not (models_dir / "model-b-Q8_0.gguf").exists()


@pytest.mark.asyncio
async def test_models_api_status_list_directory_and_active(app_with_mock_models, tmp_path: Path):
    app, fake = app_with_mock_models(installed=["mistral-7b-q4_k_m.gguf", "qwen3.5-9b-q4_k_m.gguf"])
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        st = await client.get("/api/models/status")
        assert st.status_code == 200
        data = st.json()
        assert data["ready"] is True
        assert data["model_available"] is True
        assert "mistral-7b-q4_k_m.gguf" in data["installed_models"]

        lst = await client.get("/api/models")
        assert lst.status_code == 200
        assert lst.json()["count"] == 2

        sw = await client.post("/api/models/active", json={"model": "mistral-7b-q4_k_m.gguf"})
        assert sw.status_code == 200
        assert sw.json()["active_model"] == "mistral-7b-q4_k_m.gguf"

        # Directory switch endpoint
        new_dir = tmp_path / "custom_models"
        new_dir.mkdir(exist_ok=True)
        dres = await client.post("/api/models/directory", json={"models_dir": str(new_dir)})
        assert dres.status_code == 200
        assert Path(dres.json()["models_dir"]).resolve() == new_dir.resolve()


def test_dynamic_compute_strategy_gpu_shared_cpu(tmp_path: Path):
    models_dir = tmp_path / "models"
    models_dir.mkdir(parents=True, exist_ok=True)
    model_file = models_dir / "test-model.gguf"
    # ~4 MB dummy file
    model_file.write_bytes(b"GGUF" + b"\x00" * (4 * 1024 * 1024))

    settings = Settings(
        MODELS_DIR=str(models_dir),
        QUARANTINE_DATA_DIR=str(tmp_path / "quarantine"),
        MODEL_N_GPU_LAYERS=-1,
    )
    service = LocalModelService(settings)

    fake_llama_cpp = SimpleNamespace(llama_supports_gpu_offload=lambda: True)
    with patch.dict(sys.modules, {"llama_cpp": fake_llama_cpp}):
        # 1. Plenty of VRAM -> full GPU
        with patch.object(LocalModelService, "_query_gpu_vram_mb", return_value=(8192.0, 6000.0)):
            backend, layers = service._select_compute_strategy(str(model_file))
            assert backend == "gpu"
            assert layers == -1

        # 2. Small VRAM (> 512 MB, but less than model_size*1.15 + 300) -> shared
        # Here model_size is 4 MB, so let's mock stat().st_size or use a smaller free_mb?
        # With free_mb=600 and model_size_mb=4000 (simulated):
        fake_stat = SimpleNamespace(st_size=4000 * 1024 * 1024)
        with patch.object(LocalModelService, "_query_gpu_vram_mb", return_value=(2048.0, 1500.0)), \
             patch.object(Path, "stat", return_value=fake_stat):
            backend, layers = service._select_compute_strategy(str(model_file))
            assert backend == "shared"
            assert 1 <= layers < 32

        # 3. No GPU detected -> CPU only
        with patch.object(LocalModelService, "_query_gpu_vram_mb", return_value=None):
            backend, layers = service._select_compute_strategy(str(model_file))
            assert backend == "cpu"
            assert layers == 0


def test_full_gpu_offload_and_auto_context_scaling(tmp_path: Path):
    models_dir = tmp_path / "models"
    models_dir.mkdir(parents=True, exist_ok=True)
    model_file = models_dir / "qwen-9b-q4.gguf"
    model_file.write_bytes(b"GGUF" + b"\x00" * 1024)

    settings = Settings(
        MODELS_DIR=str(models_dir),
        QUARANTINE_DATA_DIR=str(tmp_path / "quarantine"),
        MODEL_N_CTX=0,
        MODEL_N_GPU_LAYERS=-1,
        MODEL_FLASH_ATTN=True,
        MODEL_N_BATCH=2048,
    )
    service = LocalModelService(settings)

    fake_llama_cpp = SimpleNamespace(llama_supports_gpu_offload=lambda: True)
    fake_stat = SimpleNamespace(st_size=5500 * 1024 * 1024)
    with patch.dict(sys.modules, {"llama_cpp": fake_llama_cpp}), \
         patch.object(Path, "stat", return_value=fake_stat):
        # 8 GB GPU with ~5.3 GB free for a 5.5 GB model -> full GPU (-1), not partial shared
        with patch.object(LocalModelService, "_query_gpu_vram_mb", return_value=(8151.0, 5300.0)):
            backend, layers = service._select_compute_strategy(str(model_file))
            assert backend == "gpu"
            assert layers == -1

        # High VRAM headroom -> n_ctx=0 (full n_ctx_train)
        with patch.object(service._advisor, "query_gpu_vram_mb", return_value=(24576.0, 23000.0)):
            assert service._advisor._resolve_n_ctx(str(model_file), "gpu") == 0

        # Moderate 8 GB GPU headroom -> scales to 32768 (or 16384 when tighter)
        with patch.object(service._advisor, "query_gpu_vram_mb", return_value=(8151.0, 7200.0)):
            assert service._advisor._resolve_n_ctx(str(model_file), "gpu") == 32768

    captured: list[dict] = []

    class CaptureLlama:
        def __init__(self, **kwargs):
            captured.append(kwargs)

    with patch.dict(sys.modules, {"llama_cpp": SimpleNamespace(Llama=CaptureLlama)}), \
         patch.object(service._advisor, "query_gpu_vram_mb", return_value=(8151.0, 7200.0)):
        _, label = service._advisor.instantiate_llama_sync(
            str(model_file),
            strategy_selector=lambda _: ("gpu", -1),
        )
        assert label == "gpu"
        assert captured[0]["n_gpu_layers"] == -1
        assert captured[0]["flash_attn"] is True
        assert captured[0]["n_batch"] == 2048
        assert captured[0]["offload_kqv"] is True
        assert captured[0]["op_offload"] is True


def test_normalize_messages_moves_and_merges_system_messages_to_start():
    msgs = [
        ChatMessage(role="system", content="First system"),
        ChatMessage(role="user", content="Hello"),
        ChatMessage(role="system", content="Second system"),
        ChatMessage(role="assistant", content="Hi"),
    ]
    normalized = LocalModelService._normalize_messages(msgs)
    assert normalized == [
        {"role": "system", "content": "First system\n\nSecond system"},
        {"role": "user", "content": "Hello"},
        {"role": "assistant", "content": "Hi"},
    ]
