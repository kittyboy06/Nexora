"""SQLite connection manager, schema setup, FTS5 virtual tables, and migrations."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from backend.app.core.sqlite import BaseSqliteDatabase

CURRENT_SCHEMA_VERSION = 1

INIT_SQL = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS durable_memory (
    id TEXT PRIMARY KEY,
    key TEXT NOT NULL,
    category TEXT NOT NULL,
    value TEXT NOT NULL,
    sensitivity TEXT NOT NULL,
    status TEXT NOT NULL,
    provenance_task_id TEXT,
    provenance_reason TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    expires_at TEXT,
    version_hash TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_memory_category ON durable_memory(category);
CREATE INDEX IF NOT EXISTS idx_memory_status ON durable_memory(status);
CREATE INDEX IF NOT EXISTS idx_memory_key ON durable_memory(key);

CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5(
    id UNINDEXED,
    key,
    category,
    value,
    content='durable_memory',
    content_rowid='rowid'
);

CREATE TRIGGER IF NOT EXISTS memory_ai AFTER INSERT ON durable_memory BEGIN
    INSERT INTO memory_fts(rowid, id, key, category, value) VALUES (new.rowid, new.id, new.key, new.category, new.value);
END;

CREATE TRIGGER IF NOT EXISTS memory_ad AFTER DELETE ON durable_memory BEGIN
    INSERT INTO memory_fts(memory_fts, rowid, id, key, category, value) VALUES('delete', old.rowid, old.id, old.key, old.category, old.value);
END;

CREATE TRIGGER IF NOT EXISTS memory_au AFTER UPDATE ON durable_memory BEGIN
    INSERT INTO memory_fts(memory_fts, rowid, id, key, category, value) VALUES('delete', old.rowid, old.id, old.key, old.category, old.value);
    INSERT INTO memory_fts(rowid, id, key, category, value) VALUES (new.rowid, new.id, new.key, new.category, new.value);
END;

CREATE TABLE IF NOT EXISTS memory_audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    memory_id TEXT NOT NULL,
    action TEXT NOT NULL,
    actor TEXT NOT NULL,
    task_id TEXT,
    details TEXT,
    timestamp TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_audit_memory_id ON memory_audit(memory_id);
"""


class MemoryDatabase(BaseSqliteDatabase):
    """Manages SQLite database initialization, WAL mode, migrations, and transactional execution."""

    def __init__(self, db_path: Optional[Path] = None) -> None:
        super().__init__(
            db_path=(db_path or Path("data/memory/nexora_memory.db")),
            init_sql=INIT_SQL,
            schema_version=CURRENT_SCHEMA_VERSION,
            migration_table="schema_migrations",
            timeout=10.0,
            log_name="nexora.memory.database",
        )
