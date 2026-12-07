"""Focused regression tests covering Step 3-5 stability, security, and refactor invariants."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.app.conversation.mcp_draft_parser import McpDraftParser
from backend.app.core.exceptions import PathTraversalException
from backend.app.core.json_utils import extract_schema_type, parse_json_or_literal, parse_markdown_frontmatter
from backend.app.research.evidence import ResearchEvidenceStore
from backend.app.research.quarantine import QuarantineManager
from backend.app.sandbox.models import SandboxRunResult, SandboxRunStatus
from backend.app.sandbox.tools import _raise_sandbox_failure
from backend.app.scheduler.database import SchedulerDatabase
from backend.app.services.windows_catalog import WindowsAppCatalog
from backend.app.tools.data_docs import FilePdfTablesTool


def test_json_utils_and_mcp_draft_parser():
    assert parse_json_or_literal("{'a': [1, 2]}") == {"a": [1, 2]}
    assert extract_schema_type({"anyOf": [{"type": "integer"}, {"type": "null"}]}) == "integer"

    multi_doc_md = "---\nname: gmail-automation\nlicense:\n---\nApache-2.0\n---\nBody text"
    fm, body = parse_markdown_frontmatter(multi_doc_md)
    assert isinstance(fm, dict)
    assert isinstance(body, str)

    raw_text = (
        'Use {"mcpServers": {"demo": {"command": "npx", "args": ["-y", "demo-mcp"]}}} '
        "and later note {braces_in_prose} are unrelated."
    )
    parsed = McpDraftParser.parse_from_text(raw_text)
    assert parsed is not None
    assert parsed["command"] == "npx"
    assert parsed["args"] == ["-y", "demo-mcp"]


def test_workspace_tool_blocks_outside_absolute_and_relative_paths(tmp_path: Path):
    ws = tmp_path / "ws"
    ws.mkdir()
    outside = tmp_path / "secret.txt"
    outside.write_text("top-secret", encoding="utf-8")

    tool = FilePdfTablesTool(ws, allow_unrestricted=False)
    with pytest.raises(PathTraversalException):
        tool.resolve_path(str(outside))
    with pytest.raises(PathTraversalException):
        tool.resolve_path("../secret.txt")


def test_windows_icon_index_preserves_negative_resource_ids(tmp_path: Path):
    fake_exe = tmp_path / "app.exe"
    fake_exe.write_bytes(b"MZ")
    assert WindowsAppCatalog.sanitize_executable_path(f'"{fake_exe}",-101') == str(fake_exe.resolve())
    assert WindowsAppCatalog.sanitize_executable_path(f"{fake_exe},0") == str(fake_exe.resolve())


def test_scheduler_db_connection_and_context_manager(tmp_path: Path):
    db = SchedulerDatabase(tmp_path / "sched.db")
    with db.connect() as conn:
        rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        assert any(r[0] == "schedules" for r in rows)
    raw_conn = db.get_connection()
    try:
        assert raw_conn.execute("SELECT 1").fetchone()[0] == 1
    finally:
        raw_conn.close()


def test_research_stores_block_traversal_task_ids(tmp_path: Path):
    ev_store = ResearchEvidenceStore(base_dir=tmp_path / "research")
    q_mgr = QuarantineManager(base_dir=tmp_path / "quarantine")

    with pytest.raises(PathTraversalException):
        ev_store.list_evidence("../../etc")
    with pytest.raises(PathTraversalException):
        q_mgr.list_quarantined_files("..\\escape")


def test_sandbox_failure_formatter_reads_dict_test_results():
    result = SandboxRunResult(
        run_id="run_test_1",
        tool_name="demo",
        status=SandboxRunStatus.TESTS_FAILED,
        test_results=[{"name": "t1", "passed": False, "error": "AssertionError: boom"}],
        source_sha256="abc123",
        timestamp="2026-12-06T00:00:00Z",
    )
    with pytest.raises(RuntimeError, match="AssertionError: boom"):
        _raise_sandbox_failure(result)
