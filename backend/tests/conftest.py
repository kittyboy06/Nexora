from pathlib import Path
from typing import Callable
import pytest

from backend.app.api.dependencies import get_app_settings, get_local_model_service
from backend.app.core.config import Settings
from backend.app.core.exceptions import (
    InferenceTimeoutException,
    ModelNotFoundException,
    ModelNotInstalledException,
)
from backend.app.core.guard import InferenceGuard
from backend.app.main import create_app
from backend.app.models.chat import ChatMessage, ChatRequest, ChatResponse
from backend.app.models.local_models import LocalModelStatusResponse, ModelItem
from backend.app.services.local_model_service import LocalModelService


class FakeLocalModelService(LocalModelService):
    """Hermetic in-memory fake of LocalModelService for offline API and agent tests."""

    def __init__(
        self,
        settings: Settings,
        installed: list[str] | None = None,
        chat_handler: Callable[[ChatRequest], ChatResponse] | None = None,
    ):
        super().__init__(settings)
        self._installed = list(installed if installed is not None else ["qwen3.5-9b-q4_k_m.gguf"])
        self._chat_handler = chat_handler

    async def list_models(self) -> list[ModelItem]:
        items: list[ModelItem] = []
        for name in self._installed:
            items.append(
                ModelItem(
                    name=name,
                    filename=Path(name).name,
                    path=str((self.models_dir / name).resolve()),
                    size_bytes=4_000_000_000,
                    quantization="Q4_K_M",
                )
            )
        return items

    def set_active_model(self, model_name: str) -> str:
        if not self.model_matches(model_name, self._installed):
            raise ModelNotFoundException(model_name)
        self._active_model = model_name
        return model_name

    async def activate_and_load(self, model_name: str) -> tuple[str, bool, str]:
        resolved = self.set_active_model(model_name)
        self._loaded_model_id = resolved
        return resolved, True, "cpu"

    async def get_status(self) -> LocalModelStatusResponse:
        active = await self.resolve_active_model() if self._installed else ""
        return LocalModelStatusResponse(
            ready=True,
            model_available=bool(self._installed),
            active_model=active,
            loaded_model=self._loaded_model_id,
            models_dir=str(self._models_dir),
            accel_backend="cpu",
            installed_models=list(self._installed),
        )

    async def generate_chat(self, request: ChatRequest) -> ChatResponse:
        if not self._installed:
            raise ModelNotInstalledException()

        target = request.model
        if not target or target.strip().lower() in ("auto", "*", "any", "default"):
            target = await self.resolve_active_model()

        if not self.model_matches(target, self._installed):
            raise ModelNotFoundException(target)

        if self._chat_handler is not None:
            result = self._chat_handler(request)
            if hasattr(result, "__await__"):
                return await result
            return result

        return ChatResponse(
            message=ChatMessage(role="assistant", content="Hello! I am NEXORA."),
            model=target,
            done=True,
            eval_count=12,
            duration_ms=25.0,
        )


@pytest.fixture
def test_settings(tmp_path: Path) -> Settings:
    models_dir = tmp_path / "models"
    models_dir.mkdir(parents=True, exist_ok=True)
    quarantine_dir = tmp_path / "quarantine"
    quarantine_dir.mkdir(parents=True, exist_ok=True)
    return Settings(
        APP_NAME="NEXORA_TEST",
        APP_ENV="test",
        MODELS_DIR=str(models_dir),
        QUARANTINE_DATA_DIR=str(quarantine_dir),
        ACTIVE_MODEL="qwen3.5-9b-q4_k_m.gguf",
        MODEL_INFERENCE_TIMEOUT_SECONDS=2.0,
        INFERENCE_CONCURRENCY_LIMIT=1,
        INFERENCE_SEMAPHORE_TIMEOUT_SECONDS=0.1,
        LOG_LEVEL="DEBUG",
    )


@pytest.fixture
def app_with_mock_models(test_settings: Settings):
    """Factory fixture returning an app wired with a FakeLocalModelService."""

    def _build_app(
        installed: list[str] | None = None,
        chat_handler: Callable[[ChatRequest], ChatResponse] | None = None,
    ):
        app = create_app()
        fake_service = FakeLocalModelService(
            settings=test_settings,
            installed=installed,
            chat_handler=chat_handler,
        )
        app.dependency_overrides[get_app_settings] = lambda: test_settings
        app.dependency_overrides[get_local_model_service] = lambda: fake_service
        app.state.local_model_service = fake_service
        app.state.inference_guard = InferenceGuard(
            limit=test_settings.INFERENCE_CONCURRENCY_LIMIT,
            timeout=test_settings.INFERENCE_SEMAPHORE_TIMEOUT_SECONDS,
        )
        return app, fake_service

    return _build_app
