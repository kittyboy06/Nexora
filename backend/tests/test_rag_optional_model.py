"""Tests for optional GGUF RAG embedding model configuration, persistence, and re-embedding."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
import numpy as np
import pytest

from backend.app.cache.store import CacheService
from backend.app.rag.database import RagDatabase
from backend.app.rag.embeddings import LocalHybridHashEmbedder
from backend.app.rag.router import router as rag_router
from backend.app.rag.service import RagService


class _FakeCustomEmbedder:
    """Simulates a 128-d GGUF LlamaCppEmbeddingProvider for offline testing."""

    def __init__(self, model_path: Path, n_ctx: int = 2048) -> None:
        self.model_path = model_path.resolve()
        self.embedder_id = f"llamacpp:{self.model_path.name}"
        self.dimension = 128
        self.closed = False
        self._delegate = LocalHybridHashEmbedder(dimension=128)

    def _ensure_loaded(self) -> None:
        return None

    def close(self) -> None:
        self.closed = True

    def embed_texts(self, texts: list[str]) -> np.ndarray:
        return self._delegate.embed_texts(texts)

    def embed_query(self, text: str) -> np.ndarray:
        return self._delegate.embed_query(text)


def test_optional_rag_model_switch_reembed_persistence_and_revert(tmp_path: Path):
    models_dir = tmp_path / "models"
    models_dir.mkdir(parents=True)
    gguf_file = models_dir / "nomic-embed-text-v1.5.Q4_K_M.gguf"
    gguf_file.write_bytes(b"GGUF\x03\x00\x00\x00\x00\x00\x00\x00")

    settings_file = tmp_path / "local_model_settings.json"
    settings_file.write_text(json.dumps({"active_model": "qwen3.5.gguf", "models_dir": str(models_dir)}), encoding="utf-8")

    cache = CacheService(db_path=tmp_path / "cache.db")
    db = RagDatabase(db_path=tmp_path / "rag.db")
    rag = RagService(
        database=db,
        cache_service=cache,
        workspace_root=tmp_path,
        models_dir_provider=lambda: models_dir,
        settings_file=settings_file,
    )

    # Default built-in embedder
    cfg0 = rag.get_model_config()
    assert cfg0.model == ""
    assert cfg0.is_custom_model is False
    assert cfg0.dimension == 384
    assert "nomic-embed-text-v1.5.Q4_K_M.gguf" in cfg0.available_models

    # Index sample content with default 384-d embedder
    rag.ingest_text("note", "n1", "Telemetry", "Pipeline uses SQLite WAL and hybrid RAG.")
    assert rag.query("SQLite WAL").count == 1

    # Switch to optional GGUF embedder -> re-embeds existing chunk to 128-d & persists
    with patch("backend.app.rag.embeddings.LlamaCppEmbeddingProvider", _FakeCustomEmbedder), patch(
        "backend.app.rag.service.LlamaCppEmbeddingProvider", _FakeCustomEmbedder
    ):
        cfg1 = rag.set_embedding_model("nomic-embed-text-v1.5.Q4_K_M.gguf", reembed_existing=True)
        assert cfg1.model == "nomic-embed-text-v1.5.Q4_K_M.gguf"
        assert cfg1.embedder_id == "llamacpp:nomic-embed-text-v1.5.Q4_K_M.gguf"
        assert cfg1.dimension == 128
        assert cfg1.is_custom_model is True
        assert cfg1.reembedded_chunks >= 1

        # Verify persisted alongside existing active_model
        saved = json.loads(settings_file.read_text(encoding="utf-8"))
        assert saved["active_model"] == "qwen3.5.gguf"
        assert saved["rag_embedding_model"] == "nomic-embed-text-v1.5.Q4_K_M.gguf"

        # Query works with new 128-d vectors
        q_custom = rag.query("hybrid RAG")
        assert q_custom.count == 1

        # New RagService instance loads persisted custom model automatically
        rag2 = RagService(
            database=RagDatabase(db_path=tmp_path / "rag.db"),
            cache_service=cache,
            workspace_root=tmp_path,
            models_dir_provider=lambda: models_dir,
            settings_file=settings_file,
        )
        assert rag2.get_status().rag_model == "nomic-embed-text-v1.5.Q4_K_M.gguf"
        assert rag2.get_status().is_custom_model is True

        # Revert back to built-in offline embedder
        cfg2 = rag2.set_embedding_model("", reembed_existing=True)
        assert cfg2.model == ""
        assert cfg2.is_custom_model is False
        assert cfg2.dimension == 384
        assert cfg2.reembedded_chunks >= 1
        assert rag2.query("SQLite WAL").count == 1


def test_rag_model_api_endpoints(tmp_path: Path):
    models_dir = tmp_path / "models"
    models_dir.mkdir(parents=True)
    (models_dir / "bge-small.gguf").write_bytes(b"GGUF\x03\x00\x00\x00")

    rag = RagService(
        database=RagDatabase(db_path=tmp_path / "rag.db"),
        cache_service=CacheService(db_path=tmp_path / "cache.db"),
        workspace_root=tmp_path,
        models_dir_provider=lambda: models_dir,
        settings_file=tmp_path / "settings.json",
    )
    app = FastAPI()
    app.include_router(rag_router)
    app.state.rag_service = rag
    client = TestClient(app)

    r_get = client.get("/api/rag/model")
    assert r_get.status_code == 200
    assert "bge-small.gguf" in r_get.json()["available_models"]

    # Non-existent model returns 404
    r_missing = client.post("/api/rag/model", json={"model": "does-not-exist.gguf"})
    assert r_missing.status_code == 404

    with patch("backend.app.rag.embeddings.LlamaCppEmbeddingProvider", _FakeCustomEmbedder), patch(
        "backend.app.rag.service.LlamaCppEmbeddingProvider", _FakeCustomEmbedder
    ):
        r_set = client.post("/api/rag/model", json={"model": "bge-small.gguf", "reembed_existing": True})
        assert r_set.status_code == 200
        assert r_set.json()["is_custom_model"] is True
        assert r_set.json()["embedder_id"] == "llamacpp:bge-small.gguf"
