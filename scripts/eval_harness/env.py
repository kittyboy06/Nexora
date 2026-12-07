"""Isolated evaluation workspace seeding, environment lifecycle, and API polling helpers."""

from __future__ import annotations

import asyncio
import contextlib
import os
from pathlib import Path
import shutil
import tempfile
import time
from typing import Any, AsyncIterator
import zipfile

from backend.app.core import config as cfg_mod
from backend.app.core.config import Settings
from backend.app.main import create_app
from backend.app.models.agent import TaskStatus
from scripts.eval_harness.fixtures import SafeHarnessAppService, wire_live_eval_app

_TEMP_SUBDIRS = (
    "workspace",
    "external_downloads",
    "tasks",
    "memory",
    "research",
    "quarantine",
    "desktop_quarantine",
    "sandbox",
    "generated_tools",
    "scheduler",
    "conversations",
    "mcp",
)


def seed_eval_workspace(
    workspace_dir: Path,
    external_dir: Path,
    *,
    desktop_service: Any = None,
    desktop_session: Any = None,
    desktop_emergency: Any = None,
) -> None:
    """Populate a deterministic clean workspace, external folder, XLSX sample, and desktop binding."""
    for target_dir in (workspace_dir, external_dir):
        for child in list(target_dir.iterdir()):
            if child.is_dir():
                shutil.rmtree(child, ignore_errors=True)
            else:
                child.unlink(missing_ok=True)

    (workspace_dir / "src").mkdir(exist_ok=True)
    (workspace_dir / "tests").mkdir(exist_ok=True)
    (workspace_dir / "reports").mkdir(exist_ok=True)
    (workspace_dir / "Finance" / "Invoices" / "2026").mkdir(parents=True, exist_ok=True)
    (workspace_dir / "Legal").mkdir(exist_ok=True)
    (workspace_dir / "Media" / "Archive").mkdir(parents=True, exist_ok=True)
    (workspace_dir / "Store").mkdir(exist_ok=True)
    (workspace_dir / "Logistics").mkdir(exist_ok=True)
    (workspace_dir / "Accounting").mkdir(exist_ok=True)
    (workspace_dir / "Compliance").mkdir(exist_ok=True)
    (workspace_dir / "scripts").mkdir(exist_ok=True)

    (workspace_dir / ".env.example").write_text("APP_ENV=development\nLOG_LEVEL=INFO\n", encoding="utf-8")
    (workspace_dir / "inv_raw.txt").write_text("Invoice #2026-01 Acme Corp Total: $1250.00\n", encoding="utf-8")
    (workspace_dir / "temp_cache.log").write_text("stale cache entry\n", encoding="utf-8")
    (workspace_dir / "src" / "sample.py").write_text("def add(a: int, b: int) -> int:\n    return a + b\n", encoding="utf-8")
    (workspace_dir / "src" / "custom_tool.py").write_text("def run():\n    return 'custom_tool_ok'\n\nprint(run())\n", encoding="utf-8")
    (workspace_dir / "tests" / "test_sample.py").write_text(
        "from src.sample import add\n\ndef test_add():\n    assert add(2, 3) == 5\n",
        encoding="utf-8",
    )
    (workspace_dir / "run_check.py").write_text("import sys\nprint('NEXORA_SCRIPT_OK', sys.version_info[:2])\n", encoding="utf-8")
    (workspace_dir / "Finance" / "Invoices" / "2026" / "invoice.csv").write_text(
        "item,qty,total\nAcme Cloud License,2,1250.00\n",
        encoding="utf-8",
    )
    (workspace_dir / "Legal" / "nda_2026.txt").write_text("Mutual NDA 2026 - Confidentiality period: 5 years.\n", encoding="utf-8")
    (workspace_dir / "Media" / "draft_post.md").write_text("# Q2 Launch Draft\nLocal-first AI orchestration.\n", encoding="utf-8")
    (workspace_dir / "Store" / "catalog.json").write_text('{"sku": "NX-100", "price": 49, "currency": "USD"}\n', encoding="utf-8")
    (workspace_dir / "Store" / "old_banner.tmp").write_text("deprecated banner asset\n", encoding="utf-8")
    (workspace_dir / "Logistics" / "manifest.txt").write_text("Shipment #L-402: 18 crates bound for Depot North.\n", encoding="utf-8")
    (workspace_dir / "Accounting" / "q1_ledger.csv").write_text("account,balance\nOperating,48500\nReserve,12000\n", encoding="utf-8")
    (workspace_dir / "Compliance" / "hipaa_checklist.md").write_text(
        "# HIPAA Audit 2026\n- Encryption: Verified\n- Access Logs: Enabled\n",
        encoding="utf-8",
    )
    (workspace_dir / "scripts" / "etl_validate.py").write_text("print('ETL_VALIDATE_OK rows=42')\n", encoding="utf-8")

    xlsx_path = workspace_dir / "Finance" / "Invoices" / "2026" / "invoice.xlsx"
    with zipfile.ZipFile(xlsx_path, "w") as zf:
        zf.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>',
        )
        zf.writestr(
            "xl/worksheets/sheet1.xml",
            '<?xml version="1.0" encoding="UTF-8"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>Item</t></is></c>'
            '<c r="B1" t="inlineStr"><is><t>Total</t></is></c></row>'
            '<row r="2"><c r="A2" t="inlineStr"><is><t>Acme Invoice</t></is></c>'
            '<c r="B2"><v>1250</v></c></row></sheetData></worksheet>',
        )

    (external_dir / "ext_invoice.txt").write_text("External Downloads Invoice #2026-99 Total: $900.00\n", encoding="utf-8")
    (external_dir / "lease_agreement.txt").write_text("Commercial Lease #8841 Term: 24 months Rent: $4200/mo\n", encoding="utf-8")

    if desktop_service is not None:
        desktop_service.emergency_manager.reset(authorized=True)
        desktop_service.session_manager.bind_window(1001)
    elif desktop_emergency is not None and desktop_session is not None:
        desktop_emergency.reset(authorized=True)
        desktop_session.bind_window(1001)


