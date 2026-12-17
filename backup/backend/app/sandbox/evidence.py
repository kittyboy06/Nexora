"""Immutable Evidence Store for Sandbox Runs."""

from pathlib import Path
from typing import Optional

from backend.app.core.json_utils import read_json_file, write_json_atomic
from backend.app.core.paths import sanitize_identifier_segment
from backend.app.sandbox.models import SandboxRunResult


class SandboxEvidenceStore:
    """Persists immutable telemetry and execution results for auditing and promotion."""

    def __init__(self, runs_dir: Optional[Path] = None) -> None:
        self.runs_dir = (runs_dir or Path("data/sandbox/runs")).resolve()
        self.runs_dir.mkdir(parents=True, exist_ok=True)

    def _run_path(self, run_id: str) -> Path:
        safe_id = sanitize_identifier_segment(run_id, label="run_id")
        return self.runs_dir / f"{safe_id}.json"

    def save_run_result(self, result: SandboxRunResult) -> Path:
        """Save a completed sandbox run result to disk."""
        target_path = self._run_path(result.run_id)
        write_json_atomic(target_path, result.model_dump())
        return target_path

    def get_run_result(self, run_id: str) -> Optional[SandboxRunResult]:
        """Retrieve a specific sandbox run result by ID."""
        data = read_json_file(self._run_path(run_id))
        if not isinstance(data, dict):
            return None
        try:
            return SandboxRunResult.model_validate(data)
        except Exception:
            return None

    def list_run_results(self, limit: int = 50) -> list[SandboxRunResult]:
        """List past sandbox runs ordered by modification time descending."""
        if not self.runs_dir.exists():
            return []

        json_files = sorted(self.runs_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        results: list[SandboxRunResult] = []
        for path in json_files[:limit]:
            data = read_json_file(path)
            if not isinstance(data, dict):
                continue
            try:
                results.append(SandboxRunResult.model_validate(data))
            except Exception:
                continue
        return results

    def delete_run_result(self, run_id: str) -> bool:
        """Delete an evidence record."""
        target_path = self._run_path(run_id)
        if target_path.exists():
            target_path.unlink()
            return True
        return False
