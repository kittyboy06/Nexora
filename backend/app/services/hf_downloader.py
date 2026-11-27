"""Quarantine-staged, SHA-256-verified Hugging Face GGUF downloader."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import hashlib
import json
import logging
from pathlib import Path
import re
import shutil
from typing import Any, Callable
from uuid import uuid4

from huggingface_hub import HfApi, hf_hub_download

from backend.app.core.config import Settings
from backend.app.core.exceptions import HuggingFaceDownloadException, PathTraversalException
from backend.app.models.local_models import (
    HuggingFaceFileEntry,
    HuggingFaceRepoFilesResponse,
    ModelDownloadJob,
    ModelDownloadStatus,
)
from backend.app.services.model_scanner import SHARD_PATTERN, infer_quantization, is_valid_gguf_file

logger = logging.getLogger("nexora.models.hf_downloader")

REPO_ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


class HuggingFaceDownloader:
    """Lists GGUF files on Hugging Face Hub and downloads them safely through quarantine."""

    def __init__(
        self,
        settings: Settings,
        models_dir_provider: Callable[[], Path] | None = None,
        token_provider: Callable[[], str | None] | None = None,
    ):
        self.settings = settings
        self._models_dir_provider = models_dir_provider or settings.get_models_dir
        self._token_provider = token_provider
        self._jobs: dict[str, ModelDownloadJob] = {}
        self._tasks: dict[str, asyncio.Task] = {}

    def _get_hf_token(self) -> str | None:
        if not self._token_provider:
            return None
        try:
            tok = self._token_provider()
            return tok.strip() if tok and tok.strip() else None
        except Exception:
            return None

    @staticmethod
    def validate_repo_id(repo_id: str) -> str:
        cleaned = repo_id.strip()
        if not REPO_ID_PATTERN.match(cleaned) or ".." in cleaned:
            raise HuggingFaceDownloadException(
                f"Invalid Hugging Face repository ID '{repo_id}'. Expected 'owner/repo'.",
                status_code=400,
            )
        return cleaned

    @staticmethod
    def validate_filename(filename: str) -> str:
        cleaned = filename.strip().replace("\\", "/")
        if not cleaned or cleaned.startswith("/") or ".." in Path(cleaned).parts:
            raise PathTraversalException(f"Invalid model filename '{filename}'.")
        if not cleaned.lower().endswith(".gguf"):
            raise HuggingFaceDownloadException(
                f"Only .gguf model files are supported (got '{filename}').",
                status_code=400,
            )
        return cleaned

    def _fetch_repo_files_sync(self, repo_id: str, revision: str) -> HuggingFaceRepoFilesResponse:
        token = self._get_hf_token()
        api = HfApi(token=token)
        try:
            info = api.repo_info(repo_id=repo_id, revision=revision, files_metadata=True)
        except Exception as exc:
            raise HuggingFaceDownloadException(
                f"Failed to query Hugging Face repository '{repo_id}': {exc}",
                details={"repo_id": repo_id, "revision": revision},
            ) from exc

        siblings = getattr(info, "siblings", None) or []
        gguf_entries: list[dict[str, Any]] = []
        for s in siblings:
            rfilename = getattr(s, "rfilename", "") or ""
            if not rfilename.lower().endswith(".gguf"):
                continue
            lfs = getattr(s, "lfs", None)
            size = getattr(lfs, "size", None) if lfs is not None else getattr(s, "size", None)
            sha256 = getattr(lfs, "sha256", None) if lfs is not None else None
            gguf_entries.append({
                "filename": rfilename,
                "size": int(size) if size is not None else None,
                "sha256": sha256,
            })

        # Group split-shard GGUF files under shard 1
        shard_groups: dict[tuple[str, str], list[tuple[int, dict[str, Any]]]] = {}
        results: list[HuggingFaceFileEntry] = []

        for entry in gguf_entries:
            fname = entry["filename"]
            p = Path(fname)
            m = SHARD_PATTERN.match(p.name)
            if m:
                key = (p.parent.as_posix(), m.group("base"))
                shard_groups.setdefault(key, []).append((int(m.group("part")), entry))
            else:
                results.append(
                    HuggingFaceFileEntry(
                        filename=fname,
                        size_bytes=entry["size"],
                        sha256=entry["sha256"],
                        quantization=infer_quantization(fname),
                        shard_files=[fname],
                    )
                )

        for (_parent, _base), parts in sorted(shard_groups.items()):
            parts.sort(key=lambda item: item[0])
            primary = parts[0][1]
            total_size = sum(e["size"] for _, e in parts if e["size"] is not None)
            all_shards = [e["filename"] for _, e in parts]
            results.append(
                HuggingFaceFileEntry(
                    filename=primary["filename"],
                    size_bytes=total_size if total_size > 0 else primary["size"],
                    sha256=primary["sha256"],
                    quantization=infer_quantization(primary["filename"]),
                    shard_files=all_shards,
                )
            )

        results.sort(key=lambda f: f.filename.casefold())
        return HuggingFaceRepoFilesResponse(repo_id=repo_id, revision=revision, files=results)

    async def list_repo_gguf_files(self, repo_id: str, revision: str = "main") -> HuggingFaceRepoFilesResponse:
        """List downloadable .gguf files (and shard groups) in a Hugging Face repo."""
        valid_repo = self.validate_repo_id(repo_id)
        return await asyncio.to_thread(self._fetch_repo_files_sync, valid_repo, revision.strip() or "main")

    def list_jobs(self) -> list[ModelDownloadJob]:
        jobs = list(self._jobs.values())
        jobs.sort(key=lambda j: j.created_at, reverse=True)
        return jobs

    def get_job(self, job_id: str) -> ModelDownloadJob | None:
        return self._jobs.get(job_id)

    async def start_download(self, repo_id: str, filename: str, revision: str = "main") -> ModelDownloadJob:
        """Start a background quarantine-staged download for a Hugging Face GGUF model."""
        valid_repo = self.validate_repo_id(repo_id)
        valid_file = self.validate_filename(filename)
        rev = revision.strip() or "main"

        repo_listing = await self.list_repo_gguf_files(valid_repo, rev)
        matched = next((f for f in repo_listing.files if f.filename == valid_file), None)
        if not matched:
            raise HuggingFaceDownloadException(
                f"File '{valid_file}' was not found in '{valid_repo}' (revision '{rev}').",
                status_code=404,
            )

        job_id = f"dl_{uuid4().hex[:10]}"
        job = ModelDownloadJob(
            job_id=job_id,
            repo_id=valid_repo,
            filename=valid_file,
            revision=rev,
            status=ModelDownloadStatus.QUEUED,
            total_bytes=matched.size_bytes,
        )
        self._jobs[job_id] = job
        task = asyncio.create_task(self._run_download_job(job, matched))
        self._tasks[job_id] = task
        return job

    async def cancel_download(self, job_id: str) -> ModelDownloadJob | None:
        job = self._jobs.get(job_id)
        if not job:
            return None
        task = self._tasks.get(job_id)
        if task and not task.done():
            task.cancel()
        if job.status not in (ModelDownloadStatus.READY, ModelDownloadStatus.FAILED):
            job.status = ModelDownloadStatus.CANCELLED
            job.updated_at = datetime.now(timezone.utc)
        return job

    async def _run_download_job(self, job: ModelDownloadJob, entry: HuggingFaceFileEntry) -> None:
        stage_dir = (self.settings.get_quarantine_data_dir() / "models" / job.job_id).resolve()
        stage_dir.mkdir(parents=True, exist_ok=True)
        token = self._get_hf_token()
        shard_files = entry.shard_files or [entry.filename]

        try:
            job.status = ModelDownloadStatus.DOWNLOADING
            job.updated_at = datetime.now(timezone.utc)

            # Query individual shard hashes for verification
            api = HfApi(token=token)
            repo_info = await asyncio.to_thread(
                api.repo_info, repo_id=job.repo_id, revision=job.revision, files_metadata=True
            )
            expected_hashes: dict[str, str] = {}
            for s in getattr(repo_info, "siblings", None) or []:
                rfilename = getattr(s, "rfilename", "")
                lfs = getattr(s, "lfs", None)
                if rfilename and lfs is not None and getattr(lfs, "sha256", None):
                    expected_hashes[rfilename] = lfs.sha256

            downloaded_paths: list[tuple[str, Path]] = []
            for idx, shard_name in enumerate(shard_files, start=1):
                self.validate_filename(shard_name)
                local_file = await asyncio.to_thread(
                    hf_hub_download,
                    repo_id=job.repo_id,
                    filename=shard_name,
                    revision=job.revision,
                    local_dir=str(stage_dir),
                    token=token,
                )
                p = Path(local_file).resolve()
                if not p.is_relative_to(stage_dir):
                    raise PathTraversalException("Downloaded artifact escaped quarantine directory.")
                downloaded_paths.append((shard_name, p))
                job.bytes_downloaded += p.stat().st_size
                if job.total_bytes and job.total_bytes > 0:
                    job.progress_percent = min(95.0, round((job.bytes_downloaded / job.total_bytes) * 100.0, 1))
                else:
                    job.progress_percent = round((idx / len(shard_files)) * 95.0, 1)
                job.updated_at = datetime.now(timezone.utc)

            # Verify GGUF header & SHA-256 before leaving quarantine
            job.status = ModelDownloadStatus.VERIFYING
            job.updated_at = datetime.now(timezone.utc)

            primary_sha256: str | None = None
            for shard_name, p in downloaded_paths:
                if not is_valid_gguf_file(p):
                    raise HuggingFaceDownloadException(f"Downloaded file '{shard_name}' is not a valid GGUF binary.")
                actual_hash = await asyncio.to_thread(_sha256_file, p)
                expected_hash = expected_hashes.get(shard_name)
                if expected_hash and actual_hash.lower() != expected_hash.lower():
                    raise HuggingFaceDownloadException(
                        f"SHA-256 verification failed for '{shard_name}' (expected {expected_hash[:12]}..., got {actual_hash[:12]}...)."
                    )
                if shard_name == entry.filename:
                    primary_sha256 = actual_hash

            # Promote verified artifact(s) atomically into MODELS_DIR/<owner>--<repo>/
            models_root = self._models_dir_provider().resolve()
            models_root.mkdir(parents=True, exist_ok=True)
            repo_slug = job.repo_id.replace("/", "--")
            target_repo_dir = (models_root / repo_slug).resolve()
            if not target_repo_dir.is_relative_to(models_root):
                raise PathTraversalException("Target repository directory escapes models root.")
            target_repo_dir.mkdir(parents=True, exist_ok=True)

            primary_target: Path | None = None
            for shard_name, src_path in downloaded_paths:
                dest_path = (target_repo_dir / Path(shard_name).name).resolve()
                if not dest_path.is_relative_to(target_repo_dir):
                    raise PathTraversalException("Destination model path escapes target directory.")
                tmp_dest = dest_path.with_suffix(".gguf.tmp")
                shutil.move(str(src_path), str(tmp_dest))
                tmp_dest.replace(dest_path)
                if shard_name == entry.filename:
                    primary_target = dest_path

            if primary_target is not None:
                meta = {
                    "repo_id": job.repo_id,
                    "revision": job.revision,
                    "filename": entry.filename,
                    "sha256": primary_sha256,
                    "quantization": entry.quantization,
                    "downloaded_at": datetime.now(timezone.utc).isoformat(),
                }
                meta_path = primary_target.with_name(f"{primary_target.name}.meta.json")
                meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
                job.model_name = primary_target.relative_to(models_root).as_posix()

            job.progress_percent = 100.0
            job.status = ModelDownloadStatus.READY
            job.updated_at = datetime.now(timezone.utc)
            logger.info("Promoted verified Hugging Face GGUF '%s' -> '%s'", job.repo_id, job.model_name)

        except asyncio.CancelledError:
            job.status = ModelDownloadStatus.CANCELLED
            job.error_message = "Cancelled by operator"
            job.updated_at = datetime.now(timezone.utc)
            logger.info("Cancelled Hugging Face download job %s", job.job_id)
        except Exception as exc:
            job.status = ModelDownloadStatus.FAILED
            job.error_message = str(exc)
            job.updated_at = datetime.now(timezone.utc)
            logger.warning("Hugging Face download job %s failed: %s", job.job_id, exc)
        finally:
            shutil.rmtree(stage_dir, ignore_errors=True)
            self._tasks.pop(job.job_id, None)
