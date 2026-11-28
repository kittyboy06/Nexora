"""Unit tests for bugfixes and 9 newly registered Nexora tools."""

import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from cryptography.fernet import Fernet

from backend.app.agent.plan_validator import PlanValidator
from backend.app.agent.planner import Planner
from backend.app.core.config import Settings
from backend.app.core.exceptions import PathTraversalException
from backend.app.core.guard import InferenceGuard
from backend.app.desktop.capture import CaptureBroker
from backend.app.desktop.emergency import EmergencyStopManager
from backend.app.desktop.executor import DesktopActionExecutor
from backend.app.desktop.guard import WindowFocusGuard
from backend.app.desktop.session import TargetSessionManager
from backend.app.desktop.tools import register_desktop_tools
from backend.app.desktop.tree import AccessibilityTreeInspector
from backend.app.desktop.verifier import PostconditionVerifier
from backend.app.mcp.vault import McpVaultService
from backend.app.memory.database import MemoryDatabase
from backend.app.memory.retrieval import MemoryRetrievalEngine
from backend.app.memory.store import DurableMemoryStore
from backend.app.memory.tools import register_memory_tools
from backend.app.models.agent import RiskLevel
from backend.app.models.model_profile import TaskKind
from backend.app.sandbox.bridge import GeneratedToolBridgeManager
from backend.app.sandbox.evidence import SandboxEvidenceStore
from backend.app.sandbox.registry import GeneratedToolRegistry
from backend.app.sandbox.runners.job_object import Win32JobObjectRunner
from backend.app.sandbox.service import SandboxOrchestrationService
from backend.app.sandbox.tools import register_sandbox_tools
from backend.app.sandbox.validator import AstSecurityValidator
from backend.app.scheduler.database import SchedulerDatabase
from backend.app.scheduler.service import SchedulerService
from backend.app.scheduler.store import ScheduleStore
from backend.app.scheduler.tools import register_scheduler_tools
from backend.app.services.filesystem_service import FilesystemService
from backend.app.services.local_model_service import LocalModelService
from backend.app.services.model_registry import HybridModelRouter
from backend.app.services.terminal_service import TerminalService
from backend.app.tools.connectors import register_connector_tools
from backend.app.tools.filesystem import register_filesystem_tools
from backend.app.tools.registry import ToolRegistry
from backend.tests.fixtures.desktop_mock_adapter import MockDesktopAdapter


def _create_minimal_xlsx(dest: Path) -> None:
    content_types = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '</Types>'
    )
    sheet1 = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<sheetData>'
        '<row r="1"><c r="A1" t="inlineStr"><is><t>Item</t></is></c>'
        '<c r="B1" t="inlineStr"><is><t>Total</t></is></c></row>'
        '<row r="2"><c r="A2" t="inlineStr"><is><t>Acme Invoice</t></is></c>'
        '<c r="B2"><v>1250</v></c></row>'
        '</sheetData></worksheet>'
    )
    with zipfile.ZipFile(dest, "w") as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("xl/worksheets/sheet1.xml", sheet1)


@pytest.mark.asyncio
async def test_desktop_inspect_tree_blocks_shielded_window(tmp_path: Path):
    adapter = MockDesktopAdapter()
    guard = WindowFocusGuard(adapter)
    session = TargetSessionManager(adapter, guard)
    capture = CaptureBroker(adapter, storage_dir=tmp_path / "dq")
    tree = AccessibilityTreeInspector(adapter)
    verifier = PostconditionVerifier(tree)
    emergency = EmergencyStopManager()
    executor = DesktopActionExecutor(adapter, guard, capture, tree, verifier, emergency, settle_delay_sec=0.0)
    registry = ToolRegistry()
    register_desktop_tools(registry, session, tree, capture, executor, emergency)

    tool = registry.get("desktop_inspect_tree")
    assert tool is not None
    res = await tool.execute(hwnd=9001, max_depth=3)
    assert "error" in res
    assert "shielded" in res["error"].lower()


