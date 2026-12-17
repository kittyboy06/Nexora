"""Unit tests for quarantine-staged, SHA-256-verified Hugging Face GGUF downloads."""

import asyncio
import hashlib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from backend.app.core.config import Settings
from backend.app.core.exceptions import HuggingFaceDownloadException, PathTraversalException
from backend.app.models.local_models import ModelDownloadStatus
from backend.app.services.hf_downloader import HuggingFaceDownloader


@pytest.mark.asyncio
async def test_hf_list_files_groups_shards_and_validates_repo(tmp_path: Path):
    settings = Settings(MODELS_DIR=str(tmp_path / "models"), QUARANTINE_DATA_DIR=str(tmp_path / "quarantine"))
    downloader = HuggingFaceDownloader(settings=settings)

    with pytest.raises(HuggingFaceDownloadException):
        await downloader.list_repo_gguf_files("invalid-repo-format")

    with pytest.raises(PathTraversalException):
        downloader.validate_filename("../../evil.gguf")

    fake_info = SimpleNamespace(
        siblings=[
            SimpleNamespace(rfilename="README.md", lfs=None, size=100),
            SimpleNamespace(rfilename="model-Q4_K_M.gguf", lfs=SimpleNamespace(size=1000, sha256="aaa"), size=1000),
            SimpleNamespace(rfilename="big-Q8_0-00001-of-00002.gguf", lfs=SimpleNamespace(size=500, sha256="bbb"), size=500),
            SimpleNamespace(rfilename="big-Q8_0-00002-of-00002.gguf", lfs=SimpleNamespace(size=600, sha256="ccc"), size=600),
        ]
    )

    with patch("backend.app.services.hf_downloader.HfApi") as mock_api_cls:
        mock_api_cls.return_value.repo_info.return_value = fake_info
        resp = await downloader.list_repo_gguf_files("Qwen/Test-GGUF")

    assert len(resp.files) == 2
    shard_entry = next(f for f in resp.files if f.filename.startswith("big-"))
    assert shard_entry.size_bytes == 1100
    assert len(shard_entry.shard_files) == 2


@pytest.mark.asyncio
async def test_hf_download_quarantine_sha256_verification_and_promotion(tmp_path: Path):
    models_dir = tmp_path / "models"
    quarantine_dir = tmp_path / "quarantine"
    settings = Settings(MODELS_DIR=str(models_dir), QUARANTINE_DATA_DIR=str(quarantine_dir))
    downloader = HuggingFaceDownloader(settings=settings, token_provider=lambda: "hf_secret_token")

    gguf_bytes = b"GGUF" + b"\x03\x00\x00\x00" + b"weights_payload_1234"
    expected_sha = hashlib.sha256(gguf_bytes).hexdigest()

    fake_info = SimpleNamespace(
        siblings=[
            SimpleNamespace(
                rfilename="tiny-q4_k_m.gguf",
                lfs=SimpleNamespace(size=len(gguf_bytes), sha256=expected_sha),
                size=len(gguf_bytes),
            )
        ]
    )

    def fake_download(repo_id, filename, revision, local_dir, token):
        assert token == "hf_secret_token"
        out = Path(local_dir) / filename
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(gguf_bytes)
        return str(out)

    with patch("backend.app.services.hf_downloader.HfApi") as mock_api_cls, \
         patch("backend.app.services.hf_downloader.hf_hub_download", side_effect=fake_download):
        mock_api_cls.return_value.repo_info.return_value = fake_info
        job = await downloader.start_download("Qwen/Tiny-GGUF", "tiny-q4_k_m.gguf")

        for _ in range(30):
            await asyncio.sleep(0.05)
            current = downloader.get_job(job.job_id)
            if current and current.status in (ModelDownloadStatus.READY, ModelDownloadStatus.FAILED):
                break

    final_job = downloader.get_job(job.job_id)
    assert final_job is not None
    assert final_job.status == ModelDownloadStatus.READY
    assert final_job.model_name == "Qwen--Tiny-GGUF/tiny-q4_k_m.gguf"
    assert (models_dir / "Qwen--Tiny-GGUF" / "tiny-q4_k_m.gguf").exists()
    assert (models_dir / "Qwen--Tiny-GGUF" / "tiny-q4_k_m.gguf.meta.json").exists()
    # Quarantine folder cleaned up after promotion
    assert not (quarantine_dir / "models" / job.job_id).exists()


