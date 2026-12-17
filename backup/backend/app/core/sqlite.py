"""Shared SQLite WAL connection, schema migration, and transaction base."""

from __future__ import annotations

import contextlib
import logging
from pathlib import Path
import sqlite3
import time
from typing import Generator, Optional

logger = logging.getLogger("nexora.core.sqlite")


class BaseSqliteDatabase:
    """Reusable SQLite WAL database manager with one-time schema/WAL setup and safe transactions."""

    def __init__(
        self,
        db_path: Path,
        init_sql: str,
        *,
        schema_version: Optional[int] = None,
        migration_table: Optional[str] = None,
        timeout: float = 15.0,
        autocommit: bool = False,
        enable_foreign_keys: bool = True,
        busy_timeout_ms: int = 5000,
        log_name: Optional[str] = None,
    ) -> None:
        self.db_path = db_path.resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_sql = init_sql
        self._schema_version = schema_version
        self._migration_table = migration_table
        self._timeout = timeout
        self._autocommit = autocommit
        self._enable_foreign_keys = enable_foreign_keys
        self._busy_timeout_ms = busy_timeout_ms
        self._log = logging.getLogger(log_name) if log_name else logger
        self.initialize_schema()

    def _configure_connection(self, conn: sqlite3.Connection, *, set_wal: bool = False) -> sqlite3.Connection:
        conn.row_factory = sqlite3.Row
        if set_wal:
            conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA synchronous = NORMAL;")
        conn.execute(f"PRAGMA busy_timeout = {int(self._busy_timeout_ms)};")
        if self._enable_foreign_keys:
            conn.execute("PRAGMA foreign_keys = ON;")
        return conn

    def get_connection(self) -> sqlite3.Connection:
        """Open a configured SQLite connection. Caller is responsible for closing it (or use `connect()`)."""
        kwargs: dict[str, object] = {
            "check_same_thread": False,
            "timeout": self._timeout,
        }
        if self._autocommit:
            kwargs["isolation_level"] = None
        conn = sqlite3.connect(str(self.db_path), **kwargs)  # type: ignore[arg-type]
        return self._configure_connection(conn, set_wal=False)

    @contextlib.contextmanager
    def connect(self) -> Generator[sqlite3.Connection, None, None]:
        """Context-managed SQLite connection that always closes on exit."""
        conn = self.get_connection()
        try:
            yield conn
        finally:
            conn.close()

    @contextlib.contextmanager
    def transaction(self) -> Generator[sqlite3.Connection, None, None]:
        """Context-managed BEGIN IMMEDIATE transaction that commits/rolls back and closes cleanly."""
        conn = self.get_connection()
        try:
            conn.execute("BEGIN IMMEDIATE;")
            yield conn
            conn.commit()
        except Exception:
            if conn.in_transaction:
                conn.rollback()
            raise
        finally:
            conn.close()

    def initialize_schema(self) -> None:
        """Apply WAL mode, initial DDL script, and optional schema migration version row."""
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False, timeout=self._timeout)
        self._configure_connection(conn, set_wal=True)
        try:
            conn.executescript(self._init_sql)
            if self._schema_version is not None and self._migration_table:
                cur = conn.execute(
                    f"SELECT version FROM {self._migration_table} WHERE version = ?",
                    (self._schema_version,),
                )
                if not cur.fetchone():
                    now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
                    conn.execute(
                        f"INSERT INTO {self._migration_table} (version, applied_at) VALUES (?, ?)",
                        (self._schema_version, now_iso),
                    )
            conn.commit()
            if self._schema_version is not None:
                self._log.info("SQLite database initialized at %s (schema v%d)", self.db_path, self._schema_version)
            else:
                self._log.info("SQLite database initialized at %s", self.db_path)
        finally:
            conn.close()

    def check_integrity(self) -> bool:
        """Run PRAGMA integrity_check and return True when healthy."""
        with self.connect() as conn:
            row = conn.execute("PRAGMA integrity_check;").fetchone()
            return bool(row and row[0] == "ok")
