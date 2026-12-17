"""Hardware compute advisor and concurrent llama.cpp inference slot pool."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import gc
import inspect
import logging
from pathlib import Path
import subprocess
from typing import Any

from backend.app.core.config import Settings
from backend.app.core.exceptions import ModelLoadException

logger = logging.getLogger("nexora.local_models.runtime")


class ModelHardwareAdvisor:
    """Selects GPU/shared/CPU offload strategy and instantiates llama.cpp runtimes."""

    def __init__(self, settings: Settings):
        self.settings = settings

    @staticmethod
    def runtime_available() -> tuple[bool, str | None]:
        try:
            import llama_cpp  # noqa: F401
            return True, None
        except Exception as exc:
            return False, f"llama-cpp-python is unavailable: {exc}"

    @staticmethod
    def query_gpu_vram_mb() -> tuple[float, float] | None:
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

    def select_compute_strategy(
        self,
        model_path: str | None = None,
        *,
        vram_probe: Callable[[], tuple[float, float] | None] | None = None,
    ) -> tuple[str, int]:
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

        vram = (vram_probe or self.query_gpu_vram_mb)()
        if vram is None:
            if configured > 0:
                return "gpu", configured
            return "cpu", 0

        total_mb, free_mb = vram
        if free_mb <= 512:
            return "cpu", 0

        if model_path and Path(model_path).exists():
            model_size_mb = Path(model_path).stat().st_size / (1024 * 1024)
            if free_mb >= model_size_mb * 0.95 or (
                total_mb >= model_size_mb * 1.15 and free_mb >= model_size_mb * 0.85
            ):
                return "gpu", -1 if configured < 0 else configured
            usable_mb = max(0.0, free_mb - 300.0)
            fraction = usable_mb / max(model_size_mb, 1.0)
            layers = max(1, min(31, int(fraction * 32)))
            return "shared", layers

        if free_mb >= 4096:
            return "gpu", -1 if configured < 0 else configured
        return "shared", 16

    def _resolve_n_ctx(self, model_path: str, backend: str) -> int:
        """Select context window: explicit MODEL_N_CTX if > 0, else scale up to n_ctx_train (0)."""
        if self.settings.MODEL_N_CTX > 0:
            return self.settings.MODEL_N_CTX
        if backend == "cpu":
            return 32768

        model_size_mb = 0.0
        if model_path and Path(model_path).exists():
            model_size_mb = Path(model_path).stat().st_size / (1024 * 1024)

        vram = self.query_gpu_vram_mb()
        if vram is None:
            return 32768

        headroom_mb = max(0.0, vram[1] - model_size_mb)
        if headroom_mb >= 16384:
            return 0
        if headroom_mb >= 4096:
            return 65536
        if headroom_mb >= 1500:
            return 32768
        return 16384

    def instantiate_llama_sync(
        self,
        model_path: str,
        *,
        strategy_selector: Callable[[str | None], tuple[str, int]] | None = None,
    ) -> tuple[Any, str]:
        """Load a Llama instance synchronously with GPU -> shared -> CPU fallback."""
        try:
            from llama_cpp import Llama
        except Exception as exc:
            raise ModelLoadException(
                f"llama-cpp-python is not installed or failed to import: {exc}"
            ) from exc

        threads = self.settings.MODEL_N_THREADS or None
        backend, n_gpu = (strategy_selector or self.select_compute_strategy)(model_path)
        n_ctx = self._resolve_n_ctx(model_path, backend)

        try:
            sig = inspect.signature(Llama.__init__)
            accepts_kwargs = any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
            )
            supported_params = set(sig.parameters.keys())
        except Exception:
            accepts_kwargs = False
            supported_params = set()

        attempts: list[tuple[int, str]] = []
        if n_gpu != 0:
            attempts.append((n_gpu, backend))
            if backend == "gpu":
                attempts.append((16, "shared"))
        attempts.append((0, "cpu"))

        last_exc: Exception | None = None
        for layers, label in attempts:
            kwargs: dict[str, Any] = {
                "model_path": model_path,
                "n_ctx": n_ctx,
                "n_gpu_layers": layers,
                "n_threads": threads,
                "verbose": False,
            }
            extra_gpu_opts: dict[str, Any] = {
                "n_batch": max(512, int(self.settings.MODEL_N_BATCH)),
                "flash_attn": bool(self.settings.MODEL_FLASH_ATTN),
            }
            if layers != 0:
                extra_gpu_opts["offload_kqv"] = True
                extra_gpu_opts["op_offload"] = True
            for k, v in extra_gpu_opts.items():
                if accepts_kwargs or k in supported_params:
                    kwargs[k] = v

            try:
                instance = Llama(**kwargs)
                return instance, label
            except Exception as exc:
                last_exc = exc
                logger.warning(
                    "Model load (%s, n_gpu_layers=%s) failed (%s)%s",
                    label,
                    layers,
                    exc,
                    "; trying fallback." if layers != 0 else ".",
                )

        raise ModelLoadException(
            f"Failed to load GGUF model '{model_path}': {last_exc}",
            details={"model_path": model_path},
        ) from last_exc


class LlamaSlotPool:
    """Manages loaded llama.cpp instances and per-slot execution locks safely."""

    def __init__(self, settings: Settings, advisor: ModelHardwareAdvisor):
        self.settings = settings
        self.advisor = advisor
        self.load_lock = asyncio.Lock()
        self.llama: Any = None
        self.instance_pool: list[tuple[Any, asyncio.Lock]] = []
        self.loaded_model_id: str | None = None
        self.loaded_model_path: str | None = None
        self.accel_backend: str = "cpu"

    @staticmethod
    def _close_instance(inst: Any) -> None:
        close_fn = getattr(inst, "close", None)
        if callable(close_fn):
            try:
                close_fn()
            except Exception:
                pass

    async def unload_locked(self) -> None:
        """Close all loaded slots after draining any active per-slot locks (caller holds load_lock)."""
        pool_snapshot = list(self.instance_pool)
        self.instance_pool.clear()
        for inst, slot_lock in pool_snapshot:
            async with slot_lock:
                if inst is not None and inst is not self.llama:
                    self._close_instance(inst)
        self.loaded_model_path = None
        if self.llama is not None:
            self._close_instance(self.llama)
            self.llama = None
            self.loaded_model_id = None
            gc.collect()

    async def ensure_loaded(
        self,
        model_id: str,
        model_path: str,
        instantiate_fn: Callable[[str], tuple[Any, str]],
    ) -> Any:
        """Ensure `model_id` is loaded as the active slot pool, unloading any prior model."""
        async with self.load_lock:
            if self.llama is not None and self.loaded_model_id == model_id:
                if not self.instance_pool:
                    self.instance_pool.append((self.llama, asyncio.Lock()))
                self.loaded_model_path = model_path
                return self.llama

            await self.unload_locked()
            logger.info("Loading local GGUF model '%s' from %s", model_id, model_path)
            instance, backend = await asyncio.to_thread(instantiate_fn, model_path)
            self.llama = instance
            self.instance_pool = [(instance, asyncio.Lock())]
            self.loaded_model_id = model_id
            self.loaded_model_path = model_path
            self.accel_backend = backend
            return self.llama

    async def acquire_slot(
        self,
        model_id: str,
        model_path: str,
        instantiate_fn: Callable[[str], tuple[Any, str]],
    ) -> tuple[Any, asyncio.Lock]:
        """Return an idle slot `(llama_instance, slot_lock)`, spawning up to configured concurrency."""
        primary = await self.ensure_loaded(model_id, model_path, instantiate_fn)
        async with self.load_lock:
            for inst, lock in self.instance_pool:
                if not lock.locked():
                    return inst, lock

            max_slots = max(1, int(self.settings.INFERENCE_CONCURRENCY_LIMIT))
            if self.loaded_model_path and len(self.instance_pool) < max_slots:
                try:
                    extra_inst, _ = await asyncio.to_thread(instantiate_fn, self.loaded_model_path)
                    extra_lock = asyncio.Lock()
                    self.instance_pool.append((extra_inst, extra_lock))
                    logger.info(
                        "Spawned concurrent GGUF slot %d/%d for '%s'",
                        len(self.instance_pool),
                        max_slots,
                        model_id,
                    )
                    return extra_inst, extra_lock
                except Exception as exc:
                    logger.warning(
                        "Could not spawn extra GGUF slot for '%s' (%s); sharing existing slot.",
                        model_id,
                        exc,
                    )

            if self.instance_pool:
                return self.instance_pool[0]
            return primary, asyncio.Lock()
