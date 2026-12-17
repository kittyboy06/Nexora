"""Tests for Capability RAG across Tools Collection, MCP Servers, and Skills."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel, Field
import pytest

from backend.app.agent.plan_validator import PlanValidator
from backend.app.agent.planner import Planner
from backend.app.cache.store import CacheService
from backend.app.conversation.intent_classifier import IntentClassifier
from backend.app.core.config import Settings
from backend.app.core.guard import InferenceGuard
from backend.app.mcp.models import McpServerConfig, McpServerStatus, McpToolDefinition
from backend.app.mcp.registry import McpServerRegistry
from backend.app.models.agent import RiskLevel
from backend.app.models.chat import ChatMessage, ChatRequest, ChatResponse
from backend.app.models.conversation import ChatMode
from backend.app.rag.database import RagDatabase
from backend.app.rag.router import router as rag_router
from backend.app.rag.service import RagService
from backend.app.services.conversation_service import ConversationService
from backend.app.skills.composer import SkillPromptComposer
from backend.app.skills.manager import SkillManager
from backend.app.skills.models import SkillManifest, SkillProvenance
from backend.app.tools.base import BaseTool
from backend.app.tools.registry import ToolRegistry
from backend.tests.conftest import FakeLocalModelService


class _WeatherArgs(BaseModel):
    city: str = Field(..., description="Target city name for live meteorological forecast")
    units: str = Field(default="metric", description="Temperature units: metric or imperial")


class _WeatherTool(BaseTool):
    name = "mcp__weather__get_forecast"
    description = "[MCP Server: weather] Fetch multi-day meteorological precipitation and temperature forecast."
    risk_level = RiskLevel.SAFE
    args_schema = _WeatherArgs

    async def execute(self, city: str, units: str = "metric", **kwargs):
        return {"city": city, "units": units}


class _SqlArgs(BaseModel):
    db_path: str = Field(..., description="SQLite database file path")
    sql: str = Field(..., description="Read-only SELECT query to inspect tables")


class _SqlTool(BaseTool):
    name = "db_sqlite_query"
    description = "Execute a read-only SQLite query against a local database file."
    risk_level = RiskLevel.SAFE
    args_schema = _SqlArgs

    async def execute(self, db_path: str, sql: str, **kwargs):
        return {"rows": []}


def _make_rag(tmp_path: Path) -> RagService:
    cache = CacheService(db_path=tmp_path / "cache" / "cache.db")
    db = RagDatabase(db_path=tmp_path / "rag" / "rag.db")
    return RagService(database=db, cache_service=cache, workspace_root=tmp_path)


def test_tool_registry_live_rag_sync_and_recommendation(tmp_path: Path):
    rag = _make_rag(tmp_path)
    reg = ToolRegistry(overrides_file=tmp_path / "overrides.json")
    reg.attach_rag_service(rag)

    reg.register(_WeatherTool())
    reg.register(_SqlTool())

    hits = rag.recommend_tools("Check rain forecast and temperature in Tokyo", top_k=2)
    assert hits
    assert hits[0].source_id == "mcp__weather__get_forecast"

    # Disabling a tool removes it from RAG automatically
    assert reg.set_enabled("mcp__weather__get_forecast", False) is True
    after_disable = rag.recommend_tools("Check rain forecast and temperature in Tokyo", top_k=5)
    assert all(h.source_id != "mcp__weather__get_forecast" for h in after_disable)

    # Re-enabling restores it
    assert reg.set_enabled("mcp__weather__get_forecast", True) is True
    after_enable = rag.recommend_tools("Check rain forecast and temperature in Tokyo", top_k=5)
    assert any(h.source_id == "mcp__weather__get_forecast" for h in after_enable)

    # Unregistering removes it
    assert reg.unregister("mcp__weather__get_forecast") is True
    after_unreg = rag.recommend_tools("Check rain forecast and temperature in Tokyo", top_k=5)
    assert all(h.source_id != "mcp__weather__get_forecast" for h in after_unreg)


def test_mcp_and_skills_rag_sync_and_planner_pickup(tmp_path: Path):
    rag = _make_rag(tmp_path)
    reg = ToolRegistry()
    reg.attach_rag_service(rag)
    reg.register(_SqlTool())
    reg.register(_WeatherTool())

    # Register dummy filler tools to verify RAG ordering puts matched tools first
    for i in range(15):
        class _Filler(BaseTool):
            name = f"filler_tool_{i}"
            description = f"Unrelated utility number {i}."
            risk_level = RiskLevel.SAFE
            args_schema = _WeatherArgs
            async def execute(self, **kwargs):
                return {}
        reg.register(_Filler())

    # MCP server sync
    mcp_reg = McpServerRegistry(base_dir=tmp_path / "mcp")
    cfg = McpServerConfig(
        id="stitch",
        name="Stitch UI Generator",
        description="Remote MCP server for generating UI screens and design systems",
        transport="http",
        url="https://stitch.example.com/mcp",
        is_approved=True,
    )
    mcp_reg.register_server(cfg)
    mcp_reg.update_runtime_state(
        "stitch",
        status=McpServerStatus.CONNECTED,
        advertised_tools=[
            McpToolDefinition(name="generate_screen_from_text", description="Generate a mobile or web UI screen"),
        ],
    )
    mcp_sync = rag.sync_mcp_servers(mcp_reg)
    assert mcp_sync["indexed"] == 1
    mcp_hits = rag.query("generate mobile web UI screen Stitch", source_types=["mcp"])
    assert mcp_hits.count >= 1
    assert mcp_hits.hits[0].source_id == "stitch"

    # Skill sync + semantic pickup WITHOUT exact tag match in prompt
    skill_mgr = SkillManager(base_dir=tmp_path / "skills", extra_dirs=[])
    skill_mgr.install_bundle(
        manifest=SkillManifest(
            id="sqlite-diagnostics",
            name="SQLite Diagnostics",
            version="1.0.0",
            description="Analyze relational schemas, indexes, and slow SQLite queries.",
            tags=["database", "wal"],
            required_tools=["db_sqlite_query"],
        ),
        instructions="Always inspect table schemas before running aggregate SQLite queries.",
        provenance=SkillProvenance(source_url="local", skill_sha256=""),
        set_active=True,
    )
    skill_mgr.patch_skill("sqlite-diagnostics", patch=type("P", (), {"is_enabled": True, "active_version": None})())
    skill_sync = rag.sync_skills(skill_mgr)
    assert skill_sync["indexed"] == 1

    settings = Settings(ACTIVE_MODEL="mock-model.gguf")
    guard = InferenceGuard(limit=1)
    fake_model = FakeLocalModelService(settings=settings, installed=["mock-model.gguf"])
    planner = Planner(
        model_service=fake_model,
        validator=PlanValidator(reg, settings),
        registry=reg,
        settings=settings,
        guard=guard,
        skill_manager=skill_mgr,
        skill_composer=SkillPromptComposer(skill_mgr),
        rag_service=rag,
    )

    # Prompt intentionally avoids tags ("database", "wal") -> RAG semantic match picks up sqlite-diagnostics!
    picked_skills = planner._select_skill_ids("Inspect relational schema and slow query indexes")
    assert "sqlite-diagnostics" in picked_skills

    # Planner orders RAG-matched tool first & injects full capability guidance
    ordered_specs = planner._scoped_specs_for(None, "Check rain forecast in Tokyo")
    assert ordered_specs[0]["name"] == "mcp__weather__get_forecast"

    sys_prompt = planner._build_system_prompt(prompt="Check rain forecast and Stitch UI screen")
    assert "[RAG-MATCHED TOOLS & MCP CAPABILITIES]" in sys_prompt
    assert "mcp__weather__get_forecast" in sys_prompt
    assert "Target city name for live meteorological forecast" in sys_prompt
    assert "sqlite-diagnostics" in planner._build_system_prompt(prompt="Inspect relational schema and slow query indexes")


@pytest.mark.asyncio
async def test_chat_capability_rag_and_reindex_endpoint(tmp_path: Path):
    rag = _make_rag(tmp_path)
    reg = ToolRegistry()
    reg.attach_rag_service(rag)
    reg.register(_WeatherTool())

    mcp_reg = McpServerRegistry(base_dir=tmp_path / "mcp")
    skill_mgr = SkillManager(base_dir=tmp_path / "skills", extra_dirs=[])

    # Chat mode receives RAG-matched tool capability hints
    settings = Settings(CONVERSATION_DATA_DIR=str(tmp_path / "convs"), ACTIVE_MODEL="mock-model.gguf")
    guard = InferenceGuard(limit=1)
    seen_msgs: list[list[ChatMessage]] = []

    def handler(req: ChatRequest) -> ChatResponse:
        seen_msgs.append(req.messages)
        return ChatResponse(message=ChatMessage(role="assistant", content="You can use the weather tool."), model="mock-model.gguf", done=True)

    fake_model = FakeLocalModelService(settings=settings, installed=["mock-model.gguf"], chat_handler=handler)
    conv_svc = ConversationService(
        settings=settings,
        model_service=fake_model,
        guard=guard,
        intent_classifier=IntentClassifier(fake_model, guard),
        rag_service=rag,
    )
    conv = await conv_svc.create_conversation("Tools check")
    await conv_svc.process_user_turn(
        conv.conversation_id,
        "Which tool or MCP capability can check the rain forecast?",
        mode=ChatMode.ANSWER_ONLY,
    )
    joined_prompt = "\n".join(m.content for m in seen_msgs[-1])
    assert "mcp__weather__get_forecast" in joined_prompt

    # /api/rag/reindex/capabilities endpoint
    app = FastAPI()
    app.include_router(rag_router)
    app.state.rag_service = rag
    app.state.tool_registry = reg
    app.state.mcp_registry = mcp_reg
    app.state.skill_manager = skill_mgr
    client = TestClient(app)

    resp = client.post("/api/rag/reindex/capabilities")
    assert resp.status_code == 200
    body = resp.json()
    assert "tools" in body and "mcp_servers" in body and "skills" in body
