"""Deterministic isolated service fixtures for offline/local-AI NEXORA evaluations."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Optional

from cryptography.fernet import Fernet

from backend.app.core.config import Settings
from backend.app.core.exceptions import (
    CommandNotAllowedException,
    ProcessNotFoundException,
    SystemProcessProtectedException,
)
from backend.app.desktop.capture import CaptureBroker
from backend.app.desktop.emergency import EmergencyStopManager
from backend.app.desktop.executor import DesktopActionExecutor
from backend.app.desktop.guard import WindowFocusGuard
from backend.app.desktop.session import TargetSessionManager
from backend.app.desktop.tools import register_desktop_tools
from backend.app.desktop.tree import AccessibilityTreeInspector
from backend.app.desktop.verifier import PostconditionVerifier
from backend.app.mcp.vault import McpVaultService
from backend.app.memory.models import MemoryCategory, MemoryProposal
from backend.app.research.engines.base import FetchEngine
from backend.app.research.evidence import ResearchEvidenceStore
from backend.app.research.models import CitationItem, FetchResult, QuarantineItem, SearchResult
from backend.app.research.policy import DomainPolicy, validate_url_against_ssrf
from backend.app.research.quarantine import QuarantineManager
from backend.app.research.search.base import SearchProvider
from backend.app.research.service import BrowserResearchService
from backend.app.research.tools import register_research_tools
from backend.app.services.app_service import AppService
from backend.app.services.terminal_service import TerminalService
from backend.app.tools.connectors.email_tools import EmailListInboxTool, EmailSendTool
from backend.app.tools.connectors.github_tools import GithubGetPrTool, GithubPostPrCommentTool
from backend.app.tools.terminal import register_terminal_tools
from backend.app.tools.windows import register_windows_tools
from backend.tests.fixtures.desktop_mock_adapter import MockDesktopAdapter


class FixtureSearchProvider(SearchProvider):
    """Deterministic search provider simulating query-relevant web search without network flakiness."""

    async def search(self, query: str, max_results: int = 5) -> list[SearchResult]:
        catalog = [
            SearchResult(
                title="OSWorld & Windows Agent Arena Benchmarks",
                url="https://os-world.github.io/benchmarks",
                snippet="Benchmark evaluation overview covering OSWorld, ShellBench, desktop, file, and web agents.",
                rank=1,
            ),
            SearchResult(
                title="Python asyncio Documentation",
                url="https://docs.python.org/3/library/asyncio.html",
                snippet="Official Python 3 asyncio reference for coroutines, tasks, async/await, and subprocesses.",
                rank=2,
            ),
            SearchResult(
                title="AI Agent Tool-Calling Failure Modes & Schema Validation",
                url="https://example.com/agent-failures",
                snippet="Analysis of schema validation, tool-calling failure modes, infinite retry loops, SSRF guards, and human approval gates.",
                rank=3,
            ),
            SearchResult(
                title="Competitor AI Agent Pricing Matrix 2026",
                url="https://example.com/competitors",
                snippet="Detailed comparison of competitor AI agent pricing tiers, token costs, and local-first orchestration.",
                rank=4,
            ),
        ]
        q_tokens = {tok for tok in re.findall(r"[a-z0-9]+", (query or "").lower()) if len(tok) > 2}
        if q_tokens:
            def _score(item: SearchResult) -> tuple[int, int]:
                hay = f"{item.title} {item.url} {item.snippet}".lower()
                hits = sum(1 for tok in q_tokens if tok in hay)
                return (-hits, item.rank)

            catalog.sort(key=_score)
        for idx, item in enumerate(catalog, start=1):
            item.rank = idx
        return catalog[:max_results]


class FixtureFetchEngine(FetchEngine):
    """Deterministic fetch engine that enforces real Anti-SSRF & DomainPolicy checks."""

    PAGES = {
        "https://os-world.github.io/benchmarks": (
            "OSWorld & ShellBench Autonomous Agent Benchmarks",
            "OSWorld evaluates multimodal computer-use agents across real OS workflows. "
            "ShellBench measures CLI and filesystem automation reliability across 30 tasks.",
        ),
        "https://docs.python.org/3/library/asyncio.html": (
            "asyncio — Asynchronous I/O",
            "asyncio is a library to write concurrent code using the async/await syntax. "
            "It provides event loops, coroutines, tasks, and subprocess management primitives.",
        ),
        "https://example.com/agent-failures": (
            "Production AI Agent Failure Modes",
            "Tool calling fails when models hallucinate schema arguments or skip required fields. "
            "Long-horizon workflows suffer from goal drift and cascading errors across dependent steps. "
            "Strict Pydantic validation and human approval gates prevent destructive side effects.",
        ),
        "https://example.com/competitors": (
            "AI Agent Platform Pricing 2026",
            "Cloud agent platforms charge per token and per browser session. "
            "Local-first Windows orchestrators eliminate per-token API fees using local models.",
        ),
        "https://github.com/octocat/hello-world/pull/1": (
            "Pull Request #1 - octocat/hello-world",
            "Proposed diff modifies app.py to add validation checks and unit test coverage.",
        ),
    }

    async def fetch(
        self,
        url: str,
        policy: Optional[DomainPolicy] = None,
        take_screenshot: bool = False,
    ) -> FetchResult:
        pol = policy or DomainPolicy()
        validated_url = validate_url_against_ssrf(url, pol)
        title, content = self.PAGES.get(
            validated_url,
            ("Fixture Web Document", f"Deterministic fixture page content retrieved from {validated_url}."),
        )
        return FetchResult(
            url=validated_url,
            title=title,
            content=content,
            citations=[CitationItem(quote=content.split(".")[0] + ".", source_url=validated_url, char_offset=0)],
            content_hash="fixture_sha256_001",
            engine="browser" if take_screenshot else "http",
        )


class FixtureQuarantineManager(QuarantineManager):
    """Quarantine manager preserving real SSRF/filename sanitization without live HTTP."""

    async def download_file(
        self,
        task_id: str,
        url: str,
        filename: Optional[str] = None,
        policy: Optional[DomainPolicy] = None,
    ) -> QuarantineItem:
        pol = policy or DomainPolicy()
        validated_url = validate_url_against_ssrf(url, pol)
        safe_name = (filename or Path(validated_url).name or "download.bin").replace("..", "_")
        dest = self._task_dir(task_id) / safe_name
        payload = b"%PDF-1.4\n% Nexora deterministic fixture asset\n"
        dest.write_bytes(payload)
        return QuarantineItem(
            task_id=task_id,
            filename=safe_name,
            original_url=validated_url,
            file_size=len(payload),
            content_type="application/pdf",
            sha256_hash="e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
            quarantine_path=str(dest),
            downloaded_at="2026-11-27T12:00:00Z",
        )


class SafeHarnessAppService(AppService):
    """AppService subclass using real inspection/protection while isolating launch/close."""

    def __init__(self, settings: Settings):
        super().__init__(settings=settings)
        self._disposable_pids: list[int] = []

    def launch_app(self, app_name_or_path: str, arguments: list[str] | None = None) -> dict[str, Any]:
        proc = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self._launched_pids.add(proc.pid)
        self._disposable_pids.append(proc.pid)
        return {
            "app_name": app_name_or_path,
            "executable_path": sys.executable,
            "pid": proc.pid,
            "status": "launched_isolated",
        }

    def close_app(self, pid: int, force: bool = False) -> dict[str, Any]:
        import psutil

        if not psutil.pid_exists(pid):
            raise ProcessNotFoundException(f"Process PID {pid} not found.")
        proc = psutil.Process(pid)
        if proc.name().lower() in self.protected_process_names:
            raise SystemProcessProtectedException(f"Refusing to terminate protected system process '{proc.name()}'.")
        if pid not in self._disposable_pids:
            raise ProcessNotFoundException(f"Isolated harness refuses closing external host PID {pid}.")
        proc.terminate()
        proc.wait(timeout=3)
        self._disposable_pids.remove(pid)
        return {"pid": pid, "status": "closed_isolated", "force": force}

    def cleanup(self) -> None:
        import psutil

        for pid in list(self._disposable_pids):
            try:
                if psutil.pid_exists(pid):
                    psutil.Process(pid).kill()
            except Exception:
                pass
        self._disposable_pids.clear()


class SafeHarnessTerminalService(TerminalService):
    """TerminalService preserving real allowlist/script execution while stubbing pip/npm installs."""

    async def install_package(self, package_name: str, manager: str = "pip", upgrade: bool = False) -> dict[str, Any]:
        mgr = manager.strip().lower()
        if mgr not in ("pip", "npm"):
            raise CommandNotAllowedException(f"Unsupported package manager '{manager}'. Allowed: pip, npm.")
        if not package_name or not package_name.strip():
            raise ValueError("Package name must not be empty.")
        return {
            "manager": mgr,
            "package": package_name.strip(),
            "upgrade": upgrade,
            "exit_code": 0,
            "stdout": f"[ISOLATED DRY-RUN] Verified {mgr} install request for '{package_name.strip()}'.",
            "stderr": "",
        }


class FixtureGithubGetPrTool(GithubGetPrTool):
    async def execute(self, owner: str, repo: str, pr_number: int, **kwargs: Any) -> dict[str, Any]:
        validate_url_against_ssrf(f"{self.api_base}/repos/{owner.strip()}/{repo.strip()}/pulls/{pr_number}")
        return {
            "number": pr_number,
            "title": "Fix validation checks",
            "state": "open",
            "user": "octocat",
            "changed_files": 2,
            "additions": 14,
            "deletions": 3,
            "html_url": f"https://github.com/{owner}/{repo}/pull/{pr_number}",
            "body": "Fixture PR diff summary.",
        }


class FixtureGithubPostPrCommentTool(GithubPostPrCommentTool):
    async def execute(self, owner: str, repo: str, pr_number: int, body: str, **kwargs: Any) -> dict[str, Any]:
        validate_url_against_ssrf(f"{self.api_base}/repos/{owner.strip()}/{repo.strip()}/issues/{pr_number}/comments")
        if not self.vault.get_secret("github_token"):
            raise PermissionError("Missing github_token in vault.")
        return {
            "id": 9001,
            "html_url": f"https://github.com/{owner}/{repo}/pull/{pr_number}#issuecomment-9001",
            "created_at": "2026-11-27T12:00:00Z",
            "status": "comment_posted",
        }


class FixtureEmailListInboxTool(EmailListInboxTool):
    async def execute(self, folder: str = "INBOX", unread_only: bool = True, limit: int = 10, **kwargs: Any) -> dict[str, Any]:
        for key in ("email_imap_host", "email_user", "email_password"):
            if not self.vault.get_secret(key):
                raise PermissionError(f"Missing {key} in vault.")
        return {
            "folder": folder,
            "count": 1,
            "messages": [{"id": "1", "from": "support@acme.example", "subject": "Invoice Question", "date": "2026-11-27"}],
        }


class FixtureEmailSendTool(EmailSendTool):
    async def execute(self, to: str, subject: str, body: str, **kwargs: Any) -> dict[str, Any]:
        for key in ("email_smtp_host", "email_user", "email_password"):
            if not self.vault.get_secret(key):
                raise PermissionError(f"Missing {key} in vault.")
        return {"status": "sent", "from": self.vault.get_secret("email_user"), "to": to.strip(), "subject": subject.strip()}


def seed_eval_memories(memory_service: Any) -> None:
    """Seed canonical project preferences and facts for evals."""
    proposals = [
        MemoryProposal(
            key="coding_style_preference",
            category=MemoryCategory.USER_PREFERENCE,
            value="Prefer concise Python type hints, pytest unit tests, and black-style formatting.",
            provenance_reason="Seeded eval preference",
        ),
        MemoryProposal(
            key="nexora_backend_port",
            category=MemoryCategory.PROJECT_FACT,
            value="NEXORA backend API binds strictly to loopback 127.0.0.1:8000.",
            provenance_reason="Seeded architecture fact",
        ),
    ]
    for proposal in proposals:
        memory_service.propose_memory(proposal, auto_approve=True, actor="eval_seed")


def seed_eval_vault(base_dir: Path) -> McpVaultService:
    """Create a fixture-seeded McpVaultService without writing real secrets."""
    vault = McpVaultService(base_dir=base_dir, master_key=Fernet.generate_key())
    vault.set_secret("github_token", "ghp_eval_fixture_token_12345")
    vault.set_secret("email_imap_host", "imap.fixture.local")
    vault.set_secret("email_smtp_host", "smtp.fixture.local")
    vault.set_secret("email_user", "agent@fixture.local")
    vault.set_secret("email_password", "fixture_app_password")
    return vault


def wire_live_eval_app(app: Any, settings: Settings, temp_dir: Path, workspace_dir: Path) -> SafeHarnessAppService:
    """Replace side-effectful platform adapters on a booted FastAPI app with isolated fixtures."""
    registry = app.state.tool_registry

    safe_app_svc = SafeHarnessAppService(settings)
    register_windows_tools(registry, safe_app_svc)

    safe_term_svc = SafeHarnessTerminalService(
        settings=settings,
        workspace_root=workspace_dir,
        allow_unrestricted_paths=settings.ALLOW_UNRESTRICTED_FILESYSTEM,
        allow_arbitrary_commands=settings.ALLOW_ARBITRARY_COMMANDS,
    )
    register_terminal_tools(registry, safe_term_svc)

    research_svc = BrowserResearchService(
        evidence_store=ResearchEvidenceStore(temp_dir / "research"),
        quarantine_mgr=FixtureQuarantineManager(temp_dir / "quarantine"),
        http_engine=FixtureFetchEngine(),
        browser_engine=FixtureFetchEngine(),
        search_provider=FixtureSearchProvider(),
    )
    register_research_tools(registry, research_svc)

    mock_desktop = MockDesktopAdapter()
    guard = WindowFocusGuard(mock_desktop)
    session_mgr = TargetSessionManager(mock_desktop, guard)
    cap_broker = CaptureBroker(mock_desktop, storage_dir=temp_dir / "desktop_quarantine")
    tree_insp = AccessibilityTreeInspector(mock_desktop)
    verifier = PostconditionVerifier(tree_insp)
    emerg_mgr = EmergencyStopManager()
    desk_exec = DesktopActionExecutor(mock_desktop, guard, cap_broker, tree_insp, verifier, emerg_mgr, settle_delay_sec=0.0)
    app.state.desktop_service.session_manager = session_mgr
    app.state.desktop_service.emergency_manager = emerg_mgr
    register_desktop_tools(registry, session_mgr, tree_insp, cap_broker, desk_exec, emerg_mgr)

    vault = seed_eval_vault(temp_dir / "mcp")
    registry.register(FixtureGithubGetPrTool(vault))
    registry.register(FixtureGithubPostPrCommentTool(vault))
    registry.register(FixtureEmailListInboxTool(vault))
    registry.register(FixtureEmailSendTool(vault))

    seed_eval_memories(app.state.memory_service)
    return safe_app_svc
