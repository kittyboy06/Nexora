r"""Opt-In Live Local Smoke Test Suite.

These tests communicate with Hugging Face Hub and local GGUF models in MODELS_DIR.
Skipped by default to guarantee hermetic, offline test gating (<= 60s).
Run via:
    $env:NEXORA_RUN_LIVE_TESTS = "1"
    python -m pytest backend/tests/integration/test_live_smoke.py -v
Or via:
    .\scripts\run-all-tests.ps1 -IncludeLive
"""

import os
import pytest

from backend.app.core.config import get_settings
from backend.app.models.chat import ChatMessage, ChatRequest
from backend.app.services.hf_downloader import HuggingFaceDownloader
from backend.app.services.local_model_service import LocalModelService

LIVE_ENV_VAR = "NEXORA_RUN_LIVE_TESTS"


@pytest.fixture(autouse=True)
def require_live_environment():
    """Skip test unless NEXORA_RUN_LIVE_TESTS=1 is explicitly set."""
    if os.getenv(LIVE_ENV_VAR, "").lower() not in ("1", "true", "yes"):
        pytest.skip(
            f"Live smoke test skipped (default offline gate). Set {LIVE_ENV_VAR}=1 to execute live Hugging Face / GGUF checks."
        )


@pytest.mark.asyncio
async def test_live_huggingface_repo_listing():
    """Verify live Hugging Face Hub GGUF metadata listing works."""
    settings = get_settings()
    downloader = HuggingFaceDownloader(settings=settings)
    listing = await downloader.list_repo_gguf_files("Qwen/Qwen2.5-0.5B-Instruct-GGUF")
    assert len(listing.files) > 0


@pytest.mark.asyncio
async def test_live_local_gguf_inference():
    """Verify live local GGUF model inference when a .gguf model exists in MODELS_DIR."""
    settings = get_settings()
    service = LocalModelService(settings=settings)
    models = await service.list_models()
    if not models:
        pytest.skip(f"No .gguf models present in '{service.models_dir}' for live inference test.")

    resp = await service.generate_chat(
        ChatRequest(
            messages=[ChatMessage(role="user", content="Respond with only the single word: OK")],
            temperature=0.0,
        )
    )
    assert len(resp.message.content.strip()) > 0