def test_router_fallback_and_planner_mixed_research(tmp_path: Path):
    kind_app = HybridModelRouter._fallback_kind("List installed Windows applications and search for Notepad.")
    assert kind_app != TaskKind.RESEARCH

    kind_web = HybridModelRouter._fallback_kind("Search the web for competitor AI agent pricing and save a report.")
    assert kind_web == TaskKind.RESEARCH

    settings = Settings(WORKSPACE_DIR=str(tmp_path))
    registry = ToolRegistry()
    fs = FilesystemService(workspace_root=tmp_path)
    register_filesystem_tools(registry, fs)
    planner = Planner(
        model_service=LocalModelService(settings=settings),
        validator=PlanValidator(registry, settings),
        registry=registry,
        settings=settings,
        guard=InferenceGuard(),
    )
    mixed_prompt = planner._build_system_prompt(
        task_kind=TaskKind.RESEARCH,
        prompt="Search the web for pricing and save a Markdown report to reports/out.md.",
    )
    assert '"file_create"' in mixed_prompt


@pytest.mark.asyncio
async def test_memory_propose_and_recall(tmp_path: Path):
    db = MemoryDatabase(db_path=tmp_path / "mem.db")
    store = DurableMemoryStore(database=db)
    retrieval = MemoryRetrievalEngine(store=store, database=db)
    registry = ToolRegistry()
    register_memory_tools(registry, retrieval, store)

    propose_tool = registry.get("memory_propose")
    assert propose_tool is not None
    assert propose_tool.risk_level == RiskLevel.SENSITIVE

    saved = await propose_tool.execute(key="preferred_shell", value="Always prefer pytest -q", category="user_preference")
    assert saved["status"] == "ACTIVE"

    query_tool = registry.get("memory_query")
    found = await query_tool.execute(query="pytest")
    assert found["count"] >= 1


@pytest.mark.asyncio
async def test_scheduler_tools_create_and_list(tmp_path: Path):
    db = SchedulerDatabase(tmp_path / "sched.db")
    store = ScheduleStore(db)
    svc = SchedulerService(store=store, task_manager=MagicMock())
    registry = ToolRegistry()
    register_scheduler_tools(registry, svc)

    create_tool = registry.get("scheduler_create_job")
    list_tool = registry.get("scheduler_list_jobs")
    assert create_tool.risk_level == RiskLevel.SENSITIVE
    assert list_tool.risk_level == RiskLevel.SAFE

    created = await create_tool.execute(
        name="Daily Log Check",
        prompt_template="Check workspace logs",
        trigger_type="CRON",
        trigger_expression="0 9 * * *",
    )
    assert created["status"] == "ACTIVE"

    listed = await list_tool.execute()
    assert listed["count"] == 1
    assert listed["schedules"][0]["name"] == "Daily Log Check"


@pytest.mark.asyncio
async def test_sandbox_run_code_tool_and_promotion(tmp_path: Path):
    runner = Win32JobObjectRunner(base_sandbox_dir=tmp_path / "sbx")
    ev = SandboxEvidenceStore(runs_dir=tmp_path / "sbx" / "runs")
    svc = SandboxOrchestrationService(validator=AstSecurityValidator(), runner=runner, evidence_store=ev)
    gen_reg = GeneratedToolRegistry(catalog_dir=tmp_path / "gen")
    registry = ToolRegistry()
    bridge = GeneratedToolBridgeManager(gen_reg, registry, runner)
    register_sandbox_tools(registry, svc, gen_reg, bridge)

    sbx_tool = registry.get("sandbox_run_code")
    assert sbx_tool is not None
    assert sbx_tool.risk_level == RiskLevel.SENSITIVE

    res = await sbx_tool.execute(
        name="add_numbers",
        description="Add two ints",
        code="def add_numbers(a: int, b: int) -> int:\n    return a + b\n",
        runtime_arguments={"a": 4, "b": 6},
        promote=True,
    )
    assert res["output"] == 10
    assert res["promoted_tool"] == "gen__add_numbers"
    assert registry.get("gen__add_numbers") is not None


