"""Research Evidence Store for Immutable Provenance Records."""

from datetime import datetime, timezone
import logging
from pathlib import Path
from typing import Optional
import uuid

from backend.app.core.json_utils import read_json_file, write_json_atomic
from backend.app.core.paths import sanitize_identifier_segment
from backend.app.research.models import FetchResult, ResearchEvidence

logger = logging.getLogger(__name__)


class ResearchEvidenceStore:
    """Persists and retrieves structured research evidence artifacts partitioned by task_id."""

    def __init__(self, base_dir: Optional[Path] = None):
        self.base_dir = base_dir or (Path("data") / "research")
        self.base_dir.mkdir(parents=True, exist_ok=True)

    def _task_dir(self, task_id: str, *, create: bool = True) -> Path:
        safe_task = sanitize_identifier_segment(task_id, label="task_id")
        path = self.base_dir / safe_task
        if create:
            path.mkdir(parents=True, exist_ok=True)
        return path

    def record_evidence(self, task_id: str, fetch_result: FetchResult) -> ResearchEvidence:
        """Create and persist an immutable evidence record from a FetchResult."""
        safe_task = sanitize_identifier_segment(task_id, label="task_id")
        evidence_id = f"ev_{uuid.uuid4().hex[:12]}"
        now_iso = datetime.now(timezone.utc).isoformat()

        snippet = fetch_result.content[:500]
        if len(fetch_result.content) > 500:
            snippet += "..."

        evidence = ResearchEvidence(
            evidence_id=evidence_id,
            task_id=safe_task,
            url=fetch_result.url,
            title=fetch_result.title,
            timestamp=now_iso,
            content_snippet=snippet,
            content_hash=fetch_result.content_hash,
            citations=fetch_result.citations,
            engine=fetch_result.engine,
            screenshot_path=fetch_result.screenshot_path,
        )

        dest_file = self._task_dir(safe_task, create=True) / f"{evidence_id}.json"
        write_json_atomic(dest_file, evidence.model_dump())
        logger.info("Recorded research evidence '%s' for task '%s' (source: %s)", evidence_id, safe_task, fetch_result.url)
        return evidence

    def list_evidence(self, task_id: str) -> list[ResearchEvidence]:
        """List all recorded research evidence artifacts for a given task."""
        tdir = self._task_dir(task_id, create=False)
        if not tdir.exists():
            return []

        results: list[ResearchEvidence] = []
        for path in tdir.glob("ev_*.json"):
            data = read_json_file(path)
            if not isinstance(data, dict):
                continue
            try:
                results.append(ResearchEvidence.model_validate(data))
            except Exception as exc:
                logger.warning("Failed to load evidence file '%s': %s", path, exc)

        results.sort(key=lambda r: r.timestamp, reverse=True)
        return results

    def get_evidence(self, task_id: str, evidence_id: str) -> Optional[ResearchEvidence]:
        """Load a specific evidence record."""
        tdir = self._task_dir(task_id, create=False)
        safe_evidence = sanitize_identifier_segment(evidence_id, label="evidence_id")
        data = read_json_file(tdir / f"{safe_evidence}.json")
        if not isinstance(data, dict):
            return None
        try:
            return ResearchEvidence.model_validate(data)
        except Exception:
            return None
