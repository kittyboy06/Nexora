"""Local offline embedding providers with L1/L2 embedding cache integration."""

from __future__ import annotations

import hashlib
import logging
import math
from pathlib import Path
import re
import struct
from typing import Any, Optional, Protocol

import numpy as np

from backend.app.cache.models import CacheNamespace
from backend.app.cache.store import CacheService, make_cache_key

logger = logging.getLogger("nexora.rag.embeddings")

_WORD_RE = re.compile(r"[a-zA-Z0-9_]+")
_CAMEL_SPLIT_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|[_.\-/\\]+")


def _tokenize_terms(text: str) -> list[str]:
    """Tokenize text into normalized words plus split identifier sub-tokens."""
    raw_words = _WORD_RE.findall(text or "")
    tokens: list[str] = []
    for w in raw_words:
        lw = w.lower()
        tokens.append(lw)
        # Split snake_case / CamelCase identifiers so code & prose align semantically
        sub_parts = [p.lower() for p in _CAMEL_SPLIT_RE.split(w) if len(p) >= 2]
        if len(sub_parts) > 1:
            tokens.extend(sub_parts)
    return tokens


def _hash_bucket(token: str, dimension: int) -> tuple[int, float]:
    """Map token deterministically to (index, sign) via blake2b."""
    digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
    raw = struct.unpack("<Q", digest)[0]
    idx = raw % dimension
    sign = 1.0 if ((raw >> 63) & 1) == 0 else -1.0
    return idx, sign


class EmbeddingProvider(Protocol):
    embedder_id: str
    dimension: int

    def embed_texts(self, texts: list[str]) -> np.ndarray:
        ...

    def embed_query(self, text: str) -> np.ndarray:
        ...


class LocalHybridHashEmbedder:
    """
    Zero-network, PyInstaller-safe deterministic dense vector embedder.

    Combines word unigrams, word bigrams, and character 3..5-grams into a
    normalized 384-d float32 vector via signed feature hashing, giving strong
    lexical + subword/code-identifier similarity with microsecond latency.
    """

    def __init__(self, dimension: int = 384) -> None:
        self.dimension = int(dimension)
        self.embedder_id = f"local-hybrid-hash-v1-{self.dimension}"

    def _embed_single(self, text: str) -> np.ndarray:
        vec = np.zeros(self.dimension, dtype=np.float32)
        if not text or not text.strip():
            return vec

        tokens = _tokenize_terms(text)
        if not tokens:
            return vec

        # 1. Word unigrams (sublinear TF)
        tf: dict[str, int] = {}
        for tok in tokens:
            tf[tok] = tf.get(tok, 0) + 1
        for tok, count in tf.items():
            idx, sign = _hash_bucket(f"w:{tok}", self.dimension)
            weight = 1.0 + math.log1p(count)
            vec[idx] += sign * weight

        # 2. Word bigrams (phrase structure)
        for i in range(len(tokens) - 1):
            bg = f"b:{tokens[i]}_{tokens[i + 1]}"
            idx, sign = _hash_bucket(bg, self.dimension)
            vec[idx] += sign * 0.85

        # 3. Character 3-5 grams over compact normalized text (morphological & typo resilience)
        compact = " ".join(tokens)[:2000]
        for gram_len in (3, 4, 5):
            if len(compact) < gram_len:
                continue
            step = 1 if len(compact) <= 400 else 2
            for pos in range(0, len(compact) - gram_len + 1, step):
                cg = compact[pos : pos + gram_len]
                if "  " in cg:
                    continue
                idx, sign = _hash_bucket(f"c{gram_len}:{cg}", self.dimension)
                vec[idx] += sign * 0.35

        norm = float(np.linalg.norm(vec))
        if norm > 1e-9:
            vec /= norm
        return vec

    def embed_texts(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, self.dimension), dtype=np.float32)
        return np.vstack([self._embed_single(t) for t in texts]).astype(np.float32)

    def embed_query(self, text: str) -> np.ndarray:
        return self._embed_single(text)


class LlamaCppEmbeddingProvider:
    """Optional llama.cpp GGUF embedding provider when a dedicated embedding GGUF is configured."""

    def __init__(self, model_path: Path, n_ctx: int = 2048) -> None:
        self.model_path = model_path.resolve()
        self.embedder_id = f"llamacpp:{self.model_path.name}"
        self.n_ctx = n_ctx
        self._llama: Any = None
        self.dimension: int = 384

    def _ensure_loaded(self) -> Any:
        if self._llama is None:
            from llama_cpp import Llama

            self._llama = Llama(
                model_path=str(self.model_path),
                embedding=True,
                n_ctx=self.n_ctx,
                n_gpu_layers=0,
                verbose=False,
            )
            sample = self._llama.embed("dimension probe")
            if isinstance(sample, list) and sample and isinstance(sample[0], list):
                self.dimension = len(sample[0])
            elif isinstance(sample, list):
                self.dimension = len(sample)
        return self._llama

    def close(self) -> None:
        if self._llama is not None:
            close_fn = getattr(self._llama, "close", None)
            if callable(close_fn):
                try:
                    close_fn()
                except Exception:
                    pass
            self._llama = None

    @staticmethod
    def _normalize(arr: np.ndarray) -> np.ndarray:
        norm = float(np.linalg.norm(arr))
        return (arr / norm).astype(np.float32) if norm > 1e-9 else arr.astype(np.float32)

    def embed_texts(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, self.dimension), dtype=np.float32)
        llama = self._ensure_loaded()
        vectors = []
        for t in texts:
            raw = llama.embed(t[: self.n_ctx * 3])
            vec = raw[0] if isinstance(raw, list) and raw and isinstance(raw[0], list) else raw
            vectors.append(self._normalize(np.asarray(vec, dtype=np.float32)))
        return np.vstack(vectors)

    def embed_query(self, text: str) -> np.ndarray:
        return self.embed_texts([text])[0]


