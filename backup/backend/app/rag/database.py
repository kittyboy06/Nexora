"""SQLite + FTS5 + vector blob storage backend for NEXORA RAG."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from backend.app.core.sqlite import BaseSqliteDatabase

CURRENT_RAG_SCHEMA_VERSION = 1

_INIT_SQL = """
CREATE TABLE IF NOT EXISTS rag_schema_migrations (
    version INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS rag_documents (
    doc_id TEXT PRIMARY KEY,
    source_type TEXT NOT NULL,
    source_id TEXT NOT NULL,
    title TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    file_mtime_ns INTEGER,
    file_size_bytes INTEGER,
    chunk_count INTEGER NOT NULL DEFAULT 0,
    total_chars INTEGER NOT NULL DEFAULT 0,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(source_type, source_id)
);

CREATE INDEX IF NOT EXISTS idx_rag_docs_source_type ON rag_documents(source_type);
CREATE INDEX IF NOT EXISTS idx_rag_docs_updated ON rag_documents(updated_at DESC);

CREATE TABLE IF NOT EXISTS rag_chunks (
    chunk_id TEXT PRIMARY KEY,
    doc_id TEXT NOT NULL REFERENCES rag_documents(doc_id) ON DELETE CASCADE,
    chunk_index INTEGER NOT NULL,
    text TEXT NOT NULL,
    text_hash TEXT NOT NULL,
    start_line INTEGER,
    end_line INTEGER,
    section_title TEXT NOT NULL DEFAULT '',
    token_estimate INTEGER NOT NULL DEFAULT 0,
    embedding BLOB NOT NULL,
    embedder_id TEXT NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS idx_rag_chunks_doc_id ON rag_chunks(doc_id, chunk_index);

CREATE VIRTUAL TABLE IF NOT EXISTS rag_chunks_fts USING fts5(
    chunk_id UNINDEXED,
    doc_id UNINDEXED,
    section_title,
    text,
    content='rag_chunks',
    content_rowid='rowid',
    tokenize='unicode61'
);

CREATE TRIGGER IF NOT EXISTS rag_chunks_ai AFTER INSERT ON rag_chunks BEGIN
    INSERT INTO rag_chunks_fts(rowid, chunk_id, doc_id, section_title, text)
    VALUES (new.rowid, new.chunk_id, new.doc_id, new.section_title, new.text);
END;

CREATE TRIGGER IF NOT EXISTS rag_chunks_ad AFTER DELETE ON rag_chunks BEGIN
    INSERT INTO rag_chunks_fts(rag_chunks_fts, rowid, chunk_id, doc_id, section_title, text)
    VALUES('delete', old.rowid, old.chunk_id, old.doc_id, old.section_title, old.text);
END;

CREATE TRIGGER IF NOT EXISTS rag_chunks_au AFTER UPDATE ON rag_chunks BEGIN
    INSERT INTO rag_chunks_fts(rag_chunks_fts, rowid, chunk_id, doc_id, section_title, text)
    VALUES('delete', old.rowid, old.chunk_id, old.doc_id, old.section_title, old.text);
    INSERT INTO rag_chunks_fts(rowid, chunk_id, doc_id, section_title, text)
    VALUES (new.rowid, new.chunk_id, new.doc_id, new.section_title, new.text);
END;
"""


class RagDatabase(BaseSqliteDatabase):
    """Manages SQLite WAL + FTS5 + float32 vector BLOB persistence for RAG."""

    def __init__(self, db_path: Optional[Path] = None) -> None:
        super().__init__(
            db_path=(db_path or Path("data/rag/nexora_rag.db")),
            init_sql=_INIT_SQL,
            schema_version=CURRENT_RAG_SCHEMA_VERSION,
            migration_table="rag_schema_migrations",
            timeout=15.0,
            log_name="nexora.rag.database",
        )
