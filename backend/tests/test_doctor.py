"""Unit tests for the NEXORA Pre-Flight Diagnostics Doctor."""

from pathlib import Path
import pytest

from backend.app.cli.doctor import (
    check_dotnet_environment,
    check_local_model_runtime,
    check_python_environment,
    check_storage_and_wal,
    check_windows_capabilities,
    run_all_checks,
)


def test_check_python_environment():
    res = check_python_environment()
    assert res.status == "PASS"
    assert "Python" in res.message
    assert "version" in res.details


def test_check_dotnet_environment():
    res = check_dotnet_environment()
    assert res.status in ("PASS", "WARN")
    if res.status == "PASS":
        assert "version" in res.details
        assert "path" in res.details


def test_check_local_model_runtime_empty_dir(tmp_path: Path):
    res = check_local_model_runtime(models_dir=tmp_path / "models")
    assert res.status == "WARN"
    assert res.details["model_count"] == 0


def test_check_local_model_runtime_with_gguf(tmp_path: Path):
    models_dir = tmp_path / "models"
    models_dir.mkdir(parents=True, exist_ok=True)
    (models_dir / "tiny-q4_k_m.gguf").write_bytes(b"GGUF\x03\x00\x00\x00\x00\x00\x00\x00")
    res = check_local_model_runtime(models_dir=models_dir)
    assert res.status == "PASS"
    assert res.details["model_count"] == 1
    assert "tiny-q4_k_m.gguf" in res.details["models"]


def test_check_windows_capabilities():
    res = check_windows_capabilities()
    assert res.status in ("PASS", "WARN")
    if res.status == "PASS":
        assert res.details.get("job_objects") == "supported"
        assert res.details.get("ui_automation") == "supported"


def test_check_storage_and_wal(tmp_path: Path):
    res = check_storage_and_wal(base_dir=tmp_path)
    assert res.status == "PASS"
    assert "all data directories writable" in res.message
    assert not (tmp_path / "data" / "test_wal_probe.db").exists()


def test_run_all_checks(tmp_path: Path):
    report = run_all_checks(base_dir=tmp_path)
    assert "overall_status" in report
    assert report["overall_status"] in ("PASS", "WARN", "FAIL")
    assert len(report["checks"]) == 6
    assert any(c["name"] == "RAG & Cache Engine" and c["status"] == "PASS" for c in report["checks"])