@contextlib.asynccontextmanager
async def isolated_live_eval_app(
    project_root: Path,
    *,
    prefix: str = "nexora_eval_",
    models_dir: str | None = None,
    active_model: str | None = None,
) -> AsyncIterator[tuple[Any, Path, Path, SafeHarnessAppService]]:
    """Spin up a booted NEXORA app isolated to a fresh temporary data directory tree."""
    temp_dir = Path(tempfile.mkdtemp(prefix=prefix))
    for sub in _TEMP_SUBDIRS:
        (temp_dir / sub).mkdir(parents=True, exist_ok=True)
    workspace_dir = temp_dir / "workspace"
    external_dir = temp_dir / "external_downloads"

    env_updates: dict[str, str] = {
        "WORKSPACE_DIR": str(workspace_dir),
        "TASK_DATA_DIR": str(temp_dir / "tasks"),
        "MEMORY_DATA_DIR": str(temp_dir / "memory"),
        "RESEARCH_DATA_DIR": str(temp_dir / "research"),
        "QUARANTINE_DATA_DIR": str(temp_dir / "quarantine"),
        "DESKTOP_QUARANTINE_DIR": str(temp_dir / "desktop_quarantine"),
        "SANDBOX_DATA_DIR": str(temp_dir / "sandbox"),
        "GENERATED_TOOLS_DIR": str(temp_dir / "generated_tools"),
        "SCHEDULER_DATA_DIR": str(temp_dir / "scheduler"),
        "CONVERSATION_DATA_DIR": str(temp_dir / "conversations"),
        "MCP_DATA_DIR": str(temp_dir / "mcp"),
        "SKILLS_DATA_DIR": str(project_root / "data" / "skills"),
    }
    resolved_models_dir = models_dir or os.environ.get("NEXORA_EVAL_MODELS_DIR") or os.environ.get("MODELS_DIR")
    if resolved_models_dir:
        env_updates["MODELS_DIR"] = resolved_models_dir
    resolved_active_model = active_model or os.environ.get("NEXORA_EVAL_ACTIVE_MODEL") or os.environ.get("ACTIVE_MODEL")
    if resolved_active_model:
        env_updates["ACTIVE_MODEL"] = resolved_active_model

    prev_env = {k: os.environ.get(k) for k in env_updates}
    cfg_mod.get_settings.cache_clear()
    os.environ.update(env_updates)

    app = create_app()
    safe_app_svc: SafeHarnessAppService | None = None
    try:
        async with app.router.lifespan_context(app):
            settings: Settings = cfg_mod.get_settings()
            safe_app_svc = wire_live_eval_app(app, settings, temp_dir, workspace_dir)
            yield app, workspace_dir, external_dir, safe_app_svc
    finally:
        if safe_app_svc is not None:
            safe_app_svc.cleanup()
        shutil.rmtree(temp_dir, ignore_errors=True)
        for key, old_val in prev_env.items():
            if old_val is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = old_val
        cfg_mod.get_settings.cache_clear()


async def poll_until_terminal_and_approve(
    client: Any,
    task_id: str,
    *,
    timeout_seconds: float,
) -> tuple[dict[str, Any], int, bool]:
    """Poll `/api/agent/tasks/{task_id}` until terminal state, auto-approving Tier-2 prompts."""
    approvals_granted = 0
    task_data: dict[str, Any] = {}
    deadline = time.perf_counter() + timeout_seconds
    terminal_states = {
        TaskStatus.COMPLETED.value,
        TaskStatus.FAILED.value,
        TaskStatus.CANCELLED.value,
        TaskStatus.EXPIRED.value,
    }

    while time.perf_counter() < deadline:
        await asyncio.sleep(0.25)
        resp = await client.get(f"/api/agent/tasks/{task_id}")
        task_data = resp.json()["task"]
        status = task_data["status"]

        if status == TaskStatus.WAITING_APPROVAL.value and task_data.get("pending_approval"):
            appr_id = task_data["pending_approval"]["approval_id"]
            await client.post(
                f"/api/agent/tasks/{task_id}/approve",
                json={"approval_id": appr_id, "approved": True},
            )
            approvals_granted += 1
            continue

        if status in terminal_states:
            return task_data, approvals_granted, False

    await client.post(f"/api/agent/tasks/{task_id}/cancel")
    task_data["status"] = "TIMEOUT"
    task_data["error_message"] = f"Timed out after {timeout_seconds}s"
    return task_data, approvals_granted, True
