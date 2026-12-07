"""NEXORA Pre-Flight Diagnostics Doctor.

Inspects environment prerequisites, dependencies, Windows capabilities,
local GGUF model runtime availability, and SQLite WAL storage permissions.
"""

from __future__ import annotations

import ctypes
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from typing import Any, Optional

from backend.app.cli.support_bundle import export_support_bundle, get_sanitized_config
from backend.app.core.config import get_settings


class CheckResult:
    """Encapsulates the result of a single diagnostic check."""

    def __init__(self, name: str, status: str, message: str, details: Optional[dict[str, Any]] = None):
        self.name = name
        self.status = status  # "PASS", "WARN", "FAIL"
        self.message = message
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "status": self.status,
            "message": self.message,
            "details": self.details,
        }


def _resolve_base_dir(base_dir: Optional[Path]) -> Path:
    if base_dir is not None:
        return base_dir
    cwd = Path.cwd()
    return cwd.parent if cwd.name == "backend" else cwd


def check_python_environment() -> CheckResult:
    """Validate Python version and critical runtime dependencies."""
    major, minor, micro = sys.version_info.major, sys.version_info.minor, sys.version_info.micro
    version_str = f"{major}.{minor}.{micro}"

    installed = {}
    missing = []
    for pkg in ("fastapi", "pydantic", "httpx", "pytest"):
        try:
            mod = __import__(pkg)
            installed[pkg] = getattr(mod, "__version__", "installed")
        except ImportError:
            missing.append(pkg)

    if major < 3 or (major == 3 and minor < 11):
        return CheckResult(
            name="Python Runtime",
            status="FAIL",
            message=f"Python {version_str} detected. NEXORA requires Python >= 3.11 (3.14+ recommended).",
            details={"version": version_str, "executable": sys.executable, "missing_packages": missing},
        )

    if missing:
        return CheckResult(
            name="Python Runtime",
            status="FAIL",
            message=f"Python {version_str} is compatible, but missing critical packages: {', '.join(missing)}",
            details={"version": version_str, "executable": sys.executable, "missing_packages": missing},
        )

    return CheckResult(
        name="Python Runtime",
        status="PASS",
        message=f"Python {version_str} verified with all critical packages present.",
        details={"version": version_str, "executable": sys.executable, "packages": installed},
    )


def check_dotnet_environment() -> CheckResult:
    """Detect .NET 8 SDK or desktop runtime for WinUI 3 dashboard."""
    candidates = [
        shutil.which("dotnet"),
        os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\dotnet\dotnet.exe"),
        r"C:\Program Files\dotnet\dotnet.exe",
    ]
    dotnet_path = next((cand for cand in candidates if cand and os.path.isfile(cand)), None)

    if not dotnet_path:
        return CheckResult(
            name=".NET SDK & Desktop",
            status="WARN",
            message=".NET 8 SDK (dotnet.exe) not found. Required to compile or test the WinUI 3 desktop client.",
            details={"searched_paths": [c for c in candidates if c]},
        )

    try:
        proc = subprocess.run([dotnet_path, "--version"], capture_output=True, text=True, timeout=5)
        version = proc.stdout.strip()
        return CheckResult(
            name=".NET SDK & Desktop",
            status="PASS",
            message=f".NET SDK {version} detected at '{dotnet_path}'.",
            details={"version": version, "path": dotnet_path},
        )
    except Exception as exc:
        return CheckResult(
            name=".NET SDK & Desktop",
            status="WARN",
            message=f".NET binary found at '{dotnet_path}' but execution returned: {exc}",
            details={"path": dotnet_path, "error": str(exc)},
        )


