"""Local in-process GGUF model runtime implementing NEXORA's ModelProvider contract."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
import gc
import json
import logging
from pathlib import Path
import subprocess
import threading
import time
from typing import Any

from backend.app.core.config import Settings
from backend.app.core.exceptions import (
    InferenceTimeoutException,
    ModelLoadException,
    ModelNotFoundException,
    ModelNotInstalledException,
)
from backend.app.models.chat import ChatMessage, ChatRequest, ChatResponse
from backend.app.models.local_models import LocalModelStatusResponse, ModelItem
from backend.app.services.model_scanner import ModelDirectoryScanner, SHARD_PATTERN

logger = logging.getLogger("nexora.local_models")


class LocalModelService:
    """Manages local GGUF discovery, single-model memory lifecycle, and llama.cpp inference."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self._models_dir: Path = settings.get_models_dir()
        self._active_model: str | None = settings.ACTIVE_MODEL.strip() or None
        self._loaded_model_id: str | None = None
        self._llama: Any = None
        self._instance_pool: list[tuple[Any, asyncio.Lock]] = []
        self._loaded_model_path: str | None = None
        self._accel_backend: str = "cpu"
        self._load_lock = asyncio.Lock()
        self._load_persisted_overrides()

    def _load_persisted_overrides(self) -> None:
        cfg_file = self.settings.get_local_model_settings_file()
        if not cfg_file.exists():
            return
        try:
            data = json.loads(cfg_file.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                if data.get("models_dir"):
                    self._models_dir = Path(data["models_dir"]).resolve()
                if data.get("active_model"):
                    self._active_model = str(data["active_model"]).strip() or None
        except Exception as exc:
            logger.warning("Could not load local model settings override %s: %s", cfg_file, exc)

    def _save_persisted_overrides(self) -> None:
        cfg_file = self.settings.get_local_model_settings_file()
        try:
            cfg_file.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "models_dir": str(self._models_dir),
                "active_model": self._active_model or "",
            }
            tmp = cfg_file.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            tmp.replace(cfg_file)
        except Exception as exc:
            logger.warning("Could not save local model settings override %s: %s", cfg_file, exc)

    @property
    def models_dir(self) -> Path:
        return self._models_dir

    @staticmethod
    def _runtime_available() -> tuple[bool, str | None]:
        try:
            import llama_cpp  # noqa: F401
            return True, None
        except Exception as exc:
            return False, f"llama-cpp-python is unavailable: {exc}"

    def _scanner(self) -> ModelDirectoryScanner:
        self._models_dir.mkdir(parents=True, exist_ok=True)
        return ModelDirectoryScanner(self._models_dir)

    @staticmethod
    def _strip_gguf_ext(name: str) -> str:
        return name[:-5] if name.lower().endswith(".gguf") else name

    @classmethod
    def model_matches(cls, target: str, available_models: list[str]) -> bool:
        """Match a target model name or 'auto' keyword against installed logical GGUF models."""
        if not target or target.strip().lower() in ("auto", "*", "any", "default"):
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

    async def list_models(self) -> list[ModelItem]:
        """Scan the configured models directory and return validated local GGUF models."""
        items = await asyncio.to_thread(self._scanner().scan)
        active_target = self._active_model or self.settings.ACTIVE_MODEL
        matched_active = self._find_matching_model(active_target, [m.name for m in items]) if active_target else (items[0].name if items else None)
        for item in items:
            item.is_active = bool(matched_active and item.name == matched_active)
            item.is_loaded = bool(self._loaded_model_id and item.name == self._loaded_model_id)
        return items

    def _find_matching_model(self, target: str, installed_names: list[str]) -> str | None:
        if not target or target.strip().lower() in ("auto", "*", "any", "default"):
            return installed_names[0] if installed_names else None
        for name in installed_names:
            if self.model_matches(target, [name]):
                return name
        return None

    async def resolve_active_model(self) -> str:
        """Resolve the active local GGUF model or auto-select the first available model."""
        models = await self.list_models()
        installed_names = [m.name for m in models]

        if self._active_model:
            matched = self._find_matching_model(self._active_model, installed_names)
            if matched:
                return matched

        if self.settings.ACTIVE_MODEL:
            matched = self._find_matching_model(self.settings.ACTIVE_MODEL, installed_names)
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
        resolved_name = self.set_active_model(model_name)
        await self._ensure_model_loaded(resolved_name)
        return resolved_name, self._loaded_model_id == resolved_name, self._accel_backend

    async def set_models_directory(self, directory_path: str) -> tuple[Path, list[ModelItem]]:
        """Change and persist the local GGUF models directory and unload any prior model."""
        raw = Path(directory_path.strip())
        resolved_dir = raw.resolve() if raw.is_absolute() else (Path.cwd() / raw).resolve()
        if resolved_dir.exists() and not resolved_dir.is_dir():
            raise ModelLoadException(f"Path '{resolved_dir}' exists and is not a directory.")
        resolved_dir.mkdir(parents=True, exist_ok=True)

        async with self._load_lock:
            self._unload_locked()
            self._models_dir = resolved_dir
            self._active_model = None
            self._save_persisted_overrides()

        models = await self.list_models()
        if models:
            self._active_model = models[0].name
            self._save_persisted_overrides()
        return self._models_dir, models

    def _unload_locked(self) -> None:
        for inst, _lock in self._instance_pool:
            if inst is not None and inst is not self._llama:
                close_fn = getattr(inst, "close", None)
                if callable(close_fn):
                    try:
                        close_fn()
                    except Exception:
                        pass
        self._instance_pool.clear()
        self._loaded_model_path = None
        if self._llama is not None:
            close_fn = getattr(self._llama, "close", None)
            if callable(close_fn):
                try:
                    close_fn()
                except Exception:
                    pass
            self._llama = None
            self._loaded_model_id = None
            gc.collect()

    async def unload_model(self) -> None:
        async with self._load_lock:
            self._unload_locked()

    async def delete_model(self, model_name: str) -> bool:
        """Unload (if active) and delete a local GGUF model and its metadata/shards."""
        resolved = self._scanner().resolve_model(model_name)
        if not resolved:
            return False

        primary_path = Path(resolved.path).resolve()
        if not primary_path.is_relative_to(self._models_dir.resolve()):
            return False

        async with self._load_lock:
            if self._loaded_model_id == resolved.name:
                self._unload_locked()
            if self._active_model == resolved.name:
                self._active_model = None
                self._save_persisted_overrides()

        # Remove primary file, metadata sidecar, and any matching shards
        shard_match = SHARD_PATTERN.match(primary_path.name)
        if shard_match:
            base = shard_match.group("base")
            for sibling in primary_path.parent.glob(f"{base}-*-of-*.gguf"):
                sibling.unlink(missing_ok=True)
        primary_path.unlink(missing_ok=True)
        meta_path = primary_path.with_name(f"{primary_path.name}.meta.json")
        meta_path.unlink(missing_ok=True)
        return True

    async def get_status(self) -> LocalModelStatusResponse:
        """Return runtime readiness, active model, models directory, and installed GGUFs."""
        runtime_ok, runtime_err = self._runtime_available()
        models = await self.list_models()
        model_names = [m.name for m in models]
        active = await self.resolve_active_model() if models else ""
        model_available = bool(active and self.model_matches(active, model_names))
        accel_backend = self._accel_backend
        if self._llama is None:
            resolved_path = None
            if model_available:
                resolved = self._scanner().resolve_model(active)
                if resolved:
                    resolved_path = str(resolved.path)
            accel_backend, _ = self._select_compute_strategy(resolved_path)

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

    @staticmethod
    def _query_gpu_vram_mb() -> tuple[float, float] | None:
        """Return (total_vram_mb, free_vram_mb) if a GPU is available, else None."""
        try:
            proc = subprocess.run(
                [
                    "nvidia-smi",
                    "--query-gpu=memory.total,memory.free",
                    "--format=csv,noheader,nounits",
                ],
                capture_output=True,
                text=True,
                timeout=3,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                first_line = proc.stdout.strip().splitlines()[0]
                parts = [p.strip() for p in first_line.split(",")]
                if len(parts) >= 2:
                    return float(parts[0]), float(parts[1])
        except Exception:
            pass

        try:
            import torch  # type: ignore

            if torch.cuda.is_available():
                free_b, total_b = torch.cuda.mem_get_info()
                return total_b / (1024 * 1024), free_b / (1024 * 1024)
        except Exception:
            pass

        return None

    def _select_compute_strategy(self, model_path: str | None = None) -> tuple[str, int]:
        """Dynamically choose compute backend ('gpu', 'shared', or 'cpu') and n_gpu_layers."""
        configured = self.settings.MODEL_N_GPU_LAYERS
        if configured == 0:
            return "cpu", 0

        try:
            import llama_cpp

            supports_gpu = getattr(llama_cpp, "llama_supports_gpu_offload", None)
            if callable(supports_gpu) and not supports_gpu():
                return "cpu", 0
        except Exception:
            pass

        vram = self._query_gpu_vram_mb()
        if vram is None:
            if configured > 0:
                return "gpu", configured
            return "cpu", 0

        _total_mb, free_mb = vram
        if free_mb <= 512:
            return "cpu", 0

        if model_path and Path(model_path).exists():
            model_size_mb = Path(model_path).stat().st_size / (1024 * 1024)
            required_mb = model_size_mb * 1.15 + 300.0
            if free_mb >= required_mb:
                return "gpu", -1 if configured < 0 else configured
            usable_mb = max(0.0, free_mb - 300.0)
            fraction = usable_mb / max(model_size_mb, 1.0)
            layers = max(1, min(31, int(fraction * 32)))
            return "shared", layers

        if free_mb >= 4096:
            return "gpu", -1 if configured < 0 else configured
        return "shared", 16

    def _instantiate_llama_sync(self, model_path: str) -> tuple[Any, str]:
        try:
            from llama_cpp import Llama
        except Exception as exc:
            raise ModelLoadException(
                f"llama-cpp-python is not installed or failed to import: {exc}"
            ) from exc

        n_ctx = self.settings.MODEL_N_CTX
        threads = self.settings.MODEL_N_THREADS or None
        backend, n_gpu = self._select_compute_strategy(model_path)

        if n_gpu != 0:
            try:
                instance = Llama(
                    model_path=model_path,
                    n_ctx=n_ctx,
                    n_gpu_layers=n_gpu,
                    n_threads=threads,
                    verbose=False,
                )
                return instance, backend
            except Exception as gpu_exc:
                logger.warning(
                    "GPU model load (%s, n_gpu_layers=%s) failed (%s).",
                    backend,
                    n_gpu,
                    gpu_exc,
                )
                if backend == "gpu":
                    try:
                        instance = Llama(
                            model_path=model_path,
                            n_ctx=n_ctx,
                            n_gpu_layers=16,
                            n_threads=threads,
                            verbose=False,
                        )
                        return instance, "shared"
                    except Exception as shared_exc:
                        logger.warning(
                            "Shared GPU+CPU fallback failed (%s); falling back to CPU-only (n_gpu_layers=0).",
                            shared_exc,
                        )

        try:
            instance = Llama(
                model_path=model_path,
                n_ctx=n_ctx,
                n_gpu_layers=0,
                n_threads=threads,
                verbose=False,
            )
            return instance, "cpu"
        except Exception as cpu_exc:
            raise ModelLoadException(
                f"Failed to load GGUF model '{model_path}': {cpu_exc}",
                details={"model_path": model_path},
            ) from cpu_exc

    async def _ensure_model_loaded(self, model_name: str | None) -> tuple[str, Any]:
        models = await self.list_models()
        if not models:
            raise ModelNotInstalledException(
                f"No local GGUF models found in '{self._models_dir}'. Download one from Hugging Face or place a .gguf file there."
            )

        target_name = model_name
        if not target_name or target_name.strip().lower() in ("auto", "*", "any", "default"):
            target_name = await self.resolve_active_model()

        resolved = self._scanner().resolve_model(target_name)
        if not resolved:
            raise ModelNotFoundException(target_name)

        async with self._load_lock:
            if self._llama is not None and self._loaded_model_id == resolved.name:
                if not self._instance_pool:
                    self._instance_pool.append((self._llama, asyncio.Lock()))
                self._loaded_model_path = resolved.path
                return resolved.name, self._llama

            self._unload_locked()
            logger.info("Loading local GGUF model '%s' from %s", resolved.name, resolved.path)
            instance, backend = await asyncio.to_thread(self._instantiate_llama_sync, resolved.path)
            self._llama = instance
            self._instance_pool = [(instance, asyncio.Lock())]
            self._loaded_model_id = resolved.name
            self._loaded_model_path = resolved.path
            self._accel_backend = backend
            return resolved.name, self._llama

    async def _acquire_llama_slot(self, model_name: str | None) -> tuple[str, Any, asyncio.Lock]:
        """Return an idle Llama instance (spawning an extra slot if needed up to concurrency limit)."""
        resolved_name, primary = await self._ensure_model_loaded(model_name)
        async with self._load_lock:
            for inst, lock in self._instance_pool:
                if not lock.locked():
                    return resolved_name, inst, lock

            max_slots = max(1, int(self.settings.INFERENCE_CONCURRENCY_LIMIT))
            if self._loaded_model_path and len(self._instance_pool) < max_slots:
                try:
                    extra_inst, _ = await asyncio.to_thread(
                        self._instantiate_llama_sync, self._loaded_model_path
                    )
                    extra_lock = asyncio.Lock()
                    self._instance_pool.append((extra_inst, extra_lock))
                    logger.info(
                        "Spawned concurrent GGUF slot %d/%d for '%s'",
                        len(self._instance_pool),
                        max_slots,
                        resolved_name,
                    )
                    return resolved_name, extra_inst, extra_lock
                except Exception as exc:
                    logger.warning("Could not spawn extra GGUF slot for '%s' (%s); sharing existing slot.", resolved_name, exc)

            if self._instance_pool:
                inst, lock = self._instance_pool[0]
                return resolved_name, inst, lock
            return resolved_name, primary, asyncio.Lock()

    def _run_chat_sync(self, llama_instance: Any, request: ChatRequest) -> dict[str, Any]:
        messages = [{"role": m.role, "content": m.content} for m in request.messages]
        kwargs: dict[str, Any] = {"messages": messages}
        if request.temperature is not None:
            kwargs["temperature"] = request.temperature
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
        async with slot_lock:
            loop = asyncio.get_running_loop()
            queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()

            def _worker() -> None:
                try:
                    messages = [{"role": m.role, "content": m.content} for m in request.messages]
                    kwargs: dict[str, Any] = {"messages": messages, "stream": True}
                    if request.temperature is not None:
                        kwargs["temperature"] = request.temperature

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
                    loop.call_soon_threadsafe(queue.put_nowait, ("error", exc))

            worker = threading.Thread(target=_worker, daemon=True, name="nexora-gguf-stream")
            worker.start()

            timeout = float(self.settings.MODEL_INFERENCE_TIMEOUT_SECONDS)
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    break
                try:
                    kind, payload = await asyncio.wait_for(queue.get(), timeout=timeout)
                except TimeoutError as exc:
                    raise InferenceTimeoutException(self.settings.MODEL_INFERENCE_TIMEOUT_SECONDS) from exc
                if kind == "token":
                    yield payload
                elif kind == "done":
                    break
                elif kind == "error":
                    raise ModelLoadException(
                        f"Streaming inference failed for model '{resolved_name}': {payload}",
                        details={"model": resolved_name},
                    ) from payload
