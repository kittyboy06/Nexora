"""SQLite WAL Tool Execution History Ledger."""

from __future__ import annotations

from datetime import datetime, timezone
import logging
from pathlib import Path
import threading
from typing import Any, Optional
from uuid import uuid4

from backend.app.core.security_scrubber import scrub_secrets
from backend.app.core.sqlite import BaseSqliteDatabase

logger = logging.getLogger("nexora.tools.ledger")

_LEDGER_INIT_SQL = """
CREATE TABLE IF NOT EXISTS tool_executions (
    execution_id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL,
    tool_name TEXT NOT NULL,
    source TEXT NOT NULL,
    status TEXT NOT NULL,
    risk_level TEXT NOT NULL,
    duration_ms REAL NOT NULL,
    summary TEXT NOT NULL,
    error TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_tool_exec_created ON tool_executions(created_at DESC);
"""


class ToolExecutionLedger(BaseSqliteDatabase):
    """Records governed tool executions into a bounded SQLite WAL ledger."""

    MAX_ROWS = 5000
    _PRUNE_INTERVAL = 50

    def __init__(self, db_path: Path):
        super().__init__(
            db_path=db_path,
            init_sql=_LEDGER_INIT_SQL,
            timeout=10.0,
            enable_foreign_keys=False,
            log_name="nexora.tools.ledger",
        )
        self._lock = threading.Lock()
        self._writes_since_prune = 0

    def record(
        self,
        task_id: str,
        tool_name: str,
        source: str,
        status: str,
        risk_level: str,
        duration_ms: float,
        summary: str = "",
        error: Optional[str] = None,
    ) -> str:
        """Persist a single tool execution entry and periodically prune overflow rows."""
        execution_id = f"tex_{uuid4().hex[:12]}"
        created_at = datetime.now(timezone.utc).isoformat()
        clean_summary = scrub_secrets((summary or "")[:400])
        clean_error = scrub_secrets(error[:400]) if error else None

        with self._lock:
            try:
                with self.transaction() as conn:
                    conn.execute(
                        """
                        INSERT INTO tool_executions (
                            execution_id, task_id, tool_name, source, status,
                            risk_level, duration_ms, summary, error, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            execution_id,
                            task_id,
                            tool_name,
                            source,
                            status,
                            risk_level,
                            float(duration_ms),
                            clean_summary,
                            clean_error,
                            created_at,
                        ),
                    )
                    self._writes_since_prune += 1
                    if self._writes_since_prune >= self._PRUNE_INTERVAL:
                        self._writes_since_prune = 0
                        conn.execute(
                            """
                            DELETE FROM tool_executions
                            WHERE execution_id IN (
                                SELECT execution_id FROM tool_executions
                                ORDER BY created_at DESC LIMIT -1 OFFSET ?
                            )
                            """,
                            (self.MAX_ROWS,),
                        )
            except Exception as exc:
                logger.warning("Failed to record tool execution ledger entry: %s", exc)
        return execution_id

    def query(
        self,
        tool_name: Optional[str] = None,
        source: Optional[str] = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """Query recent tool executions ordered newest first."""
        clauses: list[str] = []
        params: list[Any] = []
        if tool_name:
            clauses.append("tool_name = ?")
            params.append(tool_name)
        if source:
            clauses.append("source = ?")
            params.append(source)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = (
            "SELECT execution_id, task_id, tool_name, source, status, risk_level, "
            "duration_ms, summary, error, created_at FROM tool_executions "
            f"{where_sql} ORDER BY created_at DESC LIMIT ?"
        )
        params.append(max(1, min(int(limit), 500)))

        with self._lock:
            with self.connect() as conn:
                rows = conn.execute(sql, tuple(params)).fetchall()
                return [dict(row) for row in rows]