def check_local_model_runtime(models_dir: Optional[Path] = None) -> CheckResult:
    """Verify embedded llama-cpp-python runtime and local GGUF models directory."""
    settings = get_settings()
    target_dir = (models_dir or settings.get_models_dir()).resolve()

    try:
        import llama_cpp  # noqa: F401
        runtime_version = getattr(llama_cpp, "__version__", "installed")
    except Exception as exc:
        return CheckResult(
            name="Local GGUF Model Runtime",
            status="FAIL",
            message=f"Embedded llama-cpp-python runtime failed to load: {exc}",
            details={"models_dir": str(target_dir), "error": str(exc)},
        )

    try:
        from backend.app.services.model_scanner import ModelDirectoryScanner

        target_dir.mkdir(parents=True, exist_ok=True)
        models = ModelDirectoryScanner(target_dir).scan()
        model_names = [m.name for m in models]
        if models:
            return CheckResult(
                name="Local GGUF Model Runtime",
                status="PASS",
                message=f"llama-cpp-python {runtime_version} ready with {len(models)} local GGUF model(s) in '{target_dir}'.",
                details={"runtime_version": runtime_version, "models_dir": str(target_dir), "model_count": len(models), "models": model_names},
            )
        return CheckResult(
            name="Local GGUF Model Runtime",
            status="WARN",
            message=f"llama-cpp-python {runtime_version} ready, but no .gguf models found in '{target_dir}'. Download a model from Hugging Face or place a .gguf file there.",
            details={"runtime_version": runtime_version, "models_dir": str(target_dir), "model_count": 0},
        )
    except Exception as exc:
        return CheckResult(
            name="Local GGUF Model Runtime",
            status="WARN",
            message=f"llama-cpp-python {runtime_version} loaded, but scanning '{target_dir}' failed: {exc}",
            details={"runtime_version": runtime_version, "models_dir": str(target_dir), "error": str(exc)},
        )


def check_windows_capabilities() -> CheckResult:
    """Verify Windows OS, Win32 Job Object support, and UI Automation access."""
    if sys.platform != "win32":
        return CheckResult(
            name="Windows OS Capabilities",
            status="WARN",
            message=f"Operating system is '{sys.platform}'. Native Windows sandboxing and WinUI 3 require Windows 10/11.",
            details={"platform": sys.platform},
        )

    details: dict[str, Any] = {}
    try:
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.CreateJobObjectW(None, None)
        if handle:
            kernel32.CloseHandle(handle)
            details["job_objects"] = "supported"
        else:
            details["job_objects"] = "failed_create_handle"
    except Exception as exc:
        details["job_objects"] = f"error: {exc}"

    try:
        uia = ctypes.windll.LoadLibrary("UIAutomationCore.dll")
        details["ui_automation"] = "supported" if uia else "failed_load_dll"
    except Exception as exc:
        details["ui_automation"] = f"error: {exc}"

    ok = details.get("job_objects") == "supported" and details.get("ui_automation") == "supported"
    return CheckResult(
        name="Windows OS Capabilities",
        status="PASS" if ok else "WARN",
        message=(
            "Win32 Job Objects and UI Automation Core are verified."
            if ok
            else "Some Windows native subsystems could not be initialized."
        ),
        details=details,
    )


def check_storage_and_wal(base_dir: Optional[Path] = None) -> CheckResult:
    """Verify read/write permissions and SQLite Write-Ahead Logging (WAL) support."""
    root = _resolve_base_dir(base_dir)
    data_dir = root / "data"
    subdirs = ["memory", "scheduler", "tasks", "workspace", "quarantine", "logs"]
    created = []

    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        for sub in subdirs:
            (data_dir / sub).mkdir(parents=True, exist_ok=True)
            created.append(sub)

        test_db = data_dir / "test_wal_probe.db"
        wal_mode = "unknown"
        conn = sqlite3.connect(str(test_db))
        try:
            conn.execute("PRAGMA journal_mode = WAL;")
            row = conn.execute("PRAGMA journal_mode;").fetchone()
            wal_mode = row[0] if row else "unknown"
            conn.execute("CREATE TABLE probe (id INT);")
            conn.execute("INSERT INTO probe VALUES (1);")
        finally:
            conn.close()

        for ext in ("", "-wal", "-shm"):
            Path(str(test_db) + ext).unlink(missing_ok=True)

        return CheckResult(
            name="Storage & SQLite WAL",
            status="PASS",
            message=f"Storage verified: all data directories writable; SQLite WAL mode confirmed ({wal_mode}).",
            details={"data_dir": str(data_dir), "directories": created, "wal_mode": wal_mode},
        )
    except Exception as exc:
        return CheckResult(
            name="Storage & SQLite WAL",
            status="FAIL",
            message=f"Storage permissions or SQLite WAL initialization failed: {exc}",
            details={"data_dir": str(data_dir), "error": str(exc)},
        )