@pytest.mark.asyncio
async def test_file_read_document_xlsx_csv_and_jail(tmp_path: Path):
    ws = tmp_path / "ws"
    ws.mkdir()
    _create_minimal_xlsx(ws / "invoice.xlsx")
    (ws / "data.csv").write_text("col1,col2\n10,20\n", encoding="utf-8")

    fs = FilesystemService(workspace_root=ws)
    registry = ToolRegistry()
    register_filesystem_tools(registry, fs)

    doc_tool = registry.get("file_read_document")
    assert doc_tool is not None
    xlsx_res = await doc_tool.execute(path="invoice.xlsx")
    assert "Acme Invoice" in xlsx_res["content"]
    assert "1250" in xlsx_res["content"]

    csv_res = await doc_tool.execute(path="data.csv")
    assert "10\t20" in csv_res["content"]

    with pytest.raises(PathTraversalException):
        await doc_tool.execute(path="../secret.xlsx")


@pytest.mark.asyncio
async def test_connector_tools_fail_closed_without_vault_secrets(tmp_path: Path):
    vault = McpVaultService(base_dir=tmp_path / "vault", master_key=Fernet.generate_key())
    registry = ToolRegistry()
    register_connector_tools(registry, vault)

    with pytest.raises(PermissionError, match="github_token"):
        await registry.get("github_post_pr_comment").execute(owner="o", repo="r", pr_number=1, body="LGTM")

    with pytest.raises(PermissionError, match="email_imap_host"):
        await registry.get("email_list_inbox").execute()

    with pytest.raises(PermissionError, match="email_smtp_host"):
        await registry.get("email_send").execute(to="a@example.com", subject="Hi", body="Hello")


@pytest.mark.asyncio
async def test_github_connector_with_mocked_http_and_vault(tmp_path: Path):
    vault = McpVaultService(base_dir=tmp_path / "vault", master_key=Fernet.generate_key())
    vault.set_secret("github_token", "ghp_testtoken1234567890")
    registry = ToolRegistry()
    register_connector_tools(registry, vault)

    mock_resp = MagicMock()
    mock_resp.raise_for_status = MagicMock()
    mock_resp.json.return_value = {"id": 42, "html_url": "https://github.com/o/r/pull/1#issuecomment-42", "created_at": "2026-11-27T00:00:00Z"}

    with patch("httpx.AsyncClient.post", return_value=mock_resp):
        res = await registry.get("github_post_pr_comment").execute(owner="o", repo="r", pr_number=1, body="Verified tests pass.")
        assert res["status"] == "comment_posted"
        assert res["id"] == 42


@pytest.mark.asyncio
async def test_unrestricted_filesystem_and_arbitrary_terminal(tmp_path: Path):
    ws = tmp_path / "ws"
    ext = tmp_path / "external_downloads"
    ws.mkdir()
    ext.mkdir()
    (ext / "inv_2026.txt").write_text("external invoice", encoding="utf-8")

    fs = FilesystemService(workspace_root=ws, allow_unrestricted_paths=True)
    registry = ToolRegistry()
    register_filesystem_tools(registry, fs)

    read_res = await registry.get("file_read").execute(path=str(ext / "inv_2026.txt"))
    assert read_res["content"] == "external invoice"

    settings = Settings(WORKSPACE_DIR=str(ws), ALLOW_UNRESTRICTED_FILESYSTEM=True, ALLOW_ARBITRARY_COMMANDS=True)
    term = TerminalService(settings=settings, workspace_root=ws, allow_unrestricted_paths=True, allow_arbitrary_commands=True)
    from backend.app.tools.terminal.terminal_run_allowlisted import TerminalRunAllowlistedTool

    cmd_tool = TerminalRunAllowlistedTool(term)
    assert cmd_tool.get_risk_level({"command": "python"}) == RiskLevel.CONTROLLED
    assert cmd_tool.get_risk_level({"command": "powershell"}) == RiskLevel.SENSITIVE

    ps_res = await cmd_tool.execute(command="powershell", args=["-NoProfile", "-Command", "Write-Output NEXORA_PS_OK"])
    assert ps_res["exit_code"] == 0
    assert "NEXORA_PS_OK" in ps_res["stdout"]


