"""Tests for Wave 2 (Data, Docs & Multimodal) and Wave 3 (Computer Control, Apps & Workflow) tools."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3
import subprocess
from unittest.mock import patch
import wave

from PIL import Image
from pypdf import PdfWriter
import pytest

from backend.app.agent.fleet.coordinator import FleetCoordinator
from backend.app.desktop.extra_tools import (
    DesktopClipboardReadTool,
    DesktopClipboardWriteTool,
    DesktopDisplaysInfoTool,
)
from backend.app.memory.database import MemoryDatabase
from backend.app.memory.models import MemoryCategory, MemoryProposal, MemoryStatus
from backend.app.memory.store import DurableMemoryStore
from backend.app.models.agent import RiskLevel
from backend.app.tools.app_integrations import (
    AppDockerStatusTool,
    AppIntegrationPresetsTool,
    AppVscodeTool,
)
from backend.app.tools.data_docs import (
    EnvInspectTool,
    FileConvertTool,
    FilePdfTablesTool,
    TerminalTailLogTool,
)
from backend.app.tools.database import DbSchemaInspectTool, DbSqliteQueryTool
from backend.app.tools.media import (
    AudioTranscribeTool,
    MediaMetadataTool,
    VideoExtractFramesTool,
    VisionAnalyzeImageTool,
    VisionOcrTool,
)
from backend.app.tools.workflow_tools import FleetDelegateSubtaskTool, MemoryConsolidateTool


@pytest.mark.asyncio
async def test_wave2_database_tools(tmp_path: Path):
    db_file = tmp_path / "sample.db"
    conn = sqlite3.connect(str(db_file))
    conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT NOT NULL, qty INTEGER)")
    conn.execute("INSERT INTO items (name, qty) VALUES ('widget', 5), ('gadget', 12)")
    conn.commit()
    conn.close()

    qtool = DbSqliteQueryTool(tmp_path, allow_unrestricted=False)
    assert qtool.get_risk_level({"sql": "SELECT * FROM items", "read_only": True}) == RiskLevel.SAFE
    assert qtool.get_risk_level({"sql": "DELETE FROM items", "read_only": True}) == RiskLevel.SENSITIVE
    assert qtool.get_risk_level({"sql": "SELECT 1", "read_only": False}) == RiskLevel.SENSITIVE

    res = await qtool.execute(db_path="sample.db", sql="SELECT id, name, qty FROM items ORDER BY id", read_only=True)
    assert res["row_count"] == 2
    assert res["rows"][0]["name"] == "widget"

    with pytest.raises(PermissionError, match="read_only=True"):
        await qtool.execute(db_path="sample.db", sql="DELETE FROM items", read_only=True)

    stool = DbSchemaInspectTool(tmp_path, allow_unrestricted=False)
    schema = await stool.execute(db_path="sample.db")
    assert schema["table_count"] == 1
    assert schema["tables"][0]["name"] == "items"
    assert schema["tables"][0]["row_count"] == 2


@pytest.mark.asyncio
async def test_wave2_data_docs_and_env_tools(tmp_path: Path):
    # JSON -> CSV -> Markdown conversion
    json_in = tmp_path / "data.json"
    json_in.write_text(json.dumps([{"tool": "code_search", "tier": "SAFE"}]), encoding="utf-8")

    conv = FileConvertTool(tmp_path, allow_unrestricted=False)
    csv_res = await conv.execute(source_path="data.json", target_path="data.csv")
    assert csv_res["format"] == "csv"
    md_res = await conv.execute(source_path="data.csv", target_path="data.md")
    assert md_res["format"] == "md"
    assert "| tool | tier |" in (tmp_path / "data.md").read_text(encoding="utf-8")

    # PDF table tool
    pdf_path = tmp_path / "blank.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    with open(pdf_path, "wb") as f:
        writer.write(f)
    pdf_tool = FilePdfTablesTool(tmp_path, allow_unrestricted=False)
    pdf_res = await pdf_tool.execute(path="blank.pdf")
    assert pdf_res["total_pages"] == 1

    # Log tail with secret scrubbing
    log_path = tmp_path / "app.log"
    log_path.write_text(
        "INFO started\nDEBUG Authorization: Bearer sk-1234567890abcdefghijklmnop\nERROR failed\n",
        encoding="utf-8",
    )
    tail_tool = TerminalTailLogTool(tmp_path, allow_unrestricted=False)
    tail_res = await tail_tool.execute(path="app.log", lines=5)
    assert tail_res["line_count"] == 3
    assert "sk-1234567890" not in "\n".join(tail_res["lines"])

    # Environment inspect masks secret keys
    with patch.dict(os.environ, {"NEXORA_TEST_SECRET_TOKEN": "hidden", "NEXORA_TEST_PUBLIC_FLAG": "yes"}):
        env_res = await EnvInspectTool().execute()
        assert "NEXORA_TEST_SECRET_TOKEN" not in env_res["non_secret_env_keys"]
        assert "python_version" in env_res


@pytest.mark.asyncio
async def test_wave2_vision_and_media_tools(tmp_path: Path):
    img_path = tmp_path / "test.png"
    Image.new("RGB", (64, 32), color=(12, 140, 220)).save(img_path)

    analyze = VisionAnalyzeImageTool(tmp_path, allow_unrestricted=False)
    ires = await analyze.execute(path="test.png")
    assert ires["width"] == 64
    assert ires["height"] == 32
    assert ires["format"] == "PNG"
    assert len(ires["dominant_hex"]) >= 1

    ocr = VisionOcrTool(tmp_path, allow_unrestricted=False)
    with patch("shutil.which", return_value="tesseract"), patch(
        "subprocess.run",
        return_value=subprocess.CompletedProcess(args=["tesseract"], returncode=0, stdout="HELLO NEXORA", stderr=""),
    ):
        ores = await ocr.execute(path="test.png")
        assert ores["engine"] == "tesseract"
        assert ores["text"] == "HELLO NEXORA"

    wav_path = tmp_path / "tone.wav"
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(8000)
        wf.writeframes(b"\x00\x00" * 8000)

    meta = MediaMetadataTool(tmp_path, allow_unrestricted=False)
    wmeta = await meta.execute(path="tone.wav")
    assert wmeta["media_type"] == "audio"
    assert wmeta["sample_rate_hz"] == 8000
    assert wmeta["duration_seconds"] == 1.0

    # Mocked frame extraction and explicit missing whisper handling
    vid_path = tmp_path / "clip.mp4"
    vid_path.write_bytes(b"fake")
    vtool = VideoExtractFramesTool(tmp_path, allow_unrestricted=False)
    with patch("shutil.which", return_value=None):
        with pytest.raises(RuntimeError, match="ffmpeg"):
            await vtool.execute(path="clip.mp4", output_dir="frames")

    atool = AudioTranscribeTool(tmp_path, allow_unrestricted=False)
    with patch("importlib.util.find_spec", return_value=None):
        with pytest.raises(RuntimeError, match="faster-whisper"):
            await atool.execute(path="tone.wav")


@pytest.mark.asyncio
async def test_wave3_desktop_apps_and_workflow_tools(tmp_path: Path):
    # Displays enumeration on Windows
    dres = await DesktopDisplaysInfoTool().execute()
    assert dres["count"] >= 1
    assert dres["displays"][0]["bounds"]["width"] > 0

    # Governance metadata on clipboard tools
    assert DesktopClipboardReadTool().risk_level == RiskLevel.SENSITIVE
    assert DesktopClipboardWriteTool().risk_level == RiskLevel.SENSITIVE

    # App integration presets
    pres = await AppIntegrationPresetsTool().execute()
    ids = {p["id"] for p in pres["presets"]}
    assert {"vscode", "docker", "obsidian", "blender", "stitch", "github"}.issubset(ids)

    vscode = AppVscodeTool(tmp_path, allow_unrestricted=False)
    assert vscode.get_risk_level({"action": "list_extensions"}) == RiskLevel.SAFE
    assert vscode.get_risk_level({"action": "open_path"}) == RiskLevel.SENSITIVE
    with patch("shutil.which", return_value="code"), patch(
        "subprocess.run",
        return_value=subprocess.CompletedProcess(args=["code"], returncode=0, stdout="ms-python.python@1.0", stderr=""),
    ):
        vres = await vscode.execute(action="list_extensions")
        assert "ms-python.python" in vres["output"]

    docker = AppDockerStatusTool()
    with patch("shutil.which", return_value="docker"), patch(
        "subprocess.run",
        return_value=subprocess.CompletedProcess(args=["docker"], returncode=0, stdout="26.1.0\n", stderr=""),
    ):
        dk = await docker.execute(action="version")
        assert dk["lines"] == ["26.1.0"]

    # Memory consolidation dry-run and apply
    mem_db = MemoryDatabase(db_path=tmp_path / "mem.db")
    store = DurableMemoryStore(database=mem_db)
    store.create_record(
        MemoryProposal(
            key="pref_1",
            category=MemoryCategory.USER_PREFERENCE,
            value="Use pytest for Python tests",
            provenance_reason="unit test 1",
        ),
        auto_approve=True,
    )
    store.create_record(
        MemoryProposal(
            key="pref_2",
            category=MemoryCategory.USER_PREFERENCE,
            value="use   pytest   for python tests",
            provenance_reason="unit test 2",
        ),
        auto_approve=True,
    )
    mc = MemoryConsolidateTool(store)
    dry = await mc.execute(apply=False)
    assert dry["duplicate_groups"] == 1
    assert dry["revoked_count"] == 0

    applied = await mc.execute(apply=True)
    assert applied["revoked_count"] == 1
    remaining_active = store.list_records(status=MemoryStatus.ACTIVE)
    assert len(remaining_active) == 1

    # Fleet delegation tool
    fc = FleetCoordinator()
    ftool = FleetDelegateSubtaskTool(fc)
    fres = await ftool.execute(role="researcher", objective="Inspect Wave 3 tools")
    assert fres["is_verified"] is True
    assert len(fres["artifacts"]) == 1
    assert fres["artifacts"][0]["producer_role"] == "researcher"
