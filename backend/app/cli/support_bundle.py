"""Sanitized diagnostics support bundle exporter for NEXORA."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import sys
from typing import Any, Optional
import zipfile

from backend.app.core.config import get_settings
from backend.app.core.security_scrubber import scrub_secrets


def get_sanitized_config() -> dict[str, Any]:
    """Retrieve application configuration with all sensitive credentials masked."""
    try:
        cfg = get_settings().model_dump()
        sanitized: dict[str, Any] = {}
        sensitive_substrings = ("token", "secret", "password", "key", "auth", "credential")
        for key, value in cfg.items():
            if any(sub in key.lower() for sub in sensitive_substrings) and value:
                sanitized[key] = "[REDACTED_SECRET]"
            elif isinstance(value, set):
                sanitized[key] = sorted(list(value))
            elif isinstance(value, tuple):
                sanitized[key] = list(value)
            elif isinstance(value, Path):
                sanitized[key] = str(value)
            else:
                sanitized[key] = value
        return sanitized
    except Exception as exc:
        return {"error": f"Failed to dump config: {exc}"}


def _read_recent_scrubbed_logs(base_dir: Path, max_lines: int = 500) -> str:
    """Locate runtime logs under data/logs and return the scrubbed tail."""
    settings = get_settings()
    log_dir = base_dir / "data" / "logs"
    candidates = [
        log_dir / settings.get_log_file_path().name,
        log_dir / "nexora_backend.log",
        log_dir / "nexora.log",
    ]
    log_file = next((p for p in candidates if p.exists() and p.is_file()), None)
    if log_file is None:
        return "No log file found."

    try:
        with open(log_file, "r", encoding="utf-8", errors="replace") as fh:
            lines = fh.readlines()
            recent_lines = lines[-max_lines:] if len(lines) > max_lines else lines
            return scrub_secrets("".join(recent_lines))
    except Exception as exc:
        return scrub_secrets(f"Error reading log file: {exc}")


def export_support_bundle(
    base_dir: Optional[Path] = None,
    output_zip: Optional[Path] = None,
    *,
    diagnostics_report: Optional[dict[str, Any]] = None,
) -> Path:
    """Collect system diagnostics, component health, and scrubbed logs into a sanitized ZIP."""
    if not base_dir:
        cwd = Path.cwd()
        base_dir = cwd.parent if cwd.name == "backend" else cwd

    diag_dir = base_dir / "diagnostics"
    diag_dir.mkdir(parents=True, exist_ok=True)

    if not output_zip:
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        output_zip = diag_dir / f"nexora-diagnostics-{timestamp}.zip"

    system_info = {
        "os_name": platform.system(),
        "os_release": platform.release(),
        "os_version": platform.version(),
        "architecture": platform.machine(),
        "processor": platform.processor(),
        "python_executable": sys.executable,
        "python_version": sys.version,
        "cpu_count": os.cpu_count(),
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
    }

    if diagnostics_report is None:
        from backend.app.cli.doctor import run_all_checks
        diagnostics_report = run_all_checks(base_dir)

    data_dir = base_dir / "data"
    component_status = {
        "tasks_dir_present": (data_dir / "tasks").exists(),
        "task_count": len(list((data_dir / "tasks").glob("*.json"))) if (data_dir / "tasks").exists() else 0,
        "memory_db_present": (data_dir / "memory" / "nexora_memory.db").exists(),
        "rag_db_present": (data_dir / "rag" / "nexora_rag.db").exists(),
        "cache_db_present": (data_dir / "cache" / "nexora_cache.db").exists(),
        "scheduler_db_present": (data_dir / "scheduler" / "nexora_scheduler.db").exists(),
        "skills_installed": len(list((data_dir / "skills").iterdir())) if (data_dir / "skills").exists() else 0,
        "mcp_servers_installed": len(list((data_dir / "mcp").glob("*.json"))) if (data_dir / "mcp").exists() else 0,
        "generated_tools_count": len(list((data_dir / "tools" / "generated").glob("*.py"))) if (data_dir / "tools" / "generated").exists() else 0,
    }

    scrubbed_logs = _read_recent_scrubbed_logs(base_dir)
    sanitized_config = get_sanitized_config()

    with zipfile.ZipFile(output_zip, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("system_info.json", json.dumps(system_info, indent=2, default=str))
        zf.writestr("diagnostics_report.json", json.dumps(diagnostics_report, indent=2, default=str))
        zf.writestr("component_status.json", json.dumps(component_status, indent=2, default=str))
        zf.writestr("sanitized_config.json", json.dumps(sanitized_config, indent=2, default=str))
        zf.writestr("recent_logs.log", scrubbed_logs)

    return output_zip
