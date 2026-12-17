"""Tests for the NEXORA AI Agent Tool Ecosystem (Registry, Ledger, API, Planner, Executor, Wave 1 Tools)."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
from unittest.mock import AsyncMock, MagicMock

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel
import pytest

from backend.app.agent.executor import Executor
from backend.app.agent.planner import compact_tool_specs
from backend.app.core.config import Settings
from backend.app.models.agent import AgentTask, PlanStep, RiskLevel, StepStatus, TaskStatus, ToolCall
from backend.app.permissions.manager import PermissionManager
from backend.app.sandbox.models import SandboxRunResult, SandboxRunStatus
from backend.app.sandbox.tools import SandboxProposeTool
from backend.app.tools.base import BaseTool
from backend.app.tools.code import CodePatchDiffTool, CodeSearchTool
from backend.app.tools.git import GitDiffTool, GitLogTool, GitStatusTool
from backend.app.tools.http_api import HttpRequestTool
from backend.app.tools.ledger import ToolExecutionLedger
from backend.app.tools.registry import ToolRegistry
from backend.app.tools.router import router as tools_router
from backend.app.tools.system import SystemGpuVramTool, SystemNetworkStatusTool, SystemProcessesTool


class _DummyArgs(BaseModel):
    x: str = "ok"


class _DummyTool(BaseTool):
    def __init__(self, name: str = "dummy_echo", risk: RiskLevel = RiskLevel.SAFE, source: str = "", category: str = ""):
        self.name = name
        self.description = "A dummy test tool for registry and executor verification."
        self.risk_level = risk
        if source:
            self.source = source
        if category:
            self.category = category
        self.args_schema = _DummyArgs

    async def execute(self, x: str = "ok", **kwargs):
        return {"echo": x}


def test_registry_metadata_and_persisted_overrides(tmp_path: Path):
    overrides_path = tmp_path / "tool_overrides.json"
    reg = ToolRegistry(overrides_file=overrides_path)
    native = _DummyTool("code_search", RiskLevel.SAFE)
    mcp = _DummyTool("mcp__github__list_issues", RiskLevel.CONTROLLED)
    gen = _DummyTool("gen__csv_clean", RiskLevel.SENSITIVE)

    reg.register(native)
    reg.register(mcp)
    reg.register(gen)

    meta = {m["name"]: m for m in reg.list_metadata()}
    assert meta["code_search"]["source"] == "native"
    assert meta["code_search"]["category"] == "05 Software Engineering"
    assert meta["mcp__github__list_issues"]["source"] == "mcp"
    assert meta["mcp__github__list_issues"]["source_id"] == "github"
    assert meta["gen__csv_clean"]["source"] == "generated"

    assert reg.set_enabled("code_search", False) is True
    assert reg.set_risk_override("code_search", RiskLevel.SENSITIVE) is True
    assert [s["name"] for s in reg.get_specs(enabled_only=True)] == ["mcp__github__list_issues", "gen__csv_clean"]
    assert reg.get_effective_risk(native) == RiskLevel.SENSITIVE

    # Reload from persisted overrides file
    reg2 = ToolRegistry(overrides_file=overrides_path)
    reg2.register(native)
    assert reg2.is_enabled("code_search") is False
    assert reg2.get_effective_risk(native) == RiskLevel.SENSITIVE


def test_ledger_records_and_scrubs_secrets(tmp_path: Path):
    ledger = ToolExecutionLedger(tmp_path / "ledger.db")
    ledger.record(
        task_id="task_1",
        tool_name="http_request",
        source="native",
        status="SUCCEEDED",
        risk_level="CONTROLLED",
        duration_ms=42.5,
        summary="Authorization: Bearer sk-1234567890abcdefghijklmnop",
    )
    rows = ledger.query(tool_name="http_request", limit=10)
    assert len(rows) == 1
    assert "sk-1234567890" not in rows[0]["summary"]
    assert rows[0]["duration_ms"] == 42.5


def test_tools_api_router_endpoints(tmp_path: Path):
    reg = ToolRegistry(overrides_file=tmp_path / "overrides.json")
    reg.register(_DummyTool("alpha_tool", RiskLevel.SAFE, category="05 Software Engineering"))
    reg.register(_DummyTool("mcp__slack__post", RiskLevel.SENSITIVE))
    ledger = ToolExecutionLedger(tmp_path / "ledger.db")
    ledger.record("t1", "alpha_tool", "native", "SUCCEEDED", "SAFE", 10.0, summary="done")

    app = FastAPI()
    app.include_router(tools_router)
    app.state.tool_registry = reg
    app.state.tool_ledger = ledger

    client = TestClient(app)
    resp = client.get("/api/tools?source=mcp")
    assert resp.status_code == 200
    assert resp.json()["count"] == 1
    assert resp.json()["tools"][0]["name"] == "mcp__slack__post"

    patch = client.patch("/api/tools/alpha_tool", json={"enabled": False, "risk_level": "SENSITIVE"})
    assert patch.status_code == 200
    patched = patch.json()["tool"]
    assert patched["enabled"] is False
    assert patched["risk_level"] == "SENSITIVE"

    hist = client.get("/api/tools/history")
    assert hist.status_code == 200
    assert hist.json()["count"] == 1
    assert hist.json()["entries"][0]["tool_name"] == "alpha_tool"


def test_compact_tool_specs_truncates_and_respects_budget():
    specs = [
        {
            "name": f"tool_{i}",
            "risk_level": "SAFE",
            "description": "X" * 160,
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        }
        for i in range(25)
    ]
    compact = compact_tool_specs(specs, max_chars=2500)
    parsed = json.loads(compact)
    assert len(parsed) == 25
    assert all(len(entry["desc"]) <= 36 for entry in parsed)


@pytest.mark.asyncio
async def test_executor_enforces_disabled_policy_and_risk_override(tmp_path: Path):
    settings = Settings()
    reg = ToolRegistry(overrides_file=tmp_path / "overrides.json")
    tool = _DummyTool("echo_tool", RiskLevel.SAFE)
    reg.register(tool)
    ledger = ToolExecutionLedger(tmp_path / "ledger.db")

    state_manager = MagicMock()
    state_manager.append_step_result = AsyncMock()
    state_manager.set_pending_approval = AsyncMock()
    state_manager.transition_state = AsyncMock()
    state_manager.increment_iterations = AsyncMock()

    executor = Executor(reg, PermissionManager(settings), state_manager, settings, ledger=ledger)
    task = AgentTask(task_id="task_gov", prompt="test")
    step = PlanStep(
        step_id=1,
        description="run echo",
        tool_call=ToolCall(tool_name="echo_tool", arguments={"x": "hello"}),
    )

    # 1. Risk override SAFE -> SENSITIVE forces approval pause
    reg.set_risk_override("echo_tool", RiskLevel.SENSITIVE)
    res, paused = await executor.execute_step(task, step)
    assert paused is True
    assert res is None
    state_manager.set_pending_approval.assert_awaited_once()

    # 2. Pre-authorized run records ledger entry
    res, paused = await executor.execute_step(task, step, pre_authorized=True)
    assert paused is False
    assert res is not None and res.status == StepStatus.SUCCEEDED
    entries = ledger.query(tool_name="echo_tool")
    assert len(entries) == 1
    assert entries[0]["status"] == "SUCCEEDED"

    # 3. Disabled tool fails cleanly and records FAILED entry
    reg.set_enabled("echo_tool", False)
    res2, paused2 = await executor.execute_step(task, step, pre_authorized=True)
    assert paused2 is False
    assert res2 is not None and res2.status == StepStatus.FAILED
    assert "disabled" in (res2.error or "").lower()


@pytest.mark.asyncio
async def test_sandbox_propose_tool_promotes_and_registers():
    sandbox_service = MagicMock()
    sandbox_service.run_trial = AsyncMock(
        return_value=SandboxRunResult(
            run_id="run_123",
            tool_name="slugify_text",
            mode="run",
            status=SandboxRunStatus.EXECUTION_SUCCESS,
            output="hello-world",
            execution_time_ms=8.2,
            source_sha256="sha256_test_slugify",
            timestamp=datetime.now(timezone.utc).isoformat(),
        )
    )
    gen_registry = MagicMock()
    gen_registry.promote = MagicMock(return_value={"name": "slugify_text"})
    bridge = MagicMock()
    bridge.tool_registry = ToolRegistry()
    bridge.register_tool = MagicMock()

    propose = SandboxProposeTool(sandbox_service, gen_registry, bridge)
    assert propose.risk_level == RiskLevel.SENSITIVE

    with pytest.raises(ValueError, match="Invalid Python syntax"):
        await propose.execute(
            name="bad_tool",
            description="broken",
            code="def bad_tool(:",
        )

    out = await propose.execute(
        name="slugify_text",
        description="Convert text to URL slug",
        code="def slugify_text(text: str) -> str:\n    return text.lower().replace(' ', '-')\n",
        test_inputs={"text": "Hello World"},
    )
    assert out["registered_tool"] == "gen__slugify_text"
    gen_registry.promote.assert_called_once()
    bridge.register_tool.assert_called_once()


@pytest.mark.asyncio
async def test_wave1_code_git_http_system_tools(tmp_path: Path):
    sample = tmp_path / "sample.py"
    sample.write_text("def greet():\n    return 'hi'\n", encoding="utf-8")

    search = CodeSearchTool(tmp_path, allow_unrestricted=False)
    res = await search.execute(pattern="greet", path=".")
    assert res["count"] == 1

    patch = CodePatchDiffTool(tmp_path, allow_unrestricted=False)
    patched = await patch.execute(path="sample.py", old_text="return 'hi'", new_text="return 'hello'")
    assert patched["patched"] is True
    assert "hello" in sample.read_text(encoding="utf-8")

    # Initialize a throwaway git repo for git tools
    subprocess.run(["git", "init"], cwd=str(tmp_path), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(tmp_path), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=str(tmp_path), check=True, capture_output=True)
    subprocess.run(["git", "add", "sample.py"], cwd=str(tmp_path), check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=str(tmp_path), check=True, capture_output=True)

    gstatus = GitStatusTool(tmp_path, allow_unrestricted=False)
    st = await gstatus.execute(repo_dir=".")
    assert "repo_dir" in st

    glog = GitLogTool(tmp_path, allow_unrestricted=False)
    lg = await glog.execute(repo_dir=".", max_count=5)
    assert lg["count"] == 1
    assert "init" in lg["commits"][0]

    gdiff = GitDiffTool(tmp_path, allow_unrestricted=False)
    df = await gdiff.execute(repo_dir=".")
    assert "diff" in df

    # SSRF guard blocks loopback IP in HttpRequestTool
    http_tool = HttpRequestTool()
    assert http_tool.get_risk_level({"method": "GET"}) == RiskLevel.CONTROLLED
    assert http_tool.get_risk_level({"method": "POST"}) == RiskLevel.SENSITIVE
    with pytest.raises(Exception):
        await http_tool.execute(url="http://127.0.0.1:8000/secret", method="GET")

    # System tools return structured metrics cleanly
    gpu_res = await SystemGpuVramTool().execute()
    assert gpu_res["ram_total_gb"] > 0
    proc_res = await SystemProcessesTool().execute(limit=5)
    assert proc_res["count"] >= 1
    net_res = await SystemNetworkStatusTool().execute()
    assert "active_interfaces" in net_res
