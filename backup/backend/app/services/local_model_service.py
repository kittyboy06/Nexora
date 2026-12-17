"""Local in-process GGUF model runtime implementing NEXORA's ModelProvider contract."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
import logging
from pathlib import Path
import time
from typing import Any

from backend.app.core.concurrency import async_thread_stream
from backend.app.core.config import Settings
from backend.app.core.exceptions import (
    InferenceTimeoutException,
    ModelLoadException,
    ModelNotFoundException,
    ModelNotInstalledException,
)
from backend.app.core.json_utils import read_json_file, write_json_atomic
from backend.app.core.paths import resolve_project_path
from backend.app.models.chat import ChatMessage, ChatRequest, ChatResponse
from backend.app.models.local_models import LocalModelStatusResponse, ModelItem
from backend.app.services.model_provider import is_auto_model_alias
from backend.app.services.model_runtime import LlamaSlotPool, ModelHardwareAdvisor
from backend.app.services.model_scanner import ModelDirectoryScanner, SHARD_PATTERN

logger = logging.getLogger("nexora.local_models")


class LocalModelService:
    """Manages local GGUF discovery, single-model memory lifecycle, and llama.cpp inference."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self._models_dir: Path = settings.get_models_dir()
        self._active_model: str | None = settings.ACTIVE_MODEL.strip() or None
        self._advisor = ModelHardwareAdvisor(settings)
        self._slot_pool = LlamaSlotPool(settings, self._advisor)
        self._load_persisted_overrides()

    @property
    def _load_lock(self) -> asyncio.Lock:
        return self._slot_pool.load_lock

    @property
    def _llama(self) -> Any:
        return self._slot_pool.llama

    @_llama.setter
    def _llama(self, value: Any) -> None:
        self._slot_pool.llama = value

    @property
    def _instance_pool(self) -> list[tuple[Any, asyncio.Lock]]:
        return self._slot_pool.instance_pool

    @property
    def _loaded_model_id(self) -> str | None:
        return self._slot_pool.loaded_model_id

    @_loaded_model_id.setter
    def _loaded_model_id(self, value: str | None) -> None:
        self._slot_pool.loaded_model_id = value

    @property
    def _loaded_model_path(self) -> str | None:
        return self._slot_pool.loaded_model_path

    @_loaded_model_path.setter
    def _loaded_model_path(self, value: str | None) -> None:
        self._slot_pool.loaded_model_path = value

    @property
    def _accel_backend(self) -> str:
        return self._slot_pool.accel_backend

    @_accel_backend.setter
    def _accel_backend(self, value: str) -> None:
        self._slot_pool.accel_backend = value

    @property
    def models_dir(self) -> Path:
        return self._models_dir

    def _load_persisted_overrides(self) -> None:
        cfg_file = self.settings.get_local_model_settings_file()
        data = read_json_file(cfg_file)
        if not isinstance(data, dict):
            return
        if data.get("models_dir"):
            self._models_dir = resolve_project_path(str(data["models_dir"]))
        if data.get("active_model"):
            self._active_model = str(data["active_model"]).strip() or None

    def _save_persisted_overrides(self) -> None:
        cfg_file = self.settings.get_local_model_settings_file()
        try:
            loaded = read_json_file(cfg_file)
            existing = dict(loaded) if isinstance(loaded, dict) else {}
            existing["models_dir"] = str(self._models_dir)
            existing["active_model"] = self._active_model or ""
            write_json_atomic(cfg_file, existing)
        except Exception as exc:
            logger.warning("Could not save local model settings override %s: %s", cfg_file, exc)

    @staticmethod
    def _runtime_available() -> tuple[bool, str | None]:
        return ModelHardwareAdvisor.runtime_available()

    @staticmethod
    def _query_gpu_vram_mb() -> tuple[float, float] | None:
        return ModelHardwareAdvisor.query_gpu_vram_mb()

    def _select_compute_strategy(self, model_path: str | None = None) -> tuple[str, int]:
        return self._advisor.select_compute_strategy(model_path, vram_probe=self._query_gpu_vram_mb)

    def _scanner(self) -> ModelDirectoryScanner:
        self._models_dir.mkdir(parents=True, exist_ok=True)
        return ModelDirectoryScanner(self._models_dir)

    @staticmethod
    def _strip_gguf_ext(name: str) -> str:
        return name[:-5] if name.lower().endswith(".gguf") else name

    @classmethod
    def model_matches(cls, target: str, available_models: list[str]) -> bool:
        """Match a target model name or auto keyword against installed logical GGUF models."""
        if is_auto_model_alias(target):
            return len(available_models) > 0
        normalized = target.strip().replace("\\", "/")
        target_base = cls._strip_gguf_ext(normalized).casefold()
        target_leaf = cls._strip_gguf_ext(normalized.rsplit("/", 1)[-1]).casefold()
        for m in available_models:
            m_norm = m.replace("\\", "/")
            if m_norm == normalized or m_norm.casefold() == normalized.casefold():
                return True
            leaf = m_norm.rsplit("/", 1)[-1]
            if leaf.casefold() == normalized.casefold():
                return True
            if cls._strip_gguf_ext(m_norm).casefold() == target_base:
                return True
            if cls._strip_gguf_ext(leaf).casefold() == target_leaf:
                return True
        return False

    def _find_matching_model(self, target: str | None, installed_names: list[str]) -> str | None:
        if is_auto_model_alias(target):
            return installed_names[0] if installed_names else None
        for name in installed_names:
            if self.model_matches(target or "", [name]):
                return name
        return None

    async def list_models(self) -> list[ModelItem]:
        """Scan the configured models directory and return validated local GGUF models."""
        items = await asyncio.to_thread(self._scanner().scan)
        active_target = self._active_model or self.settings.ACTIVE_MODEL
        installed_names = [m.name for m in items]
        matched_active = (
            self._find_matching_model(active_target, installed_names)
            if active_target
            else (items[0].name if items else None)
        )
        for item in items:
            item.is_active = bool(matched_active and item.name == matched_active)
            item.is_loaded = bool(self._loaded_model_id and item.name == self._loaded_model_id)
        return items

    async def resolve_active_model(self) -> str:
        """Resolve the active local GGUF model or auto-select the first available model."""
        models = await self.list_models()
        installed_names = [m.name for m in models]

        for candidate in (self._active_model, self.settings.ACTIVE_MODEL):
            if candidate:
                matched = self._find_matching_model(candidate, installed_names)
                if matched:
                    return matched

        if installed_names:
            self._active_model = installed_names[0]
            logger.info("Auto-discovered local GGUF model: %s", self._active_model)
            return self._active_model

        return self._active_model or self.settings.ACTIVE_MODEL or ""

    def set_active_model(self, model_name: str) -> str:
        """Select a local GGUF model as active (validating existence in models_dir)."""
        resolved = self._scanner().resolve_model(model_name)
        if not resolved:
            raise ModelNotFoundException(model_name)
        self._active_model = resolved.name
        self._save_persisted_overrides()
        logger.info("Active local GGUF model set to: %s", resolved.name)
        return resolved.name

    async def activate_and_load(self, model_name: str) -> tuple[str, bool, str]:
        """Set the active local GGUF model and load it into memory immediately."""
        resolved = await asyncio.to_thread(self._scanner().resolve_model, model_name)
        if not resolved:
            raise ModelNotFoundException(model_name)
        self._active_model = resolved.name
        self._save_persisted_overrides()
        logger.info("Active local GGUF model set to: %s", resolved.name)
        await self._ensure_model_loaded(resolved.name)
        return resolved.name, self._loaded_model_id == resolved.name, self._accel_backend

    async def set_models_directory(self, directory_path: str) -> tuple[Path, list[ModelItem]]:
        """Change and persist the local GGUF models directory and unload any prior model."""
        resolved_dir = resolve_project_path(directory_path.strip())
        if resolved_dir.exists() and not resolved_dir.is_dir():
            raise ModelLoadException(f"Path '{resolved_dir}' exists and is not a directory.")
        resolved_dir.mkdir(parents=True, exist_ok=True)

        async with self._load_lock:
            await self._slot_pool.unload_locked()
            self._models_dir = resolved_dir
            self._active_model = None
            self._save_persisted_overrides()

        models = await self.list_models()
        if models:
            self._active_model = models[0].name
            self._save_persisted_overrides()
        return self._models_dir, models

    async def unload_model(self) -> None:
        async with self._load_lock:
            await self._slot_pool.unload_locked()

    @staticmethod
    def _unlink_model_files(primary_path: Path) -> None:
        shard_match = SHARD_PATTERN.match(primary_path.name)
        if shard_match:
            base = shard_match.group("base")
            for sibling in primary_path.parent.glob(f"{base}-*-of-*.gguf"):
                sibling.unlink(missing_ok=True)
        primary_path.unlink(missing_ok=True)
        meta_path = primary_path.with_name(f"{primary_path.name}.meta.json")
        meta_path.unlink(missing_ok=True)

    async def delete_model(self, model_name: str) -> bool:
        """Unload (if active) and delete a local GGUF model and its metadata/shards."""
        resolved = await asyncio.to_thread(self._scanner().resolve_model, model_name)
        if not resolved:
            return False

        primary_path = Path(resolved.path).resolve()
        if not primary_path.is_relative_to(self._models_dir.resolve()):
            return False

        async with self._load_lock:
            if self._loaded_model_id == resolved.name:
                await self._slot_pool.unload_locked()
            if self._active_model == resolved.name:
                self._active_model = None
                self._save_persisted_overrides()

        await asyncio.to_thread(self._unlink_model_files, primary_path)
        return True

    def _probe_compute_strategy_sync(self, active: str, model_available: bool) -> str:
        resolved_path = None
        if model_available:
            resolved = self._scanner().resolve_model(active)
            if resolved:
                resolved_path = str(resolved.path)
        backend, _ = self._select_compute_strategy(resolved_path)
        return backend

    async def get_status(self) -> LocalModelStatusResponse:
        """Return runtime readiness, active model, models directory, and installed GGUFs."""
        runtime_ok, runtime_err = self._runtime_available()
        models = await self.list_models()
        model_names = [m.name for m in models]
        active = await self.resolve_active_model() if models else ""
        model_available = bool(active and self.model_matches(active, model_names))
        accel_backend = self._accel_backend
        if self._llama is None:
            accel_backend = await asyncio.to_thread(
                self._probe_compute_strategy_sync, active, model_available
            )

        return LocalModelStatusResponse(
            ready=runtime_ok,
            model_available=model_available,
            active_model=active,
            loaded_model=self._loaded_model_id,
            models_dir=str(self._models_dir),
            accel_backend=accel_backend,
            installed_models=model_names,
            error=runtime_err,
        )

    def _instantiate_llama_sync(self, model_path: str) -> tuple[Any, str]:
        return self._advisor.instantiate_llama_sync(
            model_path,
            strategy_selector=self._select_compute_strategy,
        )

    async def _resolve_model_for_inference(self, model_name: str | None) -> ModelItem:
        models = await self.list_models()
        if not models:
            raise ModelNotInstalledException(
                f"No local GGUF models found in '{self._models_dir}'. Download one from Hugging Face or place a .gguf file there."
            )

        target_name = model_name
        if is_auto_model_alias(target_name):
            target_name = await self.resolve_active_model()

        resolved = await asyncio.to_thread(self._scanner().resolve_model, target_name or "")
        if not resolved:
            raise ModelNotFoundException(target_name or "")
        return resolved

    async def _ensure_model_loaded(self, model_name: str | None) -> tuple[str, Any]:
        resolved = await self._resolve_model_for_inference(model_name)
        inst = await self._slot_pool.ensure_loaded(
            resolved.name,
            resolved.path,
            self._instantiate_llama_sync,
        )
        return resolved.name, inst

    async def _acquire_llama_slot(self, model_name: str | None) -> tuple[str, Any, asyncio.Lock]:
        """Return an idle Llama instance (spawning an extra slot if needed up to concurrency limit)."""
        resolved = await self._resolve_model_for_inference(model_name)
        inst, lock = await self._slot_pool.acquire_slot(
            resolved.name,
            resolved.path,
            self._instantiate_llama_sync,
        )
        return resolved.name, inst, lock

    @staticmethod
    def _normalize_messages(messages: list[ChatMessage]) -> list[dict[str, str]]:
        """Merge all system messages into index 0 so strict Jinja templates (e.g. Qwen3.5) never reject mid-list system messages."""
        system_parts: list[str] = []
        other_messages: list[dict[str, str]] = []
        for m in messages:
            if m.role == "system":
                if m.content.strip():
                    system_parts.append(m.content.strip())
            else:
                other_messages.append({"role": m.role, "content": m.content})
        if system_parts:
            return [{"role": "system", "content": "\n\n".join(system_parts)}, *other_messages]
        return other_messages

    @classmethod
    def _run_chat_sync(cls, llama_instance: Any, request: ChatRequest) -> dict[str, Any]:
        messages = cls._normalize_messages(request.messages)
        kwargs: dict[str, Any] = {"messages": messages}
        if request.temperature is not None:
            kwargs["temperature"] = request.temperature
        if request.max_tokens is not None:
            kwargs["max_tokens"] = request.max_tokens
        return llama_instance.create_chat_completion(**kwargs)

    async def generate_chat(self, request: ChatRequest) -> ChatResponse:
        """Execute local chat completion against the active or requested GGUF model."""
        start_time = time.perf_counter()
        resolved_name, llama_instance, slot_lock = await self._acquire_llama_slot(request.model)

        try:
            async with slot_lock:
                raw = await asyncio.wait_for(
                    asyncio.to_thread(self._run_chat_sync, llama_instance, request),
                    timeout=self.settings.MODEL_INFERENCE_TIMEOUT_SECONDS,
                )
        except TimeoutError as exc:
            raise InferenceTimeoutException(self.settings.MODEL_INFERENCE_TIMEOUT_SECONDS) from exc
        except Exception as exc:
            raise ModelLoadException(
                f"Inference failed for model '{resolved_name}': {exc}",
                details={"model": resolved_name},
            ) from exc

        choices = raw.get("choices") or []
        if not choices or not isinstance(choices[0], dict):
            raise ModelLoadException(f"Model '{resolved_name}' returned no completion choices.")

        message_data = choices[0].get("message") or {}
        content = str(message_data.get("content") or "").strip() or " "
        usage = raw.get("usage") or {}
        eval_count = usage.get("completion_tokens")
        duration_ms = round((time.perf_counter() - start_time) * 1000.0, 2)

        return ChatResponse(
            message=ChatMessage(role="assistant", content=content),
            model=resolved_name,
            done=True,
            eval_count=eval_count,
            duration_ms=duration_ms,
        )

    async def stream_chat(
        self,
        request: ChatRequest,
        cancel_event: asyncio.Event | None = None,
    ) -> AsyncIterator[str]:
        """Stream local chat completion tokens from the active or requested GGUF model."""
        resolved_name, llama_instance, slot_lock = await self._acquire_llama_slot(request.model)
        timeout = float(self.settings.MODEL_INFERENCE_TIMEOUT_SECONDS)

        def _worker(loop: asyncio.AbstractEventLoop, queue: asyncio.Queue[tuple[str, Any]]) -> None:
            try:
                messages = self._normalize_messages(request.messages)
                kwargs: dict[str, Any] = {"messages": messages, "stream": True}
                if request.temperature is not None:
                    kwargs["temperature"] = request.temperature
                if request.max_tokens is not None:
                    kwargs["max_tokens"] = request.max_tokens

                in_reasoning = False
                for chunk in llama_instance.create_chat_completion(**kwargs):
                    if cancel_event is not None and cancel_event.is_set():
                        break
                    choices = chunk.get("choices") or []
                    if not choices or not isinstance(choices[0], dict):
                        continue
                    delta = choices[0].get("delta") or {}
                    reasoning = delta.get("reasoning_content")
                    if reasoning:
                        if not in_reasoning:
                            in_reasoning = True
                            loop.call_soon_threadsafe(queue.put_nowait, ("token", "<think>"))
                        loop.call_soon_threadsafe(queue.put_nowait, ("token", str(reasoning)))
                    token = delta.get("content")
                    if token:
                        if in_reasoning:
                            in_reasoning = False
                            loop.call_soon_threadsafe(queue.put_nowait, ("token", "</think>\n"))
                        loop.call_soon_threadsafe(queue.put_nowait, ("token", str(token)))
                if in_reasoning:
                    loop.call_soon_threadsafe(queue.put_nowait, ("token", "</think>\n"))
                loop.call_soon_threadsafe(queue.put_nowait, ("done", None))
            except Exception as exc:
                wrapped = ModelLoadException(
                    f"Streaming inference failed for model '{resolved_name}': {exc}",
                    details={"model": resolved_name},
                )
                wrapped.__cause__ = exc
                loop.call_soon_threadsafe(queue.put_nowait, ("error", wrapped))

        async with slot_lock:
            async for token in async_thread_stream(
                _worker,
                timeout=timeout,
                timeout_exc_factory=lambda: InferenceTimeoutException(
                    self.settings.MODEL_INFERENCE_TIMEOUT_SECONDS
                ),
                thread_name="nexora-gguf-stream",
                cancel_event=cancel_event,
            ):
                yield token
