"""Windows Win32 Job Object Runner for Sandbox Process Isolation."""

import asyncio
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from typing import Any, Optional
import uuid

from backend.app.core.json_utils import read_json_file, write_json_atomic
from backend.app.sandbox.models import SandboxRunResult, SandboxRunStatus, TestCase
from backend.app.sandbox.runners.base import SandboxRunner
from backend.app.sandbox.runners.win32_job import (
    build_kernel32_client,
    create_job_object,
    query_job_peak_memory,
)

_OUTPUT_STATUS_MAP: dict[str, SandboxRunStatus] = {
    "TESTS_PASSED": SandboxRunStatus.TESTS_PASSED,
    "TESTS_FAILED": SandboxRunStatus.TESTS_FAILED,
    "EXECUTION_SUCCESS": SandboxRunStatus.EXECUTION_SUCCESS,
}


class Win32JobObjectRunner(SandboxRunner):
    """Enforces OS-kernel level memory, process count, and lifetime limits via Win32 Job Objects."""

    def __init__(
        self,
        base_sandbox_dir: Optional[Path] = None,
        memory_limit_bytes: int = 256 * 1024 * 1024,
        active_process_limit: int = 1,
    ) -> None:
        self.base_sandbox_dir = (base_sandbox_dir or Path("data/sandbox")).resolve()
        self.memory_limit_bytes = memory_limit_bytes
        self.active_process_limit = active_process_limit
        self.base_sandbox_dir.mkdir(parents=True, exist_ok=True)
        self.kernel32 = build_kernel32_client()

    def _sanitize_environment(self, workspace_path: Path) -> dict[str, str]:
        """Build a sterile environment with all ambient user secrets and API keys removed."""
        clean_env: dict[str, str] = {}
        if sys.platform == "win32":
            sys_root = os.environ.get("SystemRoot", "C:\\Windows")
            clean_env["SystemRoot"] = sys_root
            clean_env["ComSpec"] = os.environ.get("ComSpec", "C:\\Windows\\system32\\cmd.exe")
            py_dir = os.path.dirname(sys.executable)
            clean_env["PATH"] = f"{py_dir};{os.path.join(sys_root, 'system32')};{sys_root}"
        else:
            clean_env["PATH"] = "/usr/bin:/bin"

        clean_env["PYTHONPATH"] = str(workspace_path)
        clean_env["PYTHONUNBUFFERED"] = "1"
        clean_env["PYTHONDONTWRITEBYTECODE"] = "1"
        tmp_dir = workspace_path / "tmp"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        clean_env["TEMP"] = str(tmp_dir)
        clean_env["TMP"] = str(tmp_dir)
        return clean_env

    def _sync_execute(
        self,
        run_id: str,
        tool_name: str,
        code: str,
        mode: str,
        test_cases: Optional[list[TestCase]],
        runtime_arguments: Optional[dict[str, Any]],
        task_id: Optional[str],
        timeout_seconds: float,
    ) -> SandboxRunResult:
        """Execute the sandboxed child process and collect telemetry cleanly."""
        workspace = self.base_sandbox_dir / run_id
        workspace.mkdir(parents=True, exist_ok=True)
        source_sha256 = hashlib.sha256(code.encode("utf-8")).hexdigest()
        now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

        (workspace / "tool.py").write_text(code, encoding="utf-8")
        entrypoint_src = Path(__file__).resolve().parent.parent / "entrypoint.py"
        entrypoint_dst = workspace / "entrypoint.py"
        shutil.copy2(entrypoint_src, entrypoint_dst)
        write_json_atomic(
            workspace / "input.json",
            {
                "mode": mode,
                "tool_name": tool_name,
                "runtime_arguments": runtime_arguments or {},
                "test_cases": [tc.model_dump() for tc in test_cases] if test_cases else [],
            },
        )

        job_handle = create_job_object(self.kernel32, self.memory_limit_bytes, self.active_process_limit)
        clean_env = self._sanitize_environment(workspace)
        start_time = time.perf_counter()
        peak_memory_bytes = 0
        status = SandboxRunStatus.ERROR
        exit_code = -1
        stdout_text = ""
        stderr_text = ""
        output_payload = None
        test_results: list[dict[str, Any]] = []

        try:
            proc = subprocess.Popen(
                [sys.executable, str(entrypoint_dst)],
                cwd=str(workspace),
                env=clean_env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            if job_handle and self.kernel32:
                self.kernel32.AssignProcessToJobObject(job_handle, int(proc._handle))

            try:
                stdout_text, stderr_text = proc.communicate(timeout=timeout_seconds)
                exit_code = proc.returncode
            except subprocess.TimeoutExpired:
                proc.kill()
                stdout_text, stderr_text = proc.communicate()
                status = SandboxRunStatus.TIMEOUT
                exit_code = -99

            if job_handle:
                peak_memory_bytes = query_job_peak_memory(self.kernel32, job_handle)

            if exit_code in (-1073741801, 3221225495) or (
                exit_code != 0 and peak_memory_bytes > self.memory_limit_bytes
            ):
                status = SandboxRunStatus.OOM_KILLED
            elif status != SandboxRunStatus.TIMEOUT:
                out_data = read_json_file(workspace / "output.json")
                if isinstance(out_data, dict):
                    status = _OUTPUT_STATUS_MAP.get(str(out_data.get("status", "")), SandboxRunStatus.ERROR)
                    output_payload = out_data.get("output")
                    raw_results = out_data.get("test_results", [])
                    test_results = raw_results if isinstance(raw_results, list) else []
                    err_msg = out_data.get("error")
                    if err_msg:
                        stderr_text = f"{stderr_text}\n{err_msg}".strip() if stderr_text else str(err_msg)
                    tb_msg = out_data.get("traceback")
                    if tb_msg and err_msg:
                        stderr_text = f"{stderr_text}\n{tb_msg}".strip()
                elif (workspace / "output.json").exists():
                    status = SandboxRunStatus.ERROR
                    stderr_text += "\nFailed reading output.json: invalid JSON payload"
                else:
                    status = SandboxRunStatus.ERROR
        except Exception as exc:
            status = SandboxRunStatus.ERROR
            stderr_text += f"\nSandbox execution exception: {exc}"
        finally:
            if job_handle and self.kernel32:
                self.kernel32.CloseHandle(job_handle)
            shutil.rmtree(workspace, ignore_errors=True)

        return SandboxRunResult(
            run_id=run_id,
            task_id=task_id,
            tool_name=tool_name,
            status=status,
            exit_code=exit_code,
            execution_time_ms=round((time.perf_counter() - start_time) * 1000, 2),
            peak_memory_bytes=peak_memory_bytes,
            test_results=test_results,
            output=output_payload,
            stdout=stdout_text,
            stderr=stderr_text,
            source_sha256=source_sha256,
            timestamp=now_iso,
        )

    async def run(
        self,
        tool_name: str,
        code: str,
        mode: str = "test",
        test_cases: Optional[list[TestCase]] = None,
        runtime_arguments: Optional[dict[str, Any]] = None,
        task_id: Optional[str] = None,
        timeout_seconds: float = 15.0,
    ) -> SandboxRunResult:
        """Run tool in sandbox asynchronously without blocking the event loop."""
        return await asyncio.to_thread(
            self._sync_execute,
            run_id=f"run_{uuid.uuid4().hex[:12]}",
            tool_name=tool_name,
            code=code,
            mode=mode,
            test_cases=test_cases,
            runtime_arguments=runtime_arguments,
            task_id=task_id,
            timeout_seconds=timeout_seconds,
        )
