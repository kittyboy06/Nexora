"""Unified ModelProvider router coordinating LocalModelService (GGUF) and AirLLMService."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
import json
import logging
from pathlib import Path
from typing import Any

from backend.app.core.config import Settings
from backend.app.core.exceptions import ModelNotFoundException, ModelNotInstalledException
from backend.app.models.chat import ChatRequest, ChatResponse
from backend.app.models.local_models import LocalModelStatusResponse, ModelItem
from backend.app.services.airllm_service import AirLLMService
from backend.app.services.local_model_service import LocalModelService

logger = logging.getLogger("nexora.model_router")


class ModelRouterService:
    """Routes ModelProvider operations across GGUF and optional AirLLM runtimes."""

    def __init__(
        self,
        settings: Settings,
        local_service: LocalModelService,
        airllm_service: AirLLMService,
    ):
        self.settings = settings
        self.local_service = local_service
        self.airllm_service = airllm_service
        self._active_runtime: str = "gguf"
        self._active_model: str | None = None
        self._load_persisted_runtime()

    @property
    def models_dir(self) -> Path:
        return self.local_service.models_dir

    @property
    def active_runtime(self) -> str:
        return self._active_runtime

    def _load_persisted_runtime(self) -> None:
        cfg_file = self.settings.get_local_model_settings_file()
        if not cfg_file.exists():
            return
        try:
            data = json.loads(cfg_file.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                rt = str(data.get("active_runtime") or "").strip().lower()
                if rt in ("gguf", "airllm"):
                    self._active_runtime = rt
                if data.get("active_model"):
                    self._active_model = str(data["active_model"]).strip() or None
                    if self._active_runtime == "airllm":
                        self.airllm_service._active_model = self._active_model
        except Exception as exc:
            logger.warning("Could not load model router settings %s: %s", cfg_file, exc)

    def _save_persisted_runtime(self) -> None:
        cfg_file = self.settings.get_local_model_settings_file()
        try:
            cfg_file.parent.mkdir(parents=True, exist_ok=True)
            existing: dict[str, Any] = {}
            if cfg_file.exists():
                try:
                    loaded = json.loads(cfg_file.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        existing = loaded
                except Exception:
                    pass
            existing["models_dir"] = str(self.local_service.models_dir)
            existing["active_model"] = self._active_model or ""
            existing["active_runtime"] = self._active_runtime
            tmp = cfg_file.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(existing, indent=2), encoding="utf-8")
            tmp.replace(cfg_file)
        except Exception as exc:
            logger.warning("Could not save model router settings %s: %s", cfg_file, exc)

    async def list_models(self) -> list[ModelItem]:
        """Return combined GGUF and registered AirLLM models with unified active state."""
        gguf_items = await self.local_service.list_models()
        airllm_items = await self.airllm_service.list_models()
        active_name = await self.resolve_active_model()

        combined: list[ModelItem] = []
        for item in gguf_items:
            item.is_active = self._active_runtime == "gguf" and bool(active_name and item.name == active_name)
            combined.append(item)
        for item in airllm_items:
            item.is_active = self._active_runtime == "airllm" and bool(active_name and item.name == active_name)
            combined.append(item)
        return combined

    @classmethod
    def model_matches(cls, target: str, available_models: list[str]) -> bool:
        return LocalModelService.model_matches(target, available_models) or AirLLMService.model_matches(
            target, available_models
        )

    async def resolve_active_model(self) -> str:
        if self._active_runtime == "airllm":
            resolved = await self.airllm_service.resolve_active_model()
            if resolved:
                return resolved
        gguf_resolved = await self.local_service.resolve_active_model()
        if gguf_resolved:
            self._active_runtime = "gguf"
            return gguf_resolved
        airllm_resolved = await self.airllm_service.resolve_active_model()
        if airllm_resolved:
            self._active_runtime = "airllm"
            return airllm_resolved
        return ""

    async def _determine_runtime_for_model(self, model_name: str | None) -> str:
        if not model_name or model_name.strip().lower() in ("auto", "*", "any", "default"):
            await self.resolve_active_model()
            return self._active_runtime

        gguf_items = await self.local_service.list_models()
        gguf_names = [m.name for m in gguf_items]
        if LocalModelService.model_matches(model_name, gguf_names):
            return "gguf"

        if self.airllm_service.has_model(model_name):
            return "airllm"

        raise ModelNotFoundException(model_name)

    async def activate_and_load(self, model_name: str) -> tuple[str, bool, str, str]:
        """Activate a GGUF or AirLLM model, unloading the inactive runtime first."""
        target_runtime = await self._determine_runtime_for_model(model_name)
        if target_runtime == "airllm":
            await self.local_service.unload_model()
            resolved, loaded, backend = await self.airllm_service.activate_and_load(model_name)
        else:
            await self.airllm_service.unload_model()
            resolved, loaded, backend = await self.local_service.activate_and_load(model_name)

        self._active_runtime = target_runtime
        self._active_model = resolved
        self._save_persisted_runtime()
        return resolved, loaded, backend, target_runtime

    async def delete_model(self, model_name: str) -> bool:
        if await self.local_service.delete_model(model_name):
            if self._active_model == model_name and self._active_runtime == "gguf":
                self._active_model = None
                self._save_persisted_runtime()
            return True
        if await self.airllm_service.delete_model(model_name):
            if self._active_model == model_name and self._active_runtime == "airllm":
                self._active_model = None
                self._active_runtime = "gguf"
                self._save_persisted_runtime()
            return True
        return False

    async def set_models_directory(self, new_dir: str) -> tuple[Path, list[ModelItem]]:
        resolved_dir, _ = await self.local_service.set_models_directory(new_dir)
        self._active_runtime = "gguf"
        self._active_model = self.local_service._active_model
        self._save_persisted_runtime()
        return resolved_dir, await self.list_models()

    async def get_status(self) -> LocalModelStatusResponse:
        status = await self.local_service.get_status()
        airllm_ready, airllm_err = self.airllm_service.runtime_available()
        airllm_items = await self.airllm_service.list_models()
        all_names = list(status.installed_models) + [m.name for m in airllm_items]
        active = await self.resolve_active_model()

        loaded_model = status.loaded_model
        accel_backend = status.accel_backend
        if self._active_runtime == "airllm":
            loaded_model = self.airllm_service._loaded_model_id
            if loaded_model:
                accel_backend = self.airllm_service._accel_backend

        return LocalModelStatusResponse(
            ready=status.ready or airllm_ready,
            model_available=len(all_names) > 0,
            active_model=active,
            loaded_model=loaded_model,
            models_dir=status.models_dir,
            accel_backend=accel_backend,
            installed_models=all_names,
            error=status.error,
            airllm_ready=airllm_ready,
            airllm_error=airllm_err,
        )

    async def generate_chat(self, request: ChatRequest) -> ChatResponse:
        runtime = await self._determine_runtime_for_model(request.model)
        if runtime == "airllm":
            await self.local_service.unload_model()
            return await self.airllm_service.generate_chat(request)
        await self.airllm_service.unload_model()
        return await self.local_service.generate_chat(request)

    async def stream_chat(
        self,
        request: ChatRequest,
        cancel_event: asyncio.Event | None = None,
    ) -> AsyncIterator[str]:
        runtime = await self._determine_runtime_for_model(request.model)
        if runtime == "airllm":
            await self.local_service.unload_model()
            async for token in self.airllm_service.stream_chat(request, cancel_event=cancel_event):
                yield token
            return
        await self.airllm_service.unload_model()
        async for token in self.local_service.stream_chat(request, cancel_event=cancel_event):
            yield token