@pytest.mark.asyncio
async def test_hf_download_rejects_sha256_mismatch(tmp_path: Path):
    models_dir = tmp_path / "models"
    quarantine_dir = tmp_path / "quarantine"
    settings = Settings(MODELS_DIR=str(models_dir), QUARANTINE_DATA_DIR=str(quarantine_dir))
    downloader = HuggingFaceDownloader(settings=settings)

    gguf_bytes = b"GGUF" + b"\x03\x00\x00\x00" + b"tampered"
    fake_info = SimpleNamespace(
        siblings=[
            SimpleNamespace(
                rfilename="bad-q4_k_m.gguf",
                lfs=SimpleNamespace(size=len(gguf_bytes), sha256="0" * 64),
                size=len(gguf_bytes),
            )
        ]
    )

    def fake_download(repo_id, filename, revision, local_dir, token):
        out = Path(local_dir) / filename
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(gguf_bytes)
        return str(out)

    with patch("backend.app.services.hf_downloader.HfApi") as mock_api_cls, \
         patch("backend.app.services.hf_downloader.hf_hub_download", side_effect=fake_download):
        mock_api_cls.return_value.repo_info.return_value = fake_info
        job = await downloader.start_download("Qwen/Bad-GGUF", "bad-q4_k_m.gguf")

        for _ in range(30):
            await asyncio.sleep(0.05)
            current = downloader.get_job(job.job_id)
            if current and current.status in (ModelDownloadStatus.READY, ModelDownloadStatus.FAILED):
                break

    final_job = downloader.get_job(job.job_id)
    assert final_job is not None
    assert final_job.status == ModelDownloadStatus.FAILED
    assert "SHA-256 verification failed" in (final_job.error_message or "")
    assert not (models_dir / "Qwen--Bad-GGUF" / "bad-q4_k_m.gguf").exists()
    assert not (quarantine_dir / "models" / job.job_id).exists()


def test_parallel_http_range_download_reassembles_bytes_and_reports_progress(tmp_path: Path):
    import http.server
    import threading
    from backend.app.services.hf_downloader import _try_parallel_http_download

    payload = b"GGUF" + bytes((i % 251 for i in range(128 * 1024)))
    range_requests = []

    class RangeHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_HEAD(self):
            self.send_response(200)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()

        def do_GET(self):
            rng = self.headers.get("Range")
            if rng and rng.startswith("bytes="):
                range_requests.append(rng)
                s_str, e_str = rng[len("bytes="):].split("-")
                s, e = int(s_str), int(e_str)
                part = payload[s : e + 1]
                self.send_response(206)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(len(part)))
                self.send_header("Content-Range", f"bytes {s}-{e}/{len(payload)}")
                self.end_headers()
                self.wfile.write(part)
            else:
                self.send_response(200)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), RangeHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    seen_progress: list[tuple[int, int | None]] = []
    dest = tmp_path / "parallel.gguf"
    try:
        out = _try_parallel_http_download(
            url=f"http://127.0.0.1:{port}/model.gguf",
            dest_path=dest,
            headers={},
            on_progress=lambda b, t: seen_progress.append((b, t)),
            cancel_event=threading.Event(),
            expected_size=len(payload),
            max_workers=4,
            chunk_size=32 * 1024,
        )
    finally:
        server.shutdown()
        server.server_close()

    assert out == dest
    assert dest.read_bytes() == payload
    assert len(range_requests) == 5
    assert seen_progress
    assert seen_progress[-1] == (len(payload), len(payload))


def test_progress_tqdm_deduplicates_transfer_and_disk_bytes():
    import threading
    from backend.app.services.hf_downloader import _make_progress_tqdm_class

    recorded: list[tuple[int, int | None]] = []
    tqdm_cls = _make_progress_tqdm_class(
        on_progress=lambda b, t: recorded.append((b, t)),
        cancel_event=threading.Event(),
    )
    bar = tqdm_cls(total=1000, initial=0)
    bar.update_transfer(400)
    bar.update(250)
    assert recorded[-1] == (400, 1000)
    bar.update(750)
    assert recorded[-1] == (1000, 1000)
