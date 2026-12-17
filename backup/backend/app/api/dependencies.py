"""FastAPI dependency providers for shared application services."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import Depends, HTTPException, Request

from backend.app.agent.state_manager import StateManager
from backend.app.agent.task_manager import TaskManager
from backend.app.core.config import Settings, get_settings
from backend.app.core.guard import InferenceGuard
from backend.app.mcp.vault import McpVaultService
from backend.app.services.airllm_service import AirLLMService
from backend.app.services.conversation_service import ConversationService
from backend.app.services.hf_downloader import HuggingFaceDownloader
from backend.app.services.local_model_service import LocalModelService
from backend.app.services.model_registry import ModelProfileRegistry
from backend.app.services.model_router_service import ModelRouterService


def require_app_state(attr: str, detail: str) -> Callable[[Request], Any]:
    """Build a FastAPI dependency that enforces an initialized `app.state.<attr>` service."""

    def _provider(request: Request) -> Any:
        svc = getattr(request.app.state, attr, None)
        if svc is None:
            raise HTTPException(status_code=503, detail=detail)
        return svc

    return _provider


def get_app_settings() -> Settings:
    """Dependency provider for cached application settings."""
    return get_settings()


def get_inference_guard(request: Request) -> InferenceGuard:
    """Dependency provider for the inference concurrency guard."""
    guard: InferenceGuard | None = getattr(request.app.state, "inference_guard", None)
    if guard is None:
        raise RuntimeError("InferenceGuard has not been initialized in lifespan.")
    return guard


def get_local_model_service(
    request: Request,
    settings: Settings = Depends(get_app_settings),
) -> LocalModelService:
    """Dependency provider for LocalModelService instance."""
    service: LocalModelService | None = getattr(request.app.state, "local_model_service", None)
    if service is None:
        service = LocalModelService(settings=settings)
        request.app.state.local_model_service = service
    return service


def get_airllm_service(
    request: Request,
    settings: Settings = Depends(get_app_settings),
) -> AirLLMService:
    """Dependency provider for optional AirLLMService instance."""
    service: AirLLMService | None = getattr(request.app.state, "airllm_service", None)
    if service is None:
        vault = getattr(request.app.state, "mcp_vault", None) or McpVaultService(settings.get_mcp_data_dir())
        service = AirLLMService(
            settings=settings,
            token_provider=lambda: vault.get_secret("hf_token"),
        )
        request.app.state.airllm_service = service
    return service


def get_model_router_service(
    request: Request,
    settings: Settings = Depends(get_app_settings),
    local_service: LocalModelService = Depends(get_local_model_service),
    airllm_service: AirLLMService = Depends(get_airllm_service),
) -> ModelRouterService:
    """Dependency provider for unified ModelRouterService (GGUF + AirLLM)."""
    router_service: ModelRouterService | None = getattr(request.app.state, "model_router_service", None)
    if router_service is None:
        router_service = ModelRouterService(
            settings=settings,
            local_service=local_service,
            airllm_service=airllm_service,
        )
        request.app.state.model_router_service = router_service
    return router_service


def get_hf_downloader(
    request: Request,
    settings: Settings = Depends(get_app_settings),
    model_service: LocalModelService = Depends(get_local_model_service),
) -> HuggingFaceDownloader:
    """Dependency provider for HuggingFaceDownloader instance."""
    downloader: HuggingFaceDownloader | None = getattr(request.app.state, "hf_downloader", None)
    if downloader is None:
        vault = getattr(request.app.state, "mcp_vault", None) or McpVaultService(settings.get_mcp_data_dir())
        downloader = HuggingFaceDownloader(
            settings=settings,
            models_dir_provider=lambda: model_service.models_dir,
            token_provider=lambda: vault.get_secret("hf_token"),
        )
        request.app.state.hf_downloader = downloader
    return downloader


def get_state_manager(
    request: Request,
    settings: Settings = Depends(get_app_settings),
) -> StateManager:
    """Dependency provider for application StateManager."""
    sm: StateManager | None = getattr(request.app.state, "state_manager", None)
    if sm is None:
        sm = StateManager(settings=settings)
        request.app.state.state_manager = sm
    return sm


def get_model_profile_registry(
    request: Request,
    settings: Settings = Depends(get_app_settings),
) -> ModelProfileRegistry:
    """Dependency provider reading the live ModelProfileRegistry from app state."""
    registry: ModelProfileRegistry | None = getattr(request.app.state, "model_profile_registry", None)
    if registry is None or registry.settings.MODEL_PROFILES_FILE != settings.MODEL_PROFILES_FILE:
        registry = ModelProfileRegistry(settings)
        request.app.state.model_profile_registry = registry
    return registry


def get_task_manager(
    request: Request,
    settings: Settings = Depends(get_app_settings),
    model_service: ModelRouterService = Depends(get_model_router_service),
    guard: InferenceGuard = Depends(get_inference_guard),
) -> TaskManager:
    """Dependency provider for application TaskManager (with lazy fallback for test apps)."""
    tm: TaskManager | None = getattr(request.app.state, "task_manager", None)
    if tm is None:
        from backend.app.bootstrap import build_task_manager_from_state

        request.app.state.model_router_service = model_service
        request.app.state.inference_guard = guard
        tm = build_task_manager_from_state(request.app, settings)
    return tm


def get_conversation_service(
    request: Request,
    settings: Settings = Depends(get_app_settings),
    model_service: ModelRouterService = Depends(get_model_router_service),
    guard: InferenceGuard = Depends(get_inference_guard),
) -> ConversationService:
    """Dependency provider for Phase 15 ConversationService."""
    service: ConversationService | None = getattr(request.app.state, "conversation_service", None)
    if service is None:
        from backend.app.bootstrap import build_conversation_service_from_state

        service = build_conversation_service_from_state(request.app, settings, model_service, guard)
    return service
