"""HTTP range-request transfer helpers and progress tracking for Hugging Face downloads."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
import logging
import os
from pathlib import Path
import queue
import threading
import time
from typing import Any, Callable

# Enable high-performance multi-connection Xet transfers before huggingface_hub initializes XetSession.
os.environ.setdefault("HF_XET_HIGH_PERFORMANCE", "1")

import huggingface_hub.constants as hf_constants
import httpx

logger = logging.getLogger("nexora.models.hf_transport")

PARALLEL_HTTP_THRESHOLD_BYTES = 16 * 1024 * 1024  # 16 MB
PARALLEL_HTTP_CHUNK_SIZE = 4 * 1024 * 1024  # 4 MB per range chunk
PARALLEL_HTTP_MAX_WORKERS = 12
STREAM_WRITE_BUFFER_BYTES = 512 * 1024


class DownloadCancelledError(Exception):
    """Raised internally when an active download job is cancelled."""


def ensure_high_performance_hf() -> None:
    os.environ["HF_XET_HIGH_PERFORMANCE"] = "1"
    hf_constants.HF_XET_HIGH_PERFORMANCE = True


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(4 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def make_progress_tqdm_class(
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
                raise DownloadCancelledError("Cancelled by operator")
            self.n = max(0, int(self.n + n))
            on_progress(max(self.n, self._transfer_n), self.total)

        def update_transfer(self, n: int | float = 1) -> None:
            if cancel_event.is_set():
                raise DownloadCancelledError("Cancelled by operator")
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


def try_parallel_http_download(
    url: str,
    dest_path: Path,
    headers: dict[str, str],
    on_progress: Callable[[int, int | None], None],
    cancel_event: threading.Event,
    expected_size: int | None = None,
    max_workers: int = PARALLEL_HTTP_MAX_WORKERS,
    chunk_size: int = PARALLEL_HTTP_CHUNK_SIZE,
) -> Path | None:
    """Download a large file via concurrent HTTP Range requests.

    Returns ``dest_path``, or ``None`` if the upstream server does not
    advertise ``Accept-Ranges: bytes`` with a known content length.
    """
    if cancel_event.is_set():
        raise DownloadCancelledError("Cancelled by operator")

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
                        raise DownloadCancelledError("Cancelled by operator")
                    try:
                        start, end = ranges.get_nowait()
                    except queue.Empty:
                        return

                    expected_slice = end - start + 1
                    for attempt in range(4):
                        if cancel_event.is_set():
                            raise DownloadCancelledError("Cancelled by operator")
                        slice_offset = 0
                        try:
                            fh.seek(start)
                            range_headers = {"Range": f"bytes={start}-{end}"}
                            with client.stream("GET", final_url, headers=range_headers) as resp:
                                if resp.status_code not in (200, 206):
                                    resp.raise_for_status()
                                for data in resp.iter_bytes(chunk_size=STREAM_WRITE_BUFFER_BYTES):
                                    if cancel_event.is_set():
                                        raise DownloadCancelledError("Cancelled by operator")
                                    if not data:
                                        continue
                                    if resp.status_code == 200 and expected_slice < total_size:
                                        raise RuntimeError("Upstream ignored Range header on range worker")
                                    fh.write(data)
                                    chunk_len = len(data)
                                    slice_offset += chunk_len
                                    _add_progress(chunk_len)
                            if slice_offset != expected_slice:
                                raise IOError(f"Short range read: {slice_offset}/{expected_slice}")
                            break
                        except DownloadCancelledError:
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
