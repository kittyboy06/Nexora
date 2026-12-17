"""Comprehensive unit & integration tests for Hybrid RAG and all NEXORA subsystem hooks."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pypdf import PdfWriter
import pytest

from backend.app.agent.executor import Executor
from backend.app.agent.orchestrator import AgentOrchestrator
from backend.app.agent.plan_validator import PlanValidator
from backend.app.agent.planner import Planner
from backend.app.agent.result_evaluator import ResultEvaluator
from backend.app.agent.state_manager import StateManager
from backend.app.cache.store import CacheService
from backend.app.cli.doctor import check_rag_and_cache_storage
from backend.app.conversation.intent_classifier import IntentClassifier
from backend.app.core.config import Settings
from backend.app.core.guard import InferenceGuard
from backend.app.memory.backup import MemoryBackupService
from backend.app.memory.database import MemoryDatabase
from backend.app.memory.models import MemoryCategory, MemoryProposal, SensitivityLevel
from backend.app.memory.retrieval import MemoryRetrievalEngine
from backend.app.memory.service import MemoryService
from backend.app.memory.store import DurableMemoryStore
from backend.app.models.agent import AgentTask, TaskStatus
from backend.app.models.chat import ChatMessage, ChatRequest, ChatResponse
from backend.app.models.conversation import ChatMode
from backend.app.permissions.manager import PermissionManager
from backend.app.rag.database import RagDatabase
from backend.app.rag.router import router as rag_router
from backend.app.rag.service import RagService
from backend.app.rag.tools import (
    RagIngestDirectoryTool,
    RagIngestFileTool,
    RagListDocumentsTool,
    RagQueryTool,
    RagRemoveDocumentTool,
)
from backend.app.research.models import FetchResult, SearchResult
from backend.app.research.service import BrowserResearchService
from backend.app.services.conversation_service import ConversationService
from backend.app.services.filesystem_service import FilesystemService
from backend.app.tools.filesystem.file_read_chunk import FileReadChunkTool
from backend.app.tools.filesystem.file_read_document import FileReadDocumentTool
from backend.app.tools.registry import ToolRegistry
from backend.tests.conftest import FakeLocalModelService


def _make_rag_and_cache(tmp_path: Path, threshold: int = 512) -> tuple[CacheService, RagService]:
    cache = CacheService(db_path=tmp_path / "cache" / "nexora_cache.db")
    rag_db = RagDatabase(db_path=tmp_path / "rag" / "nexora_rag.db")
    rag = RagService(
        database=rag_db,
        cache_service=cache,
        workspace_root=tmp_path / "workspace",
        allow_unrestricted_paths=True,
        chunk_size_chars=600,
        chunk_overlap_chars=90,
        auto_index_threshold_bytes=threshold,
    )
    (tmp_path / "workspace").mkdir(parents=True, exist_ok=True)
    return cache, rag


def test_rag_large_file_streaming_incremental_and_hybrid_search(tmp_path: Path):
    cache, rag = _make_rag_and_cache(tmp_path)
    big_log = tmp_path / "workspace" / "large_server.log"

    lines = [f"2026-12-05T10:00:{i % 60:02d}Z INFO worker={i % 4} heartbeat ok\n" for i in range(1800)]
    lines[910] = "2026-12-05T10:15:10Z ERROR payment_gateway_timeout order_id=ORD-99421 retry_exhausted\n"
    lines[1500] = "2026-12-05T10:25:00Z WARN cache_eviction namespace=embeddings freed_mb=42\n"
    big_log.write_text("".join(lines), encoding="utf-8")
    assert big_log.stat().st_size > 80_000

    res1 = rag.ingest_file(big_log)
    assert res1.skipped_unchanged is False
    assert res1.chunk_count > 10

    # Second ingest without changes skips immediately
    res2 = rag.ingest_file(big_log)
    assert res2.skipped_unchanged is True
    assert res2.doc_id == res1.doc_id

    # Query finds the exact buried error line & caches retrieval
    q1 = rag.query("payment_gateway_timeout ORD-99421", top_k=3)
    assert q1.count >= 1
    assert q1.cache_hit is False
    assert any("ORD-99421" in h.text for h in q1.hits)

    q2 = rag.query("payment_gateway_timeout ORD-99421", top_k=3)
    assert q2.cache_hit is True
    assert q2.hits[0].chunk_id == q1.hits[0].chunk_id


def test_rag_code_csv_directory_and_secret_scrubbing(tmp_path: Path):
    _, rag = _make_rag_and_cache(tmp_path)
    proj = tmp_path / "workspace" / "proj"
    proj.mkdir(parents=True)

    (proj / "auth_service.py").write_text(
        "class TokenValidator:\n"
        "    def verify_jwt_signature(self, token: str) -> bool:\n"
        "        # API key sk-supersecretvalue1234567890abcdef must be scrubbed\n"
        "        return bool(token)\n\n"
        "def refresh_oauth_session():\n"
        "    return 'refreshed'\n",
        encoding="utf-8",
    )
    (proj / "metrics.csv").write_text(
        "service,latency_ms,region\n"
        "rag_engine,14,us-east\n"
        "cache_l1,1,local\n",
        encoding="utf-8",
    )
    pdf_path = proj / "blank.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    with open(pdf_path, "wb") as fh:
        writer.write(fh)

    dir_res = rag.ingest_directory(str(proj), force=False)
    assert dir_res.files_indexed >= 2

    hits = rag.query("verify_jwt_signature", source_types=["file"])
    assert hits.count >= 1
    assert "sk-supersecretvalue" not in hits.hits[0].text
    assert "[REDACTED_SECRET]" in hits.hits[0].text

    csv_hits = rag.query("rag_engine latency_ms", source_types=["file"])
    assert any("rag_engine" in h.text for h in csv_hits.hits)


@pytest.mark.asyncio
async def test_file_read_chunk_and_document_auto_rag_and_cache(tmp_path: Path):
    cache, rag = _make_rag_and_cache(tmp_path, threshold=400)
    fs = FilesystemService(
        workspace_root=tmp_path / "workspace",
        max_file_size_bytes=2000,  # deliberately small to prove large-file chunk/doc handling works!
        allow_unrestricted_paths=False,
        cache_service=cache,
        rag_service=rag,
    )
    big_doc = tmp_path / "workspace" / "manual.md"
    content = "\n".join(
        [f"## Section {i}\nDetailed architecture notes for subsystem alpha_{i} and recovery protocol." for i in range(80)]
    )
    big_doc.write_text(content, encoding="utf-8")
    assert big_doc.stat().st_size > 2000

    chunk_tool = FileReadChunkTool(fs)
    c_res = await chunk_tool.execute(path="manual.md", start_line=15, num_lines=10, index_in_rag=True)
    assert c_res["start_line"] == 15
    assert c_res["line_count"] == 10
    assert c_res["has_more"] is True
    assert c_res["rag_indexed"] is True

    doc_tool = FileReadDocumentTool(fs)
    d_res = await doc_tool.execute(path="manual.md", max_chars=500, start_char=0)
    assert d_res["truncated"] is True
    assert d_res["next_start_char"] == 500
    assert d_res["rag_indexed"] is True

    # Cached read when within size limit
    small = tmp_path / "workspace" / "small.txt"
    small.write_text("alpha beta gamma", encoding="utf-8")
    r1 = await doc_tool.execute(path="small.txt")
    r2 = await doc_tool.execute(path="small.txt")
    assert r1["content"] == "alpha beta gamma"
    assert r2.get("from_cache") is True


@pytest.mark.asyncio
async def test_conversation_long_context_cross_chat_recall_and_cached_classifier(tmp_path: Path):
    cache, rag = _make_rag_and_cache(tmp_path)
    settings = Settings(
        CONVERSATION_DATA_DIR=str(tmp_path / "conversations"),
        ACTIVE_MODEL="mock-model.gguf",
    )
    guard = InferenceGuard(limit=1)

    captured_prompts: list[list[ChatMessage]] = []
    classifier_calls = {"count": 0}

    def chat_handler(req: ChatRequest) -> ChatResponse:
        joined = " ".join(m.content for m in req.messages)
        if "intent classifier" in joined.lower():
            classifier_calls["count"] += 1
            return ChatResponse(
                message=ChatMessage(
                    role="assistant",
                    content=json.dumps({"intent": "answer", "summary": "Chat recall", "confidence": 0.95}),
                ),
                model="mock-model.gguf",
                done=True,
            )
        captured_prompts.append(req.messages)
        return ChatResponse(
            message=ChatMessage(role="assistant", content="Acknowledged with context."),
            model="mock-model.gguf",
            done=True,
        )

    fake_model = FakeLocalModelService(settings=settings, installed=["mock-model.gguf"], chat_handler=chat_handler)
    classifier = IntentClassifier(model_service=fake_model, guard=guard, cache_service=cache)
    conv_svc = ConversationService(
        settings=settings,
        model_service=fake_model,
        guard=guard,
        intent_classifier=classifier,
        rag_service=rag,
        cache_service=cache,
    )

    # Conversation 1: establish an early fact (>6 turns ago)
    c1 = await conv_svc.create_conversation("Architecture Alpha")
    await conv_svc.process_user_turn(
        c1.conversation_id,
        "Remember our secret codename for the telemetry pipeline is ORION-DELTA-77.",
        mode=ChatMode.ANSWER_ONLY,
    )
    for i in range(6):
        await conv_svc.process_user_turn(c1.conversation_id, f"Filler turn {i} discussing UI spacing.", mode=ChatMode.ANSWER_ONLY)

    # Ask about the early turn from turn 1 (which is outside conv.messages[-6:]!)
    await conv_svc.process_user_turn(
        c1.conversation_id,
        "What was the codename for the telemetry pipeline we discussed earlier?",
        mode=ChatMode.ANSWER_ONLY,
    )
    last_payload = "\n".join(m.content for m in captured_prompts[-1])
    assert "ORION-DELTA-77" in last_payload
    assert "<recalled_chat_and_knowledge_context>" in last_payload

    # Conversation 2: cross-conversation recall!
    c2 = await conv_svc.create_conversation("Follow-up Session")
    await conv_svc.process_user_turn(
        c2.conversation_id,
        "In our previous chat what telemetry pipeline codename did we pick?",
        mode=ChatMode.ANSWER_ONLY,
    )
    cross_payload = "\n".join(m.content for m in captured_prompts[-1])
    assert "ORION-DELTA-77" in cross_payload

    # Deleting conversation 1 removes it from RAG
    assert await conv_svc.delete_conversation(c1.conversation_id) is True
    after_del = rag.query("ORION-DELTA-77", source_types=["conversation"])
    assert not any(h.source_id == c1.conversation_id for h in after_del.hits)

    # IntentClassifier cache verification
    before = classifier_calls["count"]
    await classifier.classify("Explain WAL mode", mode=ChatMode.AUTO, recent_context="")
    await classifier.classify("Explain WAL mode", mode=ChatMode.AUTO, recent_context="")
    assert classifier_calls["count"] == before + 1


@pytest.mark.asyncio
async def test_memory_planner_orchestrator_and_research_integrations(tmp_path: Path):
    cache, rag = _make_rag_and_cache(tmp_path)

    # 1. MemoryService <-> RagService sync
    mem_db = MemoryDatabase(db_path=tmp_path / "mem" / "mem.db")
    mem_store = DurableMemoryStore(mem_db)
    mem_retrieval = MemoryRetrievalEngine(mem_store, mem_db, rag_service=rag)
    mem_backup = MemoryBackupService(mem_db, tmp_path / "mem" / "backups")
    mem_svc = MemoryService(mem_store, mem_retrieval, mem_backup, mem_db, rag_service=rag)

    rec = mem_svc.propose_memory(
        MemoryProposal(
            key="pref:package_manager",
            category=MemoryCategory.USER_PREFERENCE,
            value="Always use uv for Python packaging",
            sensitivity=SensitivityLevel.LOW,
            provenance_reason="User stated preference",
        ),
        auto_approve=True,
    )
    assert rag.query("uv Python packaging", source_types=["memory"]).count >= 1
    assert mem_svc.revoke_memory(rec.id) is True
    assert rag.query("uv Python packaging", source_types=["memory"]).count == 0

    # 2. Research service caching + RAG indexing
    search_calls = {"n": 0}
    fetch_calls = {"n": 0}

    class _FakeSearch:
        async def search(self, query: str, max_results: int = 5):
            search_calls["n"] += 1
            return [SearchResult(title="SQLite FTS5", url="https://sqlite.org/fts5.html", snippet="BM25 ranking")]

    class _FakeHttp:
        async def fetch(self, url: str, policy=None, take_screenshot: bool = False):
            fetch_calls["n"] += 1
            return FetchResult(
                url=url,
                title="FTS5 Documentation",
                content="SQLite FTS5 supports virtual full-text search tables with BM25 ranking.",
                content_hash="abc123",
            )

    research = BrowserResearchService(
        search_provider=_FakeSearch(),
        http_engine=_FakeHttp(),
        cache_service=cache,
        rag_service=rag,
    )
    await research.search("sqlite fts5", max_results=3)
    await research.search("sqlite fts5", max_results=3)
    assert search_calls["n"] == 1

    await research.fetch_page("https://sqlite.org/fts5.html")
    await research.fetch_page("https://sqlite.org/fts5.html")
    assert fetch_calls["n"] == 1
    assert rag.query("virtual full-text search tables", source_types=["research"]).count >= 1

    # 3. Planner RAG injection & Orchestrator task indexing
    settings = Settings(TASK_DATA_DIR=str(tmp_path / "tasks"), ACTIVE_MODEL="mock-model.gguf")
    guard = InferenceGuard(limit=1)
    seen_planner_user_prompts: list[str] = []

    def planner_handler(req: ChatRequest) -> ChatResponse:
        seen_planner_user_prompts.append(req.messages[-1].content)
        return ChatResponse(
            message=ChatMessage(
                role="assistant",
                content=json.dumps({
                    "plan_id": "plan_rag1",
                    "goal": "List workspace",
                    "steps": [{
                        "step_id": 1,
                        "description": "List files",
                        "tool_call": {"tool_name": "file_list", "arguments": {"path": "."}},
                        "dependencies": [],
                    }],
                }),
            ),
            model="mock-model.gguf",
            done=True,
        )

    fake_model = FakeLocalModelService(settings=settings, installed=["mock-model.gguf"], chat_handler=planner_handler)
    reg = ToolRegistry()
    fs_svc = FilesystemService(workspace_root=tmp_path / "workspace", rag_service=rag, cache_service=cache)
    from backend.app.tools.filesystem import register_filesystem_tools
    register_filesystem_tools(reg, fs_svc)
    validator = PlanValidator(reg, settings)
    planner = Planner(fake_model, validator, reg, settings, guard, memory_service=mem_svc, rag_service=rag, cache_service=cache)
    state_mgr = StateManager(settings)
    executor = Executor(reg, PermissionManager(settings), state_mgr, settings)
    evaluator = ResultEvaluator(fake_model, reg, guard)
    orch = AgentOrchestrator(state_mgr, planner, executor, evaluator, settings, rag_service=rag)

    rag.ingest_text("file", "notes.md", "notes.md", "Project Zephyr uses port 9443 for local TLS.")
    task = await state_mgr.create_task("Configure Project Zephyr port 9443")
    await orch.run_task(task.task_id)
    done = await state_mgr.get_task(task.task_id)
    assert done.status == TaskStatus.COMPLETED
    assert any("<recalled_rag_context>" in p and "9443" in p for p in seen_planner_user_prompts)


@pytest.mark.asyncio
async def test_rag_router_and_tools_and_doctor(tmp_path: Path):
    cache, rag = _make_rag_and_cache(tmp_path)
    sample = tmp_path / "workspace" / "guide.md"
    sample.write_text("# Setup Guide\nRun launch_dev.bat doctor to verify.", encoding="utf-8")

    # Tools
    t_ing = RagIngestFileTool(rag)
    t_dir = RagIngestDirectoryTool(rag)
    t_q = RagQueryTool(rag)
    t_list = RagListDocumentsTool(rag)
    t_rm = RagRemoveDocumentTool(rag)

    ing_res = await t_ing.execute(path="guide.md")
    assert ing_res["chunk_count"] >= 1
    assert (await t_dir.execute(path="."))["files_scanned"] >= 1
    q_res = await t_q.execute(query="launch_dev.bat doctor")
    assert q_res["count"] >= 1
    l_res = await t_list.execute()
    assert l_res["count"] == 1
    rm_res = await t_rm.execute(doc_id=ing_res["doc_id"])
    assert rm_res["deleted"] is True

    # FastAPI Router
    app = FastAPI()
    app.include_router(rag_router)
    app.state.rag_service = rag
    client = TestClient(app)

    assert client.post("/api/rag/ingest/file", json={"path": "guide.md"}).status_code == 200
    assert client.post("/api/rag/ingest/text", json={"source_type": "note", "source_id": "n1", "title": "Note 1", "text": "Custom note body"}).status_code == 200
    r_status = client.get("/api/rag/status")
    assert r_status.status_code == 200
    assert r_status.json()["document_count"] == 2
    r_docs = client.get("/api/rag/documents?source_type=note")
    assert r_docs.status_code == 200
    doc_id = r_docs.json()[0]["doc_id"]
    assert client.post("/api/rag/query", json={"query": "Custom note body"}).json()["count"] >= 1
    assert client.delete(f"/api/rag/documents/{doc_id}").json()["deleted"] is True

    # Doctor preflight check
    doc_check = check_rag_and_cache_storage(tmp_path)
    assert doc_check.status == "PASS"
