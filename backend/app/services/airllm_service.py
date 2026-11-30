"""Optional AirLLM layer-wise inference runtime implementing NEXORA's ModelProvider contract."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from datetime import datetime, timezone
import gc
import importlib.util
import json
import logging
import os
from pathlib import Path
import shutil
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
from backend.app.models.local_models import ModelItem

logger = logging.getLogger("nexora.airllm")

_VALID_COMPRESSIONS = {"none", "4bit", "8bit"}


class AirLLMService:
    """Manages registered AirLLM Hugging Face models and layer-wise low-VRAM inference."""

    def __init__(
        self,
        settings: Settings,
        token_provider: Callable[[], str | None] | None = None,
    ):
        self.settings = settings
        self._token_provider = token_provider
        self._registry_file: Path = settings.get_airllm_models_file()
        self._entries: dict[str, dict[str, Any]] = {}
        self._active_model: str | None = None
        self._loaded_model_id: str | None = None
        self._model: Any = None
        self._tokenizer: Any = None
        self._accel_backend: str = "cpu"
        self._load_lock = asyncio.Lock()
        self._load_registry()

    @staticmethod
    def _module_available(name: str) -> bool:
        try:
            return importlib.util.find_spec(name) is not None
        except Exception:
            return False

    @classmethod
    def runtime_available(cls) -> tuple[bool, str | None]:
        """Check whether optional AirLLM + PyTorch + Transformers dependencies are installed."""
        missing = [pkg for pkg in ("airllm", "torch", "transformers") if not cls._module_available(pkg)]
        if missing:
            return (
                False,
                f"Optional AirLLM runtime unavailable (missing: {', '.join(missing)}). "
                "Install with: pip install airllm torch transformers accelerate",
            )
        return True, None

    def _get_hf_token(self) -> str | None:
        if self._token_provider is not None:
            try:
                tok = self._token_provider()
                if tok and tok.strip():
                    return tok.strip()
            except Exception:
                pass
        env_tok = os.environ.get("HF_TOKEN", "").strip()
        return env_tok or None

    def _load_registry(self) -> None:
        if not self._registry_file.exists():
            return
        try:
            data = json.loads(self._registry_file.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                models = data.get("models")
                if isinstance(models, dict):
                    self._entries = {
                        str(k): dict(v) for k, v in models.items() if isinstance(v, dict)
                    }
        except Exception as exc:
            logger.warning("Could not load AirLLM registry %s: %s", self._registry_file, exc)

    def _save_registry(self) -> None:
        try:
            self._registry_file.parent.mkdir(parents=True, exist_ok=True)
            payload = {"models": self._entries}
            tmp = self._registry_file.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            tmp.replace(self._registry_file)
        except Exception as exc:
            logger.warning("Could not save AirLLM registry %s: %s", self._registry_file, exc)

    def _preflight_warning(self) -> str | None:
        warnings: list[str] = []
        ready, err = self.runtime_available()
        if not ready and err:
            warnings.append(err)
        else:
            try:
                import torch
                if not torch.cuda.is_available():
                    warnings.append("CUDA GPU not detected; AirLLM layer-wise inference on CPU will be very slow.")
            except Exception:
                pass
        try:
            cache_dir = Path(os.environ.get("HF_HOME", Path.home() / ".cache" / "huggingface"))
            probe_dir = cache_dir if cache_dir.exists() else Path.cwd()
            free_gb = shutil.disk_usage(probe_dir).free / (1024 ** 3)
            if free_gb < 20.0:
                warnings.append(f"Low disk space ({free_gb:.1f} GB free) for AirLLM sharded weights.")
        except Exception:
            pass
        return " ".join(warnings) if warnings else None

    def _entry_to_item(self, repo_id: str, meta: dict[str, Any], active_id: str | None) -> ModelItem:
        compression = str(meta.get("compression") or "none")
        leaf = repo_id.rsplit("/", 1)[-1]
        return ModelItem(
            name=repo_id,
            filename=leaf,
            path=repo_id,
            size_bytes=meta.get("size_bytes"),
            modified_at=meta.get("registered_at"),
            repo_id=repo_id,
            quantization=f"AirLLM ({compression})" if compression != "none" else "AirLLM (FP16/BF16)",
            shard_count=1,
            is_active=bool(active_id and repo_id == active_id),
            is_loaded=bool(self._loaded_model_id and repo_id == self._loaded_model_id),
            runtime="airllm",
            compression=compression,
        )

    async def list_models(self) -> list[ModelItem]:
        """Return all registered AirLLM Hugging Face models."""
        active_id = self._active_model
        return [
            self._entry_to_item(repo_id, meta, active_id)
            for repo_id, meta in sorted(self._entries.items())
        ]

    @classmethod
    def model_matches(cls, target: str, available_models: list[str]) -> bool:
        """Match a target repo_id or leaf name against registered AirLLM models."""
        if not target or target.strip().lower() in ("auto", "*", "any", "default"):
            return len(available_models) > 0
        norm = target.strip().casefold()
        for m in available_models:
            if m.casefold() == norm or m.rsplit("/", 1)[-1].casefold() == norm:
                return True
        return False

    def has_model(self, name: str) -> bool:
        return self.model_matches(name, list(self._entries.keys()))

    def _resolve_repo_id(self, name: str) -> str | None:
        norm = name.strip().casefold()
        for repo_id in self._entries:
            if repo_id.casefold() == norm:
                return repo_id
        for repo_id in self._entries:
            if repo_id.rsplit("/", 1)[-1].casefold() == norm:
                return repo_id
        return None

    async def resolve_active_model(self) -> str:
        if self._active_model and self._active_model in self._entries:
            return self._active_model
        if self._entries:
            return sorted(self._entries.keys())[0]
        return ""

    async def register_model(
        self,
        repo_id: str,
        compression: str = "none",
        max_seq_len: int | None = None,
    ) -> tuple[ModelItem, str | None]:
        """Register a Hugging Face repo ID for AirLLM inference."""
        clean_id = repo_id.strip()
        if "/" not in clean_id or len(clean_id) < 3:
            raise ModelLoadException(
                f"Invalid Hugging Face repo_id '{repo_id}'. Expected format 'owner/model'."
            )
        comp = compression.strip().lower()
        if comp not in _VALID_COMPRESSIONS:
            raise ModelLoadException(f"Unsupported AirLLM compression '{compression}'. Use none, 4bit, or 8bit.")

        self._entries[clean_id] = {
            "repo_id": clean_id,
            "compression": comp,
            "max_seq_len": max_seq_len or self.settings.AIRLLM_MAX_SEQ_LEN,
            "registered_at": datetime.now(timezone.utc).isoformat(),
        }
        self._save_registry()
        warning = self._preflight_warning()
        return self._entry_to_item(clean_id, self._entries[clean_id], self._active_model), warning

    async def delete_model(self, model_name: str) -> bool:
        """Unload (if loaded) and unregister an AirLLM model."""
        repo_id = self._resolve_repo_id(model_name)
        if not repo_id:
            return False
        async with self._load_lock:
            if self._loaded_model_id == repo_id:
                self._unload_locked()
            self._entries.pop(repo_id, None)
            if self._active_model == repo_id:
                self._active_model = None
            self._save_registry()
        return True

    def _unload_locked(self) -> None:
        if self._model is not None:
            logger.info("Unloading AirLLM model '%s'", self._loaded_model_id)
            self._model = None
        if self._tokenizer is not None:
            self._tokenizer = None
        self._loaded_model_id = None
        self._accel_backend = "cpu"
        gc.collect()
        try:
            import torch
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception:
            pass

    async def unload_model(self) -> None:
        async with self._load_lock:
            self._unload_locked()

    def _instantiate_airllm_sync(self, repo_id: str, meta: dict[str, Any]) -> tuple[Any, Any, str]:
        ready, err = self.runtime_available()
        if not ready:
            raise ModelLoadException(err or "AirLLM runtime is not installed.")

        compression = str(meta.get("compression") or "none")
        if compression in ("4bit", "8bit") and not self._module_available("bitsandbytes"):
            raise ModelLoadException(
                f"AirLLM compression '{compression}' requires 'bitsandbytes'. "
                "Install bitsandbytes or register the model with compression='none'."
            )

        try:
            from airllm import AutoModel as AirAutoModel
            from transformers import AutoTokenizer
            import torch
        except Exception as exc:
            raise ModelLoadException(f"Failed importing AirLLM runtime: {exc}") from exc

        token = self._get_hf_token()
        kwargs: dict[str, Any] = {}
        if compression in ("4bit", "8bit"):
            kwargs["compression"] = compression
        if token:
            kwargs["hf_token"] = token

        try:
            model = AirAutoModel.from_pretrained(repo_id, **kwargs)
            tok_kwargs: dict[str, Any] = {"token": token} if token else {}
            tokenizer = AutoTokenizer.from_pretrained(repo_id, **tok_kwargs)
            backend = "cuda" if torch.cuda.is_available() else "cpu"
            return model, tokenizer, backend
        except Exception as exc:
            raise ModelLoadException(
                f"Failed to load AirLLM model '{repo_id}': {exc}",
                details={"repo_id": repo_id, "compression": compression},
            ) from exc

    async def activate_and_load(self, model_name: str) -> tuple[str, bool, str]:
        """Set the active AirLLM model and load its layer-wise runner."""
        repo_id = self._resolve_repo_id(model_name)
        if not repo_id:
            raise ModelNotFoundException(model_name)
        self._active_model = repo_id
        async with self._load_lock:
            if self._model is not None and self._loaded_model_id == repo_id:
                return repo_id, True, self._accel_backend
            self._unload_locked()
            model, tokenizer, backend = await asyncio.to_thread(
                self._instantiate_airllm_sync, repo_id, self._entries[repo_id]
            )
            self._model = model
            self._tokenizer = tokenizer
            self._loaded_model_id = repo_id
            self._accel_backend = backend
            return repo_id, True, backend

    async def _ensure_model_loaded(self, model_name: str | None) -> tuple[str, Any, Any, dict[str, Any]]:
        if not self._entries:
            raise ModelNotInstalledException("No AirLLM models are registered.")
        target = model_name
        if not target or target.strip().lower() in ("auto", "*", "any", "default"):
            target = await self.resolve_active_model()
        repo_id = self._resolve_repo_id(target)
        if not repo_id:
            raise ModelNotFoundException(target)

        async with self._load_lock:
            if self._model is None or self._loaded_model_id != repo_id:
                self._unload_locked()
                model, tokenizer, backend = await asyncio.to_thread(
                    self._instantiate_airllm_sync, repo_id, self._entries[repo_id]
                )
                self._model = model
                self._tokenizer = tokenizer
                self._loaded_model_id = repo_id
                self._accel_backend = backend
            return repo_id, self._model, self._tokenizer, self._entries[repo_id]

    @staticmethod
    def _format_prompt(tokenizer: Any, request: ChatRequest) -> str:
        messages = [{"role": m.role, "content": m.content} for m in request.messages]
        if hasattr(tokenizer, "apply_chat_template"):
            try:
                return str(
                    tokenizer.apply_chat_template(
                        messages, tokenize=False, add_generation_prompt=True
                    )
                )
            except Exception:
                pass
        return "\n".join(f"{m['role'].capitalize()}: {m['content']}" for m in messages) + "\nAssistant:"

    def _run_generate_sync(
        self,
        model: Any,
        tokenizer: Any,
        meta: dict[str, Any],
        request: ChatRequest,
        streamer: Any = None,
    ) -> tuple[str, int | None]:
        prompt = self._format_prompt(tokenizer, request)
        max_len = int(meta.get("max_seq_len") or self.settings.AIRLLM_MAX_SEQ_LEN)
        encoded = tokenizer(
            [prompt],
            return_tensors="pt",
            return_attention_mask=False,
            truncation=True,
            max_length=max_len,
            padding=False,
        )
        input_ids = encoded["input_ids"]
        try:
            import torch
            if torch.cuda.is_available():
                input_ids = input_ids.cuda()
        except Exception:
            pass

        gen_kwargs: dict[str, Any] = {
            "max_new_tokens": self.settings.AIRLLM_MAX_NEW_TOKENS,
            "use_cache": True,
            "return_dict_in_generate": True,
        }
        if request.temperature is not None and request.temperature > 0:
            gen_kwargs["do_sample"] = True
            gen_kwargs["temperature"] = request.temperature
        if streamer is not None:
            gen_kwargs["streamer"] = streamer

        output = model.generate(input_ids, **gen_kwargs)
        sequences = output.sequences if hasattr(output, "sequences") else output
        prompt_len = input_ids.shape[-1]
        generated_ids = sequences[0][prompt_len:]
        text = str(tokenizer.decode(generated_ids, skip_special_tokens=True)).strip() or " "
        return text, int(len(generated_ids))

    async def generate_chat(self, request: ChatRequest) -> ChatResponse:
        """Execute AirLLM layer-wise chat completion."""
        start_time = time.perf_counter()
        repo_id, model, tokenizer, meta = await self._ensure_model_loaded(request.model)
        timeout = float(self.settings.AIRLLM_INFERENCE_TIMEOUT_SECONDS)

        try:
            content, eval_count = await asyncio.wait_for(
                asyncio.to_thread(self._run_generate_sync, model, tokenizer, meta, request),
                timeout=timeout,
            )
        except TimeoutError as exc:
            raise InferenceTimeoutException(timeout) from exc
        except ModelLoadException:
            raise
        except Exception as exc:
            raise ModelLoadException(
                f"AirLLM inference failed for '{repo_id}': {exc}",
                details={"repo_id": repo_id},
            ) from exc

        duration_ms = round((time.perf_counter() - start_time) * 1000.0, 2)
        return ChatResponse(
            message=ChatMessage(role="assistant", content=content),
            model=repo_id,
            done=True,
            eval_count=eval_count,
            duration_ms=duration_ms,
        )

    async def stream_chat(
        self,
        request: ChatRequest,
        cancel_event: asyncio.Event | None = None,
    ) -> AsyncIterator[str]:
        """Stream tokens using TextIteratorStreamer when supported, else chunked fallback."""
        repo_id, model, tokenizer, meta = await self._ensure_model_loaded(request.model)
        timeout = float(self.settings.AIRLLM_INFERENCE_TIMEOUT_SECONDS)

        streamer_cls = None
        try:
            from transformers import TextIteratorStreamer
            streamer_cls = TextIteratorStreamer
        except Exception:
            streamer_cls = None

        if streamer_cls is None:
            resp = await self.generate_chat(request)
            text = resp.message.content
            for i in range(0, len(text), 24):
                if cancel_event is not None and cancel_event.is_set():
                    break
                yield text[i : i + 24]
            return

        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
        streamer = streamer_cls(tokenizer, skip_prompt=True, skip_special_tokens=True)

        def _worker() -> None:
            try:
                self._run_generate_sync(model, tokenizer, meta, request, streamer=streamer)
                loop.call_soon_threadsafe(queue.put_nowait, ("done", None))
            except TypeError:
                # Fallback if AirLLM wrapper rejects streamer kwarg
                try:
                    text, _ = self._run_generate_sync(model, tokenizer, meta, request, streamer=None)
                    loop.call_soon_threadsafe(queue.put_nowait, ("fallback", text))
                    loop.call_soon_threadsafe(queue.put_nowait, ("done", None))
                except Exception as inner_exc:
                    loop.call_soon_threadsafe(queue.put_nowait, ("error", inner_exc))
            except Exception as exc:
                loop.call_soon_threadsafe(queue.put_nowait, ("error", exc))

        def _pump_streamer() -> None:
            try:
                for token in streamer:
                    if cancel_event is not None and cancel_event.is_set():
                        break
                    if token:
                        loop.call_soon_threadsafe(queue.put_nowait, ("token", str(token)))
            except Exception:
                pass

        gen_thread = threading.Thread(target=_worker, daemon=True, name="nexora-airllm-gen")
        pump_thread = threading.Thread(target=_pump_streamer, daemon=True, name="nexora-airllm-pump")
        gen_thread.start()
        pump_thread.start()

        while True:
            if cancel_event is not None and cancel_event.is_set():
                break
            try:
                kind, payload = await asyncio.wait_for(queue.get(), timeout=timeout)
            except TimeoutError as exc:
                raise InferenceTimeoutException(timeout) from exc
            if kind == "token":
                yield payload
            elif kind == "fallback":
                for i in range(0, len(payload), 24):
                    if cancel_event is not None and cancel_event.is_set():
                        break
                    yield payload[i : i + 24]
            elif kind == "done":
                break
            elif kind == "error":
                raise ModelLoadException(
                    f"AirLLM streaming inference failed for '{repo_id}': {payload}",
                    details={"repo_id": repo_id},
                ) from payload
