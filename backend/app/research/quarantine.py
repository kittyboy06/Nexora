"""Quarantine Download Manager for Isolated File Handling."""

from datetime import datetime, timezone
import hashlib
import logging
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

import httpx

from backend.app.core.http_client import DEFAULT_WEB_HEADERS, safe_ssrf_fetch_stream
from backend.app.core.json_utils import read_json_file, write_json_atomic
from backend.app.core.paths import sanitize_identifier_segment
from backend.app.research.models import QuarantineItem
from backend.app.research.policy import DomainPolicy, SsrfSecurityError, validate_url_against_ssrf
from backend.app.research.sanitizer import sanitize_quarantine_filename

logger = logging.getLogger(__name__)


class QuarantineManager:
    """Manages secure, isolated file downloads into data/quarantine/<task_id>/."""

    def __init__(self, base_dir: Optional[Path] = None):
        self.base_dir = base_dir or (Path("data") / "quarantine")
        self.base_dir.mkdir(parents=True, exist_ok=True)

    def _task_dir(self, task_id: str, *, create: bool = True) -> Path:
        safe_task = sanitize_identifier_segment(task_id, label="task_id")
        path = self.base_dir / safe_task
        if create:
            path.mkdir(parents=True, exist_ok=True)
        return path

    def _manifest_file(self, task_id: str, *, create: bool = True) -> Path:
        return self._task_dir(task_id, create=create) / "manifest.json"

    def _load_manifest(self, task_id: str) -> list[dict]:
        data = read_json_file(self._manifest_file(task_id, create=False), default=[])
        return data if isinstance(data, list) else []

    def _save_manifest(self, task_id: str, items: list[dict]) -> None:
        write_json_atomic(self._manifest_file(task_id, create=True), items)

    async def download_file(
        self,
        task_id: str,
        url: str,
        filename: Optional[str] = None,
        policy: Optional[DomainPolicy] = None,
    ) -> QuarantineItem:
        """Download remote asset into task quarantine directory with SHA-256 and size verification."""
        pol = policy or DomainPolicy()
        validated_url = validate_url_against_ssrf(url, pol)
        safe_task = sanitize_identifier_segment(task_id, label="task_id")

        guessed_name = (
            filename.strip()
            if filename and filename.strip()
            else (Path(urlparse(validated_url).path).name or "download.bin")
        )
        safe_name = sanitize_quarantine_filename(guessed_name)
        dest_path = self._task_dir(safe_task) / safe_name

        hasher = hashlib.sha256()
        total_bytes = 0
        try:
            with open(dest_path, "wb") as handle:
                def _write_chunk(chunk: bytes) -> None:
                    nonlocal total_bytes
                    total_bytes += len(chunk)
                    hasher.update(chunk)
                    handle.write(chunk)

                stream_res = await safe_ssrf_fetch_stream(
                    validated_url,
                    policy=pol,
                    validate_fn=validate_url_against_ssrf,
                    security_exc_cls=SsrfSecurityError,
                    headers=DEFAULT_WEB_HEADERS,
                    async_client_cls=httpx.AsyncClient,
                    require_ok_status=True,
                    chunk_sink=_write_chunk,
                    size_error_prefix="Downloaded file exceeded maximum size",
                )
        except Exception:
            dest_path.unlink(missing_ok=True)
            raise

        content_type = stream_res.headers.get("content-type", "application/octet-stream")
        sha256_hash = hasher.hexdigest()
        item = QuarantineItem(
            task_id=safe_task,
            filename=safe_name,
            original_url=stream_res.final_url,
            file_size=total_bytes,
            content_type=content_type,
            sha256_hash=sha256_hash,
            quarantine_path=str(dest_path),
            downloaded_at=datetime.now(timezone.utc).isoformat(),
        )

        manifest = [m for m in self._load_manifest(safe_task) if m.get("filename") != safe_name]
        manifest.append(item.model_dump())
        self._save_manifest(safe_task, manifest)

        logger.info(
            "Quarantined download '%s' for task '%s' (%d bytes, sha256=%s)",
            safe_name,
            safe_task,
            total_bytes,
            sha256_hash[:12],
        )
        return item

    def list_quarantined_files(self, task_id: str) -> list[QuarantineItem]:
        """List all quarantined files for a given task."""
        items: list[QuarantineItem] = []
        for entry in self._load_manifest(task_id):
            try:
                items.append(QuarantineItem.model_validate(entry))
            except Exception as exc:
                logger.warning("Failed parsing quarantine manifest entry: %s", exc)
        return items

    def delete_quarantined_file(self, task_id: str, filename: str) -> bool:
        """Remove a quarantined file and update manifest."""
        safe_name = sanitize_quarantine_filename(filename)
        dest = self._task_dir(task_id, create=False) / safe_name
        dest.unlink(missing_ok=True)

        manifest = self._load_manifest(task_id)
        updated = [m for m in manifest if m.get("filename") != safe_name]
        self._save_manifest(task_id, updated)
        return True
