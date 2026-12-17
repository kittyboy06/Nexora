"""Hybrid RAG Orchestration Service (Ingestion, FTS5 + Vector RRF, Capability Sync)."""

from __future__ import annotations

from collections.abc import Callable
import fnmatch
import hashlib
import json
import logging
import os
from pathlib import Path
import time
from typing import Any, Optional
import uuid

import numpy as np

from backend.app.cache.models import CacheNamespace
from backend.app.cache.store import CacheService, make_cache_key
from backend.app.core.exceptions import PathTraversalException
from backend.app.core.json_utils import read_json_file, write_json_atomic
from backend.app.core.paths import resolve_workspace_path
from backend.app.core.security_scrubber import scrub_secrets
from backend.app.rag.capability_sync import RagCapabilitySync
from backend.app.rag.chunker import (
    TextChunk,
    chunk_conversation_messages,
    chunk_text_auto,
    extract_document_chunks_and_text,
)
from backend.app.rag.database import RagDatabase
from backend.app.rag.embeddings import (
    CachedEmbeddingService,
    LlamaCppEmbeddingProvider,
    create_embedding_provider,
)
from backend.app.rag.models import (
    RagDirectoryIngestResult,
    RagDocumentRecord,
    RagIngestResult,
    RagModelConfigResponse,
    RagQueryResponse,
    RagSearchHit,
    RagSourceType,
    RagStatusResponse,
)
from backend.app.rag.retriever import RagHybridRetriever

logger = logging.getLogger("nexora.rag.service")

_SKIP_DIRS = {
    ".git", "node_modules", "__pycache__", ".venv", "venv", "bin", "obj",
    "dist", ".pytest_cache", ".vs", ".idea", "models", "rag", "cache",
}
_BINARY_EXTENSIONS = frozenset({
    ".exe", ".dll", ".pyd", ".so", ".dylib", ".bin", ".gguf", ".safetensors",
    ".pt", ".pth", ".onnx", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp",
    ".ico", ".mp3", ".wav", ".mp4", ".avi", ".mkv", ".mov", ".zip", ".7z",
    ".tar", ".gz", ".rar", ".db", ".sqlite", ".sqlite3", ".woff", ".woff2",
    ".ttf", ".eot", ".pdb", ".lib", ".a", ".o", ".obj",
})
_SUPPORTED_BINARY_DOC_EXTS = frozenset({".pdf", ".xlsx"})
_CACHEABLE_CHUNK_FILE_BYTES = 2_000_000


def _is_likely_binary(file_path: Path) -> bool:
    ext = file_path.suffix.lower()
    if ext in _SUPPORTED_BINARY_DOC_EXTS:
        return False
    if ext in _BINARY_EXTENSIONS:
        return True
    try:
        with file_path.open("rb") as fh:
            return b"\x00" in fh.read(4096)
    except OSError:
        return True


