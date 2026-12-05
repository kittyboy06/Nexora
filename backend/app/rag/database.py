"""SQLite + FTS5 + vector blob storage backend for NEXORA RAG."""

from __future__ import annotations

import contextlib
import logging
from pathlib import Path
import sqlite3
from typing import Generator, Optional

logger = logging.getLogger("nexora.rag.database")

CURRENT_RAG_SCHEMA_VERSION = 1

_INIT_SQL = """
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
PRAGMA foreign_keys = ON;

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


class RagDatabase:
    """Manages SQLite WAL + FTS5 + float32 vector BLOB persistence for RAG."""

    def __init__(self, db_path: Optional[Path] = None) -> None:
        self.db_path = (db_path or Path("data/rag/nexora_rag.db")).resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.initialize_schema()

    def get_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False, timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA synchronous = NORMAL;")
        conn.execute("PRAGMA foreign_keys = ON;")
        return conn

    @contextlib.contextmanager
    def transaction(self) -> Generator[sqlite3.Connection, None, None]:
        conn = self.get_connection()
        try:
            conn.execute("BEGIN IMMEDIATE;")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def initialize_schema(self) -> None:
        conn = self.get_connection()
        try:
            conn.executescript(_INIT_SQL)
            cur = conn.execute(
                "SELECT version FROM rag_schema_migrations WHERE version = ?",
                (CURRENT_RAG_SCHEMA_VERSION,),
            )
            if not cur.fetchone():
                import time

                now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
                conn.execute(
                    "INSERT INTO rag_schema_migrations (version, applied_at) VALUES (?, ?)",
                    (CURRENT_RAG_SCHEMA_VERSION, now_iso),
                )
                conn.commit()
            logger.info("RAG database initialized at %s (schema v%d)", self.db_path, CURRENT_RAG_SCHEMA_VERSION)
        finally:
            conn.close()

    def check_integrity(self) -> bool:
        conn = self.get_connection()
        try:
            row = conn.execute("PRAGMA integrity_check;").fetchone()
            return bool(row and row[0] == "ok")
        finally:
            conn.close()