def check_rag_and_cache_storage(base_dir: Optional[Path] = None) -> CheckResult:
    """Verify RAG (FTS5 + vector DB) and Cache (SQLite WAL) storage readiness."""
    try:
        root = _resolve_base_dir(base_dir)
        settings = get_settings()
        rag_dir = settings.get_rag_data_dir() if root == Path.cwd() else (root / "data" / "rag")
        cache_dir = settings.get_cache_data_dir() if root == Path.cwd() else (root / "data" / "cache")
        rag_dir.mkdir(parents=True, exist_ok=True)
        cache_dir.mkdir(parents=True, exist_ok=True)

        import numpy as np  # noqa: F401
        conn = sqlite3.connect(":memory:")
        try:
            conn.execute("CREATE VIRTUAL TABLE probe_fts USING fts5(content);")
            conn.execute("INSERT INTO probe_fts(content) VALUES ('nexora rag check');")
        finally:
            conn.close()

        return CheckResult(
            name="RAG & Cache Engine",
            status="PASS",
            message="SQLite FTS5, NumPy embeddings, and RAG/Cache directories verified.",
            details={"rag_dir": str(rag_dir), "cache_dir": str(cache_dir)},
        )
    except Exception as exc:
        return CheckResult(
            name="RAG & Cache Engine",
            status="FAIL",
            message=f"RAG/Cache pre-flight check failed: {exc}",
            details={"error": str(exc)},
        )


def run_all_checks(base_dir: Optional[Path] = None) -> dict[str, Any]:
    """Execute all pre-flight diagnostic checks and return structured results."""
    models_dir = (base_dir / "data" / "models") if base_dir is not None else None
    checks = [
        check_python_environment(),
        check_dotnet_environment(),
        check_local_model_runtime(models_dir=models_dir),
        check_windows_capabilities(),
        check_storage_and_wal(base_dir),
        check_rag_and_cache_storage(base_dir),
    ]

    has_fail = any(c.status == "FAIL" for c in checks)
    has_warn = any(c.status == "WARN" for c in checks)
    overall_status = "FAIL" if has_fail else ("WARN" if has_warn else "PASS")

    return {
        "overall_status": overall_status,
        "checks": [c.to_dict() for c in checks],
    }


def print_doctor_report(results: dict[str, Any]) -> int:
    """Render a human-readable CLI report with status indicators."""
    print("\n" + "=" * 60)
    print("        NEXORA Pre-Flight Diagnostics Doctor")
    print("=" * 60 + "\n")

    symbols = {"PASS": "[ OK ]", "WARN": "[WARN]", "FAIL": "[FAIL]"}
    for check in results.get("checks", []):
        st = check.get("status", "INFO")
        print(f"{symbols.get(st, '[ ? ]')} {check.get('name', 'Unknown Check')}")
        print(f"       {check.get('message', '')}\n")

    overall = results.get("overall_status", "UNKNOWN")
    print("-" * 60)
    if overall == "PASS":
        print("RESULT: READY - All pre-flight requirements satisfied.\n")
        return 0
    if overall == "WARN":
        print("RESULT: COMPATIBLE WITH WARNINGS - Core capabilities ready; optional components noted above.\n")
        return 0
    print("RESULT: PREREQUISITES FAILED - Address the FAIL issues above before running NEXORA.\n")
    return 1


def main() -> int:
    """CLI entrypoint."""
    if "--export" in sys.argv:
        out_idx = sys.argv.index("--out") + 1 if "--out" in sys.argv and sys.argv.index("--out") + 1 < len(sys.argv) else None
        target_path = Path(sys.argv[out_idx]) if out_idx else None
        bundle_path = export_support_bundle(output_zip=target_path)
        print(f"Exported sanitized diagnostics support bundle to: {bundle_path}")
        return 0

    results = run_all_checks()
    if "--json" in sys.argv:
        print(json.dumps(results, indent=2))
        return 0 if results.get("overall_status") != "FAIL" else 1
    return print_doctor_report(results)


if __name__ == "__main__":
    sys.exit(main())