def resolve_gguf_model_path(model_ref: str, models_dir: Optional[Path] = None) -> Optional[Path]:
    """Resolve an optional RAG GGUF reference from an explicit path or models_dir inventory."""
    raw = (model_ref or "").strip()
    if not raw or raw.lower() in ("builtin", "default", "none", "hash", "auto-builtin"):
        return None
    candidate = Path(raw).expanduser()
    if candidate.is_file():
        return candidate.resolve()
    if models_dir is not None and models_dir.exists():
        try:
            from backend.app.services.model_scanner import ModelDirectoryScanner

            resolved = ModelDirectoryScanner(models_dir).resolve_model(raw)
            if resolved and Path(resolved.path).is_file():
                return Path(resolved.path).resolve()
        except Exception as exc:
            logger.debug("ModelDirectoryScanner lookup failed for '%s': %s", raw, exc)
    return None


def create_embedding_provider(
    embedding_model_path: str = "",
    models_dir: Optional[Path] = None,
    strict: bool = False,
) -> EmbeddingProvider:
    """Create configured embedding provider with safe fallback to LocalHybridHashEmbedder."""
    raw = (embedding_model_path or "").strip()
    if not raw or raw.lower() in ("builtin", "default", "none", "hash", "auto-builtin"):
        return LocalHybridHashEmbedder(dimension=384)

    resolved_path = resolve_gguf_model_path(raw, models_dir=models_dir)
    if resolved_path is None:
        msg = f"Configured RAG GGUF embedding model '{raw}' was not found."
        if strict:
            raise FileNotFoundError(msg)
        logger.warning("%s Falling back to LocalHybridHashEmbedder.", msg)
        return LocalHybridHashEmbedder(dimension=384)

    try:
        provider = LlamaCppEmbeddingProvider(resolved_path)
        provider._ensure_loaded()
        logger.info("Using LlamaCppEmbeddingProvider (%s, dim=%d)", provider.embedder_id, provider.dimension)
        return provider
    except Exception as exc:
        if strict:
            raise ValueError(f"Failed to load RAG GGUF embedding model '{resolved_path}': {exc}") from exc
        logger.warning("Falling back to LocalHybridHashEmbedder because '%s' failed: %s", resolved_path, exc)
        return LocalHybridHashEmbedder(dimension=384)


class CachedEmbeddingService:
    """Wraps an EmbeddingProvider with L1/L2 CacheService persistence."""

    def __init__(
        self,
        provider: Optional[EmbeddingProvider] = None,
        cache_service: Optional[CacheService] = None,
    ) -> None:
        self.provider: EmbeddingProvider = provider or LocalHybridHashEmbedder(dimension=384)
        self.cache = cache_service

    def set_provider(self, provider: EmbeddingProvider) -> None:
        """Swap the underlying embedding provider and release prior native resources."""
        old = self.provider
        self.provider = provider
        if old is not provider:
            close_fn = getattr(old, "close", None)
            if callable(close_fn):
                try:
                    close_fn()
                except Exception:
                    pass

    def close(self) -> None:
        close_fn = getattr(self.provider, "close", None)
        if callable(close_fn):
            close_fn()

    @property
    def embedder_id(self) -> str:
        return self.provider.embedder_id

    @property
    def dimension(self) -> int:
        return self.provider.dimension

    def embed_texts(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, self.dimension), dtype=np.float32)

        if self.cache is None:
            return self.provider.embed_texts(texts)

        results: list[Optional[np.ndarray]] = [None] * len(texts)
        miss_indices: list[int] = []
        miss_texts: list[str] = []
        keys: list[str] = []

        for idx, text in enumerate(texts):
            key = make_cache_key("emb", self.embedder_id, hashlib.sha256(text.encode("utf-8")).hexdigest())
            keys.append(key)
            cached = self.cache.get(CacheNamespace.EMBEDDINGS, key)
            if isinstance(cached, (bytes, bytearray)) and len(cached) == self.dimension * 4:
                results[idx] = np.frombuffer(cached, dtype=np.float32).copy()
            else:
                miss_indices.append(idx)
                miss_texts.append(text)

        if miss_texts:
            computed = self.provider.embed_texts(miss_texts)
            for pos, orig_idx in enumerate(miss_indices):
                vec = computed[pos].astype(np.float32)
                results[orig_idx] = vec
                self.cache.set(
                    CacheNamespace.EMBEDDINGS,
                    keys[orig_idx],
                    vec.tobytes(),
                    ttl_seconds=None,
                    scrub=False,
                )

        return np.vstack([r for r in results if r is not None]).astype(np.float32)

    def embed_query(self, text: str) -> np.ndarray:
        return self.embed_texts([text])[0]
