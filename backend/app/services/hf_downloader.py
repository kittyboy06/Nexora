"""Quarantine-staged, SHA-256-verified Hugging Face GGUF downloader."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import inspect
import json
import logging
import os
from pathlib import Path
import queue
import re
import shutil
import threading
import time
from typing import Any, Callable
from uuid import uuid4

# Enable high-performance multi-connection Xet transfers before huggingface_hub initializes XetSession.
os.environ.setdefault("HF_XET_HIGH_PERFORMANCE", "1")

from huggingface_hub import HfApi, get_hf_file_metadata, hf_hub_download, hf_hub_url
import huggingface_hub.constants as hf_constants
import httpx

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
PARALLEL_HTTP_THRESHOLD_BYTES = 16 * 1024 * 1024  # 16 MB
PARALLEL_HTTP_CHUNK_SIZE = 4 * 1024 * 1024  # 4 MB per range chunk
PARALLEL_HTTP_MAX_WORKERS = 12
STREAM_WRITE_BUFFER_BYTES = 512 * 1024


class _DownloadCancelledError(Exception):
    """Raised internally when an active download job is cancelled."""


def _ensure_high_performance_hf() -> None:
    os.environ["HF_XET_HIGH_PERFORMANCE"] = "1"
    hf_constants.HF_XET_HIGH_PERFORMANCE = True


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(4 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _make_progress_tqdm_class(
    on_progress: Callable[[int, int | None], None],
    cancel_event: threading.Event,
) -> type:
    """Build a tqdm-compatible progress class tracking both disk and Xet network transfer bytes."""

    class _JobProgressTqdm:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            initial = int(kwargs.get("initial") or 0)
            total = kwargs.get("total")
            self.n = initial
            self._transfer_n = initial
            self.total = int(total) if total is not None else None
            self.disable = bool(kwargs.get("disable", False))
            on_progress(max(self.n, self._transfer_n), self.total)

        def update(self, n: int | float = 1) -> None:
            if cancel_event.is_set():
                raise _DownloadCancelledError("Cancelled by operator")
            self.n = max(0, int(self.n + n))
            on_progress(max(self.n, self._transfer_n), self.total)

        def update_transfer(self, n: int | float = 1) -> None:
            if cancel_event.is_set():
                raise _DownloadCancelledError("Cancelled by operator")
            self._transfer_n = max(0, int(self._transfer_n + n))
            on_progress(max(self.n, self._transfer_n), self.total)

        def set_postfix_str(self, s: str = "", refresh: bool = True) -> None:
            pass

        def set_transfer_postfix_str(self, s: str = "", refresh: bool = True) -> None:
            pass

        def refresh(self, *args: Any, **kwargs: Any) -> None:
            pass

        def close(self) -> None:
            pass

        def __enter__(self) -> "_JobProgressTqdm":
            return self

        def __exit__(self, *args: Any) -> None:
            self.close()

    return _JobProgressTqdm


def _try_parallel_http_download(
    url: str,
    dest_path: Path,
    headers: dict[str, str],
    on_progress: Callable[[int, int | None], None],
    cancel_event: threading.Event,
    expected_size: int | None = None,
    max_workers: int = PARALLEL_HTTP_MAX_WORKERS,
    chunk_size: int = PARALLEL_HTTP_CHUNK_SIZE,
) -> Path | None:
    """Download a large file at maximum speed via concurrent HTTP Range requests.

    Returns the completed ``dest_path``, or ``None`` if the upstream server does not
    advertise ``Accept-Ranges: bytes`` with a known content length.
    """
    if cancel_event.is_set():
        raise _DownloadCancelledError("Cancelled by operator")

    limits = httpx.Limits(
        max_connections=max(max_workers + 4, 16),
        max_keepalive_connections=max(max_workers + 2, 12),
    )
    timeout = httpx.Timeout(connect=15.0, read=60.0, write=30.0, pool=30.0)

    with httpx.Client(headers=headers, follow_redirects=True, timeout=timeout, limits=limits) as client:
        head = client.head(url)
        head.raise_for_status()
        final_url = str(head.url)
        accept_ranges = (head.headers.get("Accept-Ranges") or "").lower()
        cl_header = head.headers.get("Content-Length")
        total_size = int(cl_header) if cl_header and cl_header.isdigit() else expected_size

        if "bytes" not in accept_ranges or not total_size or total_size < chunk_size:
            return None

        dest_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = dest_path.with_name(f"{dest_path.name}.part")

        # Pre-allocate the file cleanly so workers write disjoint byte offsets in parallel.
        with tmp_path.open("wb") as prealloc:
            prealloc.seek(total_size - 1)
            prealloc.write(b"\0")

        ranges: queue.Queue[tuple[int, int]] = queue.Queue()
        for start in range(0, total_size, chunk_size):
            end = min(start + chunk_size - 1, total_size - 1)
            ranges.put((start, end))

        downloaded_lock = threading.Lock()
        bytes_written = 0

        def _add_progress(delta: int) -> None:
            nonlocal bytes_written
            with downloaded_lock:
                bytes_written += delta
                snap = bytes_written
            on_progress(snap, total_size)

        def _worker() -> None:
            with tmp_path.open("r+b") as fh:
                while True:
                    if cancel_event.is_set():
                        raise _DownloadCancelledError("Cancelled by operator")
                    try:
                        start, end = ranges.get_nowait()
                    except queue.Empty:
                        return

                    expected_slice = end - start + 1
                    for attempt in range(4):
                        if cancel_event.is_set():
                            raise _DownloadCancelledError("Cancelled by operator")
                        slice_offset = 0
                        try:
                            fh.seek(start)
                            range_headers = {"Range": f"bytes={start}-{end}"}
                            with client.stream("GET", final_url, headers=range_headers) as resp:
                                if resp.status_code not in (200, 206):
                                    resp.raise_for_status()
                                for data in resp.iter_bytes(chunk_size=STREAM_WRITE_BUFFER_BYTES):
                                    if cancel_event.is_set():
                                        raise _DownloadCancelledError("Cancelled by operator")
                                    if not data:
                                        continue
                                    # Guard against non-206 servers ignoring Range headers
                                    if resp.status_code == 200 and expected_slice < total_size:
                                        raise RuntimeError("Upstream ignored Range header on range worker")
                                    fh.write(data)
                                    chunk_len = len(data)
                                    slice_offset += chunk_len
                                    _add_progress(chunk_len)
                            if slice_offset != expected_slice:
                                raise IOError(f"Short range read: {slice_offset}/{expected_slice}")
                            break
                        except _DownloadCancelledError:
                            raise
                        except Exception:
                            if slice_offset > 0:
                                _add_progress(-slice_offset)
                            if attempt >= 3:
                                raise
                            time.sleep(0.4 * (attempt + 1))

        worker_count = min(max_workers, max(1, (total_size + chunk_size - 1) // chunk_size))
        try:
            with ThreadPoolExecutor(max_workers=worker_count) as pool:
                futures = [pool.submit(_worker) for _ in range(worker_count)]
                for fut in futures:
                    fut.result()
            tmp_path.replace(dest_path)
            return dest_path
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise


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
        self._cancel_events: dict[str, threading.Event] = {}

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
        cancel_event = threading.Event()
        self._cancel_events[job_id] = cancel_event
        task = asyncio.create_task(self._run_download_job(job, matched, cancel_event))
        self._tasks[job_id] = task
        return job

    async def cancel_download(self, job_id: str) -> ModelDownloadJob | None:
        job = self._jobs.get(job_id)
        if not job:
            return None
        cancel_event = self._cancel_events.get(job_id)
        if cancel_event is not None:
            cancel_event.set()
        task = self._tasks.get(job_id)
        if task and not task.done():
            task.cancel()
        if job.status not in (ModelDownloadStatus.READY, ModelDownloadStatus.FAILED):
            job.status = ModelDownloadStatus.CANCELLED
            job.speed_bps = 0.0
            job.updated_at = datetime.now(timezone.utc)
        return job

    def _download_shard_sync(
        self,
        repo_id: str,
        shard_name: str,
        revision: str,
        stage_dir: Path,
        token: str | None,
        on_shard_bytes: Callable[[int, int | None], None],
        cancel_event: threading.Event,
    ) -> str:
        """Download a single GGUF shard at maximum available throughput with live byte callbacks."""
        if cancel_event.is_set():
            raise _DownloadCancelledError("Cancelled by operator")

        _ensure_high_performance_hf()
        download_fn = hf_hub_download
        try:
            sig = inspect.signature(download_fn)
            supports_tqdm = "tqdm_class" in sig.parameters
        except (TypeError, ValueError):
            supports_tqdm = False

        is_real_hf = (
            supports_tqdm
            and getattr(download_fn, "__module__", "").startswith("huggingface_hub")
        )

        # For large HTTP-only (non-Xet) artifacts, accelerate via multi-connection range requests.
        if is_real_hf:
            try:
                file_url = hf_hub_url(repo_id=repo_id, filename=shard_name, revision=revision)
                meta = get_hf_file_metadata(file_url, token=token)
                if (
                    meta.xet_file_data is None
                    and (meta.size or 0) >= PARALLEL_HTTP_THRESHOLD_BYTES
                ):
                    target_path = (stage_dir / shard_name).resolve()
                    if not target_path.is_relative_to(stage_dir):
                        raise PathTraversalException("Downloaded artifact escaped quarantine directory.")
                    auth_headers = {"Authorization": f"Bearer {token}"} if token else {}
                    parallel_result = _try_parallel_http_download(
                        url=meta.location or file_url,
                        dest_path=target_path,
                        headers=auth_headers,
                        on_progress=on_shard_bytes,
                        cancel_event=cancel_event,
                        expected_size=meta.size,
                    )
                    if parallel_result is not None:
                        return str(parallel_result)
            except _DownloadCancelledError:
                raise
            except PathTraversalException:
                raise
            except Exception as exc:
                logger.debug(
                    "Parallel HTTP range probe unavailable for %s/%s (%s); using hf_hub_download.",
                    repo_id,
                    shard_name,
                    exc,
                )

        if supports_tqdm:
            progress_tqdm = _make_progress_tqdm_class(on_shard_bytes, cancel_event)
            return download_fn(
                repo_id=repo_id,
                filename=shard_name,
                revision=revision,
                local_dir=str(stage_dir),
                token=token,
                tqdm_class=progress_tqdm,
            )

        return download_fn(
            repo_id=repo_id,
            filename=shard_name,
            revision=revision,
            local_dir=str(stage_dir),
            token=token,
        )

    async def _run_download_job(
        self,
        job: ModelDownloadJob,
        entry: HuggingFaceFileEntry,
        cancel_event: threading.Event,
    ) -> None:
        stage_dir = (self.settings.get_quarantine_data_dir() / "models" / job.job_id).resolve()
        stage_dir.mkdir(parents=True, exist_ok=True)
        token = self._get_hf_token()
        shard_files = entry.shard_files or [entry.filename]
        prior_shards_bytes = 0
        speed_lock = threading.Lock()
        last_sample_time = time.monotonic()
        last_sample_bytes = 0
        ema_speed = 0.0

        def _update_live_progress(shard_bytes: int, shard_total: int | None, shard_index: int) -> None:
            nonlocal last_sample_time, last_sample_bytes, ema_speed
            with speed_lock:
                total_downloaded = max(0, prior_shards_bytes + shard_bytes)
                now = time.monotonic()
                dt = now - last_sample_time
                if dt >= 0.25 and total_downloaded >= last_sample_bytes:
                    inst_speed = (total_downloaded - last_sample_bytes) / dt
                    ema_speed = inst_speed if ema_speed <= 0 else (0.35 * inst_speed + 0.65 * ema_speed)
                    last_sample_time = now
                    last_sample_bytes = total_downloaded
                job.bytes_downloaded = total_downloaded
                if job.total_bytes and job.total_bytes > 0:
                    pct = (total_downloaded / job.total_bytes) * 92.0
                    job.progress_percent = min(92.0, round(pct, 1))
                elif shard_total and shard_total > 0:
                    shard_frac = min(1.0, shard_bytes / shard_total)
                    pct = ((shard_index - 1 + shard_frac) / len(shard_files)) * 92.0
                    job.progress_percent = min(92.0, round(pct, 1))
                job.speed_bps = round(ema_speed, 1)
                job.updated_at = datetime.now(timezone.utc)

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
                if cancel_event.is_set():
                    raise _DownloadCancelledError("Cancelled by operator")
                self.validate_filename(shard_name)
                local_file = await asyncio.to_thread(
                    self._download_shard_sync,
                    job.repo_id,
                    shard_name,
                    job.revision,
                    stage_dir,
                    token,
                    lambda sb, st, si=idx: _update_live_progress(sb, st, si),
                    cancel_event,
                )
                p = Path(local_file).resolve()
                if not p.is_relative_to(stage_dir):
                    raise PathTraversalException("Downloaded artifact escaped quarantine directory.")
                downloaded_paths.append((shard_name, p))
                prior_shards_bytes += p.stat().st_size
                with speed_lock:
                    job.bytes_downloaded = prior_shards_bytes
                    if job.total_bytes and job.total_bytes > 0:
                        job.progress_percent = min(92.0, round((job.bytes_downloaded / job.total_bytes) * 92.0, 1))
                    else:
                        job.progress_percent = round((idx / len(shard_files)) * 92.0, 1)
                    job.updated_at = datetime.now(timezone.utc)

            # Verify GGUF header & SHA-256 before leaving quarantine
            job.status = ModelDownloadStatus.VERIFYING
            job.speed_bps = 0.0
            job.progress_percent = max(job.progress_percent, 93.0)
            job.updated_at = datetime.now(timezone.utc)

            primary_sha256: str | None = None
            for idx, (shard_name, p) in enumerate(downloaded_paths, start=1):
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
                job.progress_percent = min(97.0, round(93.0 + (idx / len(downloaded_paths)) * 4.0, 1))
                job.updated_at = datetime.now(timezone.utc)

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
                await asyncio.to_thread(shutil.move, str(src_path), str(tmp_dest))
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
            job.speed_bps = 0.0
            job.status = ModelDownloadStatus.READY
            job.updated_at = datetime.now(timezone.utc)
            logger.info("Promoted verified Hugging Face GGUF '%s' -> '%s'", job.repo_id, job.model_name)

        except (asyncio.CancelledError, _DownloadCancelledError):
            job.status = ModelDownloadStatus.CANCELLED
            job.speed_bps = 0.0
            job.error_message = "Cancelled by operator"
            job.updated_at = datetime.now(timezone.utc)
            logger.info("Cancelled Hugging Face download job %s", job.job_id)
        except Exception as exc:
            job.status = ModelDownloadStatus.FAILED
            job.speed_bps = 0.0
            job.error_message = str(exc)
            job.updated_at = datetime.now(timezone.utc)
            logger.warning("Hugging Face download job %s failed: %s", job.job_id, exc)
        finally:
            await asyncio.to_thread(shutil.rmtree, stage_dir, True)
            self._tasks.pop(job.job_id, None)
            self._cancel_events.pop(job.job_id, None)
