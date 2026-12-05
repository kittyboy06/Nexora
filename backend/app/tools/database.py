"""Wave 2 Database & Data Intelligence Tools (SQLite read-only by default + schema inspection)."""

from __future__ import annotations

import asyncio
from pathlib import Path
import re
import sqlite3
from typing import Any, Optional
from pydantic import BaseModel, Field

from backend.app.models.agent import RiskLevel
from backend.app.tools.base import BaseTool
from backend.app.tools.registry import ToolRegistry

_WRITE_SQL_PATTERN = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|REPLACE|TRUNCATE|ATTACH|DETACH|VACUUM|REINDEX)\b",
    re.IGNORECASE,
)


def _resolve_db_path(raw_path: str, workspace_root: Path, unrestricted: bool) -> Path:
    p = Path(raw_path)
    resolved = p.resolve() if p.is_absolute() else (workspace_root / p).resolve()
    if not unrestricted:
        ws = workspace_root.resolve()
        if resolved != ws and ws not in resolved.parents:
            raise ValueError(f"Database path '{resolved}' is outside workspace '{ws}'.")
    return resolved


class DbSqliteQueryArgs(BaseModel):
    db_path: str = Field(..., min_length=1, description="Path to SQLite .db file")
    sql: str = Field(..., min_length=1, description="SQL query to execute (SELECT/WITH/PRAGMA in read-only mode)")
    params: list[Any] = Field(default_factory=list, description="Positional SQL bind parameters")
    read_only: bool = Field(default=True, description="Enforce read-only mode (PRAGMA query_only=ON)")
    max_rows: int = Field(default=100, ge=1, le=500, description="Maximum result rows to return")


class DbSqliteQueryTool(BaseTool):
    name = "db_sqlite_query"
    description = "Run a parameterized SQLite query (read-only by default; writes require approval)."
    risk_level = RiskLevel.SAFE
    category = "08 Database & Data"
    args_schema = DbSqliteQueryArgs

    def __init__(self, workspace_root: Path, allow_unrestricted: bool = True):
        self.workspace_root = workspace_root
        self.allow_unrestricted = allow_unrestricted

    def get_risk_level(self, raw_args: dict[str, Any]) -> RiskLevel:
        read_only = raw_args.get("read_only", True)
        sql = str(raw_args.get("sql", ""))
        if not read_only or _WRITE_SQL_PATTERN.search(sql):
            return RiskLevel.SENSITIVE
        return RiskLevel.SAFE

    async def execute(
        self,
        db_path: str,
        sql: str,
        params: Optional[list[Any]] = None,
        read_only: bool = True,
        max_rows: int = 100,
        **kwargs: Any,
    ) -> dict[str, Any]:
        target = _resolve_db_path(db_path, self.workspace_root, self.allow_unrestricted)
        if read_only and not target.exists():
            raise FileNotFoundError(f"SQLite database not found: {target}")
        if read_only and _WRITE_SQL_PATTERN.search(sql):
            raise PermissionError("Write SQL statements are blocked when read_only=True.")

        def _run() -> dict[str, Any]:
            if read_only:
                uri = f"{target.as_uri()}?mode=ro"
                conn = sqlite3.connect(uri, uri=True, timeout=10.0)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                conn = sqlite3.connect(str(target), timeout=10.0)
            try:
                if read_only:
                    conn.execute("PRAGMA query_only = ON;")
                cur = conn.execute(sql, tuple(params or []))
                columns = [desc[0] for desc in (cur.description or [])]
                if columns:
                    fetched = cur.fetchmany(max_rows + 1)
                    truncated = len(fetched) > max_rows
                    rows = [dict(zip(columns, row)) for row in fetched[:max_rows]]
                    return {
                        "db_path": str(target),
                        "read_only": read_only,
                        "columns": columns,
                        "row_count": len(rows),
                        "truncated": truncated,
                        "rows": rows,
                    }
                if not read_only:
                    conn.commit()
                return {
                    "db_path": str(target),
                    "read_only": read_only,
                    "columns": [],
                    "row_count": cur.rowcount,
                    "truncated": False,
                    "rows": [],
                }
            finally:
                conn.close()

        return await asyncio.to_thread(_run)


class DbSchemaInspectArgs(BaseModel):
    db_path: str = Field(..., min_length=1, description="Path to SQLite .db file")


class DbSchemaInspectTool(BaseTool):
    name = "db_schema_inspect"
    description = "Inspect tables, columns, indexes, and row counts in a SQLite database."
    risk_level = RiskLevel.SAFE
    category = "08 Database & Data"
    args_schema = DbSchemaInspectArgs

    def __init__(self, workspace_root: Path, allow_unrestricted: bool = True):
        self.workspace_root = workspace_root
        self.allow_unrestricted = allow_unrestricted

    async def execute(self, db_path: str, **kwargs: Any) -> dict[str, Any]:
        target = _resolve_db_path(db_path, self.workspace_root, self.allow_unrestricted)
        if not target.is_file():
            raise FileNotFoundError(f"SQLite database not found: {target}")

        def _inspect() -> dict[str, Any]:
            conn = sqlite3.connect(f"{target.as_uri()}?mode=ro", uri=True, timeout=10.0)
            try:
                conn.execute("PRAGMA query_only = ON;")
                objects = conn.execute(
                    "SELECT name, type FROM sqlite_master WHERE type IN ('table', 'view') AND name NOT LIKE 'sqlite_%' ORDER BY name"
                ).fetchall()
                tables: list[dict[str, Any]] = []
                for obj_name, obj_type in objects:
                    safe_ident = obj_name.replace('"', '""')
                    cols = [
                        {
                            "name": row[1],
                            "type": row[2],
                            "notnull": bool(row[3]),
                            "primary_key": bool(row[5]),
                        }
                        for row in conn.execute(f'PRAGMA table_info("{safe_ident}")').fetchall()
                    ]
                    indexes = [
                        row[1]
                        for row in conn.execute(f'PRAGMA index_list("{safe_ident}")').fetchall()
                    ]
                    count = conn.execute(f'SELECT COUNT(*) FROM "{safe_ident}"').fetchone()[0]
                    tables.append({
                        "name": obj_name,
                        "type": obj_type,
                        "row_count": count,
                        "columns": cols,
                        "indexes": indexes,
                    })
                return {"db_path": str(target), "table_count": len(tables), "tables": tables}
            finally:
                conn.close()

        return await asyncio.to_thread(_inspect)


def register_database_tools(
    registry: ToolRegistry,
    workspace_root: Path,
    allow_unrestricted: bool = True,
) -> list[str]:
    tools: list[BaseTool] = [
        DbSqliteQueryTool(workspace_root, allow_unrestricted),
        DbSchemaInspectTool(workspace_root, allow_unrestricted),
    ]
    for tool in tools:
        registry.register(tool)
    return [t.name for t in tools]