class RagService:
    """Unified Hybrid RAG engine combining SQLite FTS5 BM25 and dense cosine similarity."""

    def __init__(
        self,
        database: Optional[RagDatabase] = None,
        cache_service: Optional[CacheService] = None,
        workspace_root: Optional[Path] = None,
        allow_unrestricted_paths: bool = True,
        chunk_size_chars: int = 1200,
        chunk_overlap_chars: int = 180,
        auto_index_threshold_bytes: int = 16_384,
        embedding_model_path: str = "",
        models_dir_provider: Optional[Callable[[], Path]] = None,
        settings_file: Optional[Path] = None,
    ) -> None:
        self.db = database or RagDatabase()
        self.cache = cache_service
        self.workspace_root = (workspace_root or Path("data/workspace")).resolve()
        self.allow_unrestricted_paths = allow_unrestricted_paths
        self.chunk_size_chars = max(300, int(chunk_size_chars))
        self.chunk_overlap_chars = max(0, min(int(chunk_overlap_chars), self.chunk_size_chars // 2))
        self.auto_index_threshold_bytes = max(1024, int(auto_index_threshold_bytes))
        self._models_dir_provider = models_dir_provider
        self._settings_file = settings_file

        persisted = self._load_persisted_rag_model() if not (embedding_model_path or "").strip() else ""
        initial_model = (embedding_model_path or "").strip() or persisted
        self._configured_rag_model = self._normalize_model_ref(initial_model)

        provider = create_embedding_provider(
            embedding_model_path=self._configured_rag_model,
            models_dir=self._resolve_models_dir(),
            strict=False,
        )
        if not isinstance(provider, LlamaCppEmbeddingProvider):
            self._configured_rag_model = ""
        self.embedder = CachedEmbeddingService(provider=provider, cache_service=self.cache)
        self.retriever = RagHybridRetriever(self.db, self.embedder, self.cache)
        self.capability_sync = RagCapabilitySync(self)

    @staticmethod
    def _normalize_model_ref(model_ref: str) -> str:
        raw = (model_ref or "").strip()
        return "" if not raw or raw.lower() in ("builtin", "default", "none", "hash", "auto-builtin") else raw

    def _resolve_models_dir(self) -> Optional[Path]:
        if self._models_dir_provider is None:
            return None
        try:
            return Path(self._models_dir_provider()).resolve()
        except Exception:
            return None

    def _load_persisted_rag_model(self) -> str:
        if not self._settings_file:
            return ""
        data = read_json_file(self._settings_file, default={})
        return str(data.get("rag_embedding_model") or "").strip() if isinstance(data, dict) else ""

    def _save_persisted_rag_model(self, model_ref: str) -> None:
        if not self._settings_file:
            return
        try:
            existing = read_json_file(self._settings_file, default={})
            if not isinstance(existing, dict):
                existing = {}
            existing["rag_embedding_model"] = model_ref
            write_json_atomic(self._settings_file, existing, indent=2)
        except Exception as exc:
            logger.warning("Could not persist rag_embedding_model to %s: %s", self._settings_file, exc)

    def _list_available_gguf_models(self) -> list[str]:
        mdir = self._resolve_models_dir()
        if mdir is None or not mdir.exists():
            return []
        try:
            from backend.app.services.model_scanner import ModelDirectoryScanner

            return [m.name for m in ModelDirectoryScanner(mdir).scan()]
        except Exception:
            return []

    def close(self) -> None:
        """Release any loaded optional GGUF embedding model resources."""
        self.embedder.close()

    def resolve_path(self, raw_path: str) -> Path:
        try:
            return resolve_workspace_path(
                self.workspace_root,
                raw_path,
                allow_unrestricted=self.allow_unrestricted_paths,
                must_exist=False,
            )
        except PathTraversalException as exc:
            raise PermissionError(exc.message) from exc

    def _bump_retrieval_cache(self) -> None:
        if self.cache is not None:
            self.cache.bump_namespace_version(CacheNamespace.RAG_RETRIEVAL)

    @staticmethod
    def _now_iso() -> str:
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    @staticmethod
    def _row_to_document(row: Any) -> RagDocumentRecord:
        try:
            meta = json.loads(row["metadata_json"] or "{}")
        except Exception:
            meta = {}
        return RagDocumentRecord(
            doc_id=row["doc_id"],
            source_type=row["source_type"],
            source_id=row["source_id"],
            title=row["title"],
            content_hash=row["content_hash"],
            file_mtime_ns=row["file_mtime_ns"],
            file_size_bytes=row["file_size_bytes"],
            chunk_count=int(row["chunk_count"]),
            total_chars=int(row["total_chars"]),
            metadata=meta,
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def _get_existing_doc(self, source_type: str, source_id: str) -> Optional[RagDocumentRecord]:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM rag_documents WHERE source_type = ? AND source_id = ?;",
                (source_type, source_id),
            ).fetchone()
            return self._row_to_document(row) if row else None

    @staticmethod
    def _skipped_result(existing: RagDocumentRecord, source_type: str, source_id: str, title: Optional[str] = None) -> RagIngestResult:
        return RagIngestResult(
            doc_id=existing.doc_id,
            source_type=source_type,
            source_id=source_id,
            title=title or existing.title,
            chunk_count=existing.chunk_count,
            total_chars=existing.total_chars,
            skipped_unchanged=True,
        )

    def ingest_chunks(
        self,
        source_type: str | RagSourceType,
        source_id: str,
        title: str,
        chunks: list[TextChunk],
        content_hash: str,
        total_chars: int,
        metadata: Optional[dict[str, Any]] = None,
        force: bool = False,
        file_mtime_ns: Optional[int] = None,
        file_size_bytes: Optional[int] = None,
    ) -> RagIngestResult:
        """Persist pre-chunked, secret-scrubbed content and vector embeddings atomically."""
        st = source_type.value if isinstance(source_type, RagSourceType) else str(source_type)
        existing = self._get_existing_doc(st, source_id)
        if existing and not force and existing.content_hash == content_hash:
            return self._skipped_result(existing, st, source_id)

        scrubbed_chunks: list[TextChunk] = []
        for ch in chunks:
            safe_text = scrub_secrets(ch.text).strip()
            if not safe_text:
                continue
            scrubbed_chunks.append(
                TextChunk(
                    chunk_index=len(scrubbed_chunks),
                    text=safe_text,
                    start_line=ch.start_line,
                    end_line=ch.end_line,
                    section_title=scrub_secrets(ch.section_title),
                    metadata=ch.metadata,
                )
            )

        doc_id = existing.doc_id if existing else f"doc_{uuid.uuid4().hex[:12]}"
        now_iso = self._now_iso()
        created_at = existing.created_at if existing else now_iso
        meta_json = json.dumps(metadata or {}, ensure_ascii=False)

        vectors = (
            self.embedder.embed_texts([c.text for c in scrubbed_chunks])
            if scrubbed_chunks
            else np.zeros((0, self.embedder.dimension), dtype=np.float32)
        )

        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO rag_documents (
                    doc_id, source_type, source_id, title, content_hash,
                    file_mtime_ns, file_size_bytes, chunk_count, total_chars,
                    metadata_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(source_type, source_id) DO UPDATE SET
                    title = excluded.title,
                    content_hash = excluded.content_hash,
                    file_mtime_ns = excluded.file_mtime_ns,
                    file_size_bytes = excluded.file_size_bytes,
                    chunk_count = excluded.chunk_count,
                    total_chars = excluded.total_chars,
                    metadata_json = excluded.metadata_json,
                    updated_at = excluded.updated_at;
                """,
                (
                    doc_id, st, source_id, scrub_secrets(title), content_hash,
                    file_mtime_ns, file_size_bytes, len(scrubbed_chunks), int(total_chars),
                    meta_json, created_at, now_iso,
                ),
            )
            conn.execute("DELETE FROM rag_chunks WHERE doc_id = ?;", (doc_id,))

            if scrubbed_chunks:
                rows_to_insert = [
                    (
                        f"{doc_id}_c{idx}",
                        doc_id,
                        idx,
                        ch.text,
                        ch.text_hash,
                        ch.start_line,
                        ch.end_line,
                        ch.section_title,
                        ch.token_estimate,
                        vectors[idx].astype(np.float32).tobytes(),
                        self.embedder.embedder_id,
                        json.dumps(ch.metadata or {}, ensure_ascii=False),
                    )
                    for idx, ch in enumerate(scrubbed_chunks)
                ]
                conn.executemany(
                    """
                    INSERT INTO rag_chunks (
                        chunk_id, doc_id, chunk_index, text, text_hash,
                        start_line, end_line, section_title, token_estimate,
                        embedding, embedder_id, metadata_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    rows_to_insert,
                )

        self._bump_retrieval_cache()
        logger.debug("Indexed %s '%s' (%d chunks, %d chars)", st, source_id, len(scrubbed_chunks), total_chars)
        return RagIngestResult(
            doc_id=doc_id,
            source_type=st,
            source_id=source_id,
            title=title,
            chunk_count=len(scrubbed_chunks),
            total_chars=int(total_chars),
            skipped_unchanged=False,
        )

    def ingest_text(
        self,
        source_type: str | RagSourceType,
        source_id: str,
        title: str,
        text: str,
        metadata: Optional[dict[str, Any]] = None,
        force: bool = False,
        filename_hint: str = "",
    ) -> RagIngestResult:
        """Chunk and index an arbitrary text payload."""
        safe_text = scrub_secrets(text or "")
        content_hash = hashlib.sha256(safe_text.encode("utf-8")).hexdigest()
        st = source_type.value if isinstance(source_type, RagSourceType) else str(source_type)

        existing = self._get_existing_doc(st, source_id)
        if existing and not force and existing.content_hash == content_hash:
            return self._skipped_result(existing, st, source_id)

        chunks = chunk_text_auto(
            safe_text,
            filename=filename_hint or title,
            max_chars=self.chunk_size_chars,
            overlap_chars=self.chunk_overlap_chars,
        )
        return self.ingest_chunks(
            source_type=st,
            source_id=source_id,
            title=title,
            chunks=chunks,
            content_hash=content_hash,
            total_chars=len(safe_text),
            metadata=metadata,
            force=force,
        )

    def ingest_file(self, path: str | Path, force: bool = False) -> RagIngestResult:
        """Read, chunk, and index a file into the RAG store."""
        target = self.resolve_path(str(path)) if isinstance(path, str) else path.resolve()
        if not target.exists():
            raise FileNotFoundError(f"File '{path}' does not exist.")
        if not target.is_file():
            raise IsADirectoryError(f"Path '{path}' is a directory, not a file.")
        if _is_likely_binary(target):
            raise ValueError(f"File '{target.name}' appears to be an unsupported binary file.")

        stat = target.stat()
        source_id = str(target)
        existing = self._get_existing_doc(RagSourceType.FILE.value, source_id)
        if (
            existing
            and not force
            and existing.file_mtime_ns == stat.st_mtime_ns
            and existing.file_size_bytes == stat.st_size
        ):
            return self._skipped_result(existing, RagSourceType.FILE.value, source_id, title=target.name)

        def _extract_chunks_and_hash() -> tuple[list[TextChunk], str, int]:
            extracted_chunks, tot_chars = extract_document_chunks_and_text(
                target,
                max_chars=self.chunk_size_chars,
                overlap_chars=self.chunk_overlap_chars,
            )
            h = hashlib.sha256()
            for ch in extracted_chunks:
                h.update(ch.text_hash.encode("ascii"))
            return extracted_chunks, h.hexdigest(), tot_chars

        from_cache = False
        if self.cache is not None and not force and stat.st_size <= _CACHEABLE_CHUNK_FILE_BYTES:
            def _extract_cache_payload() -> dict[str, Any]:
                extracted_chunks, c_hash, tot_chars = _extract_chunks_and_hash()
                return {
                    "total_chars": tot_chars,
                    "content_hash": c_hash,
                    "chunks": [
                        {
                            "chunk_index": c.chunk_index,
                            "text": c.text,
                            "start_line": c.start_line,
                            "end_line": c.end_line,
                            "section_title": c.section_title,
                            "metadata": c.metadata,
                        }
                        for c in extracted_chunks
                    ],
                }

            payload, from_cache = self.cache.get_file_cached(
                target,
                extra_key=("rag_chunks", self.chunk_size_chars, self.chunk_overlap_chars),
                compute_fn=_extract_cache_payload,
            )
            chunks = [
                TextChunk(
                    chunk_index=c["chunk_index"],
                    text=c["text"],
                    start_line=c.get("start_line"),
                    end_line=c.get("end_line"),
                    section_title=c.get("section_title", ""),
                    metadata=c.get("metadata") or {},
                )
                for c in payload["chunks"]
            ]
            content_hash = payload["content_hash"]
            total_chars = payload["total_chars"]
        else:
            chunks, content_hash, total_chars = _extract_chunks_and_hash()

        res = self.ingest_chunks(
            source_type=RagSourceType.FILE,
            source_id=source_id,
            title=target.name,
            chunks=chunks,
            content_hash=content_hash,
            total_chars=total_chars,
            metadata={"path": source_id, "extension": target.suffix.lower()},
            force=force,
            file_mtime_ns=stat.st_mtime_ns,
            file_size_bytes=stat.st_size,
        )
        res.from_cache = from_cache
        return res

    def ingest_directory(
        self,
        path: str = ".",
        file_glob: str = "*",
        recursive: bool = True,
        max_files: int = 200,
        force: bool = False,
    ) -> RagDirectoryIngestResult:
        """Incrementally index matching text/code/document files inside a directory."""
        root = self.resolve_path(path)
        if not root.exists() or not root.is_dir():
            raise NotADirectoryError(f"Directory does not exist: {root}")

        candidates: list[Path] = []
        if recursive:
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS]
                for fname in filenames:
                    if fnmatch.fnmatch(fname, file_glob):
                        candidates.append(Path(dirpath) / fname)
                        if len(candidates) >= max_files:
                            break
                if len(candidates) >= max_files:
                    break
        else:
            for item in sorted(root.iterdir()):
                if item.is_file() and fnmatch.fnmatch(item.name, file_glob):
                    candidates.append(item)
                    if len(candidates) >= max_files:
                        break

        indexed = skipped = failed = total_chunks = 0
        errors: list[str] = []
        for fp in candidates:
            if _is_likely_binary(fp):
                continue
            try:
                res = self.ingest_file(fp, force=force)
                total_chunks += res.chunk_count
                if res.skipped_unchanged:
                    skipped += 1
                else:
                    indexed += 1
            except Exception as exc:
                failed += 1
                errors.append(f"{fp.name}: {exc}")

        return RagDirectoryIngestResult(
            directory=str(root),
            files_scanned=len(candidates),
            files_indexed=indexed,
            files_skipped_unchanged=skipped,
            files_failed=failed,
            total_chunks=total_chunks,
            errors=errors[:20],
        )

    def ingest_conversation(self, conv: Any, force: bool = False) -> RagIngestResult:
        """Index a Conversation's messages and completed work items incrementally."""
        conv_id = getattr(conv, "conversation_id", "")
        title = getattr(conv, "title", "Conversation") or "Conversation"
        messages = getattr(conv, "messages", []) or []
        work_items = getattr(conv, "work_items", []) or []

        chunks = chunk_conversation_messages(
            conversation_id=conv_id,
            title=title,
            messages=messages,
            work_items=work_items,
            max_chars=self.chunk_size_chars,
        )
        digest = hashlib.sha256()
        digest.update(title.encode("utf-8"))
        for ch in chunks:
            digest.update(ch.text_hash.encode("ascii"))

        if self.cache is not None:
            for k_suffix in ("summary", "context"):
                self.cache.delete(CacheNamespace.CONVERSATION_CONTEXT, make_cache_key(conv_id, k_suffix))

        return self.ingest_chunks(
            source_type=RagSourceType.CONVERSATION,
            source_id=conv_id,
            title=title,
            chunks=chunks,
            content_hash=digest.hexdigest(),
            total_chars=sum(len(c.text) for c in chunks),
            metadata={"conversation_id": conv_id, "message_count": len(messages)},
            force=force,
        )

    def delete_by_source(self, source_type: str | RagSourceType, source_id: str) -> bool:
        st = source_type.value if isinstance(source_type, RagSourceType) else str(source_type)
        with self.db.transaction() as conn:
            deleted = conn.execute(
                "DELETE FROM rag_documents WHERE source_type = ? AND source_id = ?;",
                (st, source_id),
            ).rowcount > 0
        if deleted:
            self._bump_retrieval_cache()
        return deleted

    def delete_document(self, doc_id: str) -> bool:
        with self.db.transaction() as conn:
            deleted = conn.execute("DELETE FROM rag_documents WHERE doc_id = ?;", (doc_id,)).rowcount > 0
        if deleted:
            self._bump_retrieval_cache()
        return deleted

    def list_documents(
        self,
        source_type: Optional[str] = None,
        query: Optional[str] = None,
        limit: int = 100,
    ) -> list[RagDocumentRecord]:
        sql = "SELECT * FROM rag_documents WHERE 1=1"
        params: list[Any] = []
        if source_type and source_type.lower() != "all":
            sql += " AND source_type = ?"
            params.append(source_type.lower())
        if query and query.strip():
            sql += " AND (title LIKE ? OR source_id LIKE ?)"
            q = f"%{query.strip()}%"
            params.extend([q, q])
        sql += " ORDER BY updated_at DESC LIMIT ?;"
        params.append(limit)

        with self.db.connect() as conn:
            return [self._row_to_document(r) for r in conn.execute(sql, params).fetchall()]

    def get_status(self) -> RagStatusResponse:
        with self.db.connect() as conn:
            agg = conn.execute(
                "SELECT COUNT(*) AS docs, COALESCE(SUM(chunk_count), 0) AS chunks, COALESCE(SUM(total_chars), 0) AS chars FROM rag_documents;"
            ).fetchone()
            by_type_rows = conn.execute(
                "SELECT source_type, COUNT(*) AS cnt FROM rag_documents GROUP BY source_type;"
            ).fetchall()
            by_type = {str(r["source_type"]): int(r["cnt"]) for r in by_type_rows}
            return RagStatusResponse(
                db_path=str(self.db.db_path),
                embedder_id=self.embedder.embedder_id,
                dimension=self.embedder.dimension,
                rag_model=self._configured_rag_model,
                is_custom_model=isinstance(self.embedder.provider, LlamaCppEmbeddingProvider),
                document_count=int(agg["docs"]) if agg else 0,
                chunk_count=int(agg["chunks"]) if agg else 0,
                total_chars=int(agg["chars"]) if agg else 0,
                by_source_type=by_type,
            )

    def get_model_config(self) -> RagModelConfigResponse:
        return RagModelConfigResponse(
            status="ok",
            model=self._configured_rag_model,
            embedder_id=self.embedder.embedder_id,
            dimension=self.embedder.dimension,
            is_custom_model=isinstance(self.embedder.provider, LlamaCppEmbeddingProvider),
            reembedded_chunks=0,
            available_models=self._list_available_gguf_models(),
        )

    def reembed_mismatched_chunks(self, batch_size: int = 64) -> int:
        target_id = self.embedder.embedder_id
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT chunk_id, text FROM rag_chunks WHERE embedder_id != ?;",
                (target_id,),
            ).fetchall()

        if not rows:
            return 0

        updated = 0
        for start in range(0, len(rows), batch_size):
            batch = rows[start : start + batch_size]
            vectors = self.embedder.embed_texts([str(r["text"]) for r in batch])
            updates = [
                (vectors[i].astype(np.float32).tobytes(), target_id, str(batch[i]["chunk_id"]))
                for i in range(len(batch))
            ]
            with self.db.transaction() as tx:
                tx.executemany("UPDATE rag_chunks SET embedding = ?, embedder_id = ? WHERE chunk_id = ?;", updates)
            updated += len(updates)
        return updated

    def set_embedding_model(self, model: str = "", reembed_existing: bool = True) -> RagModelConfigResponse:
        normalized = self._normalize_model_ref(model)
        provider = create_embedding_provider(
            embedding_model_path=normalized,
            models_dir=self._resolve_models_dir(),
            strict=True,
        )
        self.embedder.set_provider(provider)
        self._configured_rag_model = normalized
        self._save_persisted_rag_model(normalized)

        reembedded = self.reembed_mismatched_chunks() if reembed_existing else 0
        self._bump_retrieval_cache()
        logger.info(
            "RAG embedding model switched to '%s' (embedder_id=%s, dim=%d, reembedded=%d)",
            normalized or "builtin",
            self.embedder.embedder_id,
            self.embedder.dimension,
            reembedded,
        )
        return RagModelConfigResponse(
            status="ok",
            model=self._configured_rag_model,
            embedder_id=self.embedder.embedder_id,
            dimension=self.embedder.dimension,
            is_custom_model=isinstance(self.embedder.provider, LlamaCppEmbeddingProvider),
            reembedded_chunks=reembedded,
            available_models=self._list_available_gguf_models(),
        )

    # Retrieval & Capability Delegation
    def query(
        self,
        query_text: str,
        top_k: int = 6,
        source_types: Optional[list[str]] = None,
        source_ids: Optional[list[str]] = None,
        exclude_source_ids: Optional[list[str]] = None,
        exclude_message_ids: Optional[set[str]] = None,
        max_tokens: int = 1600,
        use_cache: bool = True,
    ) -> RagQueryResponse:
        return self.retriever.query(
            query_text=query_text,
            top_k=top_k,
            source_types=source_types,
            source_ids=source_ids,
            exclude_source_ids=exclude_source_ids,
            exclude_message_ids=exclude_message_ids,
            max_tokens=max_tokens,
            use_cache=use_cache,
        )

    def format_conversation_context(self, conv: Any, query_text: str, recent_window: int = 6, max_tokens: int = 1200) -> str:
        return self.retriever.format_conversation_context(conv, query_text, recent_window=recent_window, max_tokens=max_tokens)

    def format_planner_context(self, task_prompt: str, max_tokens: int = 900) -> str:
        return self.retriever.format_planner_context(task_prompt, max_tokens=max_tokens)

    @staticmethod
    def _format_tool_doc(tool: Any, registry: Any) -> tuple[str, dict[str, Any]]:
        return RagCapabilitySync.format_tool_doc(tool, registry)

    def sync_single_tool(self, tool: Any, registry: Any) -> None:
        self.capability_sync.sync_single_tool(tool, registry)

    def sync_tools(self, registry: Any) -> dict[str, int]:
        return self.capability_sync.sync_tools(registry)

    def sync_mcp_servers(self, mcp_registry: Any) -> dict[str, int]:
        return self.capability_sync.sync_mcp_servers(mcp_registry)

    def sync_skills(self, skill_manager: Any) -> dict[str, int]:
        return self.capability_sync.sync_skills(skill_manager)

    def recommend_tools(self, query_text: str, top_k: int = 12) -> list[RagSearchHit]:
        return self.capability_sync.recommend_tools(query_text, top_k=top_k)

    def recommend_skills(self, query_text: str, top_k: int = 4) -> list[str]:
        return self.capability_sync.recommend_skills(query_text, top_k=top_k)

    def format_capability_guidance(self, query_text: str, max_tools: int = 10, max_mcp: int = 3, max_tokens: int = 900) -> str:
        return self.capability_sync.format_capability_guidance(
            query_text=query_text,
            max_tools=max_tools,
            max_mcp=max_mcp,
            max_tokens=max_tokens,
        )