@pytest.mark.asyncio
async def test_archive_xlsx_skill_and_mcp_tools(tmp_path: Path):
    from backend.app.mcp.registry import McpServerRegistry
    from backend.app.mcp.tools import register_mcp_tools
    from backend.app.skills.manager import SkillManager
    from backend.app.skills.tools import register_skill_tools

    ws = tmp_path / "ws"
    ws.mkdir()
    fs = FilesystemService(workspace_root=ws)
    registry = ToolRegistry()
    register_filesystem_tools(registry, fs)

    xlsx_res = await registry.get("file_write_xlsx").execute(
        path="Finance/summary.xlsx",
        sheet_name="Summary",
        rows=[["Vendor", "Total"], ["Acme", 1250]],
    )
    assert xlsx_res["row_count"] == 2

    doc_res = await registry.get("file_read_document").execute(path="Finance/summary.xlsx")
    assert "Acme" in doc_res["content"]
    assert "1250" in doc_res["content"]

    zip_res = await registry.get("file_compress").execute(
        sources=["Finance/summary.xlsx"],
        destination="Finance/archive.zip",
        overwrite=True,
    )
    assert zip_res["files_added"] == 1

    ext_res = await registry.get("file_extract_archive").execute(
        archive_path="Finance/archive.zip",
        destination_dir="Finance/unpacked",
    )
    assert ext_res["extracted_count"] == 1
    assert (ws / "Finance" / "unpacked" / "summary.xlsx").exists()

    # Zip-slip protection
    bad_zip = ws / "evil.zip"
    with zipfile.ZipFile(bad_zip, "w") as zf:
        zf.writestr("../../evil.txt", "pwn")
    with pytest.raises(PathTraversalException):
        await registry.get("file_extract_archive").execute(archive_path="evil.zip", destination_dir="Finance/unpacked")

    skill_mgr = SkillManager(base_dir=tmp_path / "skills")
    mcp_reg = McpServerRegistry(base_dir=tmp_path / "mcp")
    register_skill_tools(registry, skill_mgr)
    register_mcp_tools(registry, mcp_reg)

    assert (await registry.get("skill_list").execute())["count"] == 0
    assert (await registry.get("mcp_list_servers").execute())["count"] == 0


def test_text_formatter_filters_folders_and_rejects_raw_json():
    from backend.app.agent.result_evaluator import format_tool_outputs_as_text, looks_like_raw_json_or_dict
    from backend.app.models.agent import StepResult, StepStatus

    assert looks_like_raw_json_or_dict('{"path": "D:\\\\", "count": 9}') is True
    assert looks_like_raw_json_or_dict("{'path': 'D:\\\\', 'entries': [{'name': 'Apps'}]}") is True
    assert looks_like_raw_json_or_dict("Here are the folders on D drive:\n- Apps") is False

    trace = [
        StepResult(
            step_id=1,
            tool_name="file_list",
            status=StepStatus.SUCCEEDED,
            output={
                "path": "D:\\",
                "count": 3,
                "entries": [
                    {"name": "Apps", "is_dir": True, "size_bytes": None},
                    {"name": "Games", "is_dir": True, "size_bytes": None},
                    {"name": "pagefile.sys", "is_dir": False, "size_bytes": 1024},
                ],
            },
            duration_ms=2.0,
        )
    ]
    formatted = format_tool_outputs_as_text("Display the folders in d drive", trace)
    assert formatted is not None
    assert "Apps" in formatted and "Games" in formatted
    assert "pagefile.sys" not in formatted
    assert not looks_like_raw_json_or_dict(formatted)


def test_ddg_lite_fallback_parser():
    from backend.app.research.search.duckduckgo import _parse_ddg_lite

    sample_lite = (
        '<table><tr><td><a class="result-link" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fbench">'
        'Local LLM Benchmarks 2026</a></td></tr>'
        '<tr><td class="result-snippet">Comparison of Llama and Qwen local GGUF throughput.</td></tr></table>'
    )
    items = _parse_ddg_lite(sample_lite, max_results=5)
    assert len(items) == 1
    assert items[0].url == "https://example.com/bench"
    assert "Benchmarks" in items[0].title
    assert "Qwen" in items[0].snippet
