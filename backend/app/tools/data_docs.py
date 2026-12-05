"""Wave 2 Document, Data Conversion & Log/Environment Inspection Tools."""

from __future__ import annotations

import asyncio
import csv
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import shutil
import sys
from typing import Any, Literal, Optional
from pydantic import BaseModel, Field

from backend.app.core.security_scrubber import scrub_secrets
from backend.app.models.agent import RiskLevel
from backend.app.tools.base import BaseTool
from backend.app.tools.registry import ToolRegistry

_SECRET_ENV_KEY_RE = re.compile(r"(TOKEN|SECRET|KEY|PASSWORD|PASSWD|AUTH|CREDENTIAL|PRIVATE)", re.IGNORECASE)


def _resolve_path(raw_path: str, workspace_root: Path, unrestricted: bool) -> Path:
    p = Path(raw_path)
    resolved = p.resolve() if p.is_absolute() else (workspace_root / p).resolve()
    if not unrestricted:
        ws = workspace_root.resolve()
        if resolved != ws and ws not in resolved.parents:
            raise ValueError(f"Path '{resolved}' is outside workspace '{ws}'.")
    return resolved


class FilePdfTablesArgs(BaseModel):
    path: str = Field(..., min_length=1, description="Path to .pdf file")
    max_pages: int = Field(default=20, ge=1, le=200)


class FilePdfTablesTool(BaseTool):
    name = "file_pdf_tables"
    description = "Extract structured table-like rows and column blocks from a PDF document."
    risk_level = RiskLevel.SAFE
    category = "03 Filesystem & Docs"
    args_schema = FilePdfTablesArgs

    def __init__(self, workspace_root: Path, allow_unrestricted: bool = True):
        self.workspace_root = workspace_root
        self.allow_unrestricted = allow_unrestricted

    async def execute(self, path: str, max_pages: int = 20, **kwargs: Any) -> dict[str, Any]:
        target = _resolve_path(path, self.workspace_root, self.allow_unrestricted)
        if not target.is_file():
            raise FileNotFoundError(f"PDF file not found: {target}")

        def _extract() -> dict[str, Any]:
            from pypdf import PdfReader

            reader = PdfReader(str(target))
            extracted_pages: list[dict[str, Any]] = []
            for idx, page in enumerate(reader.pages[:max_pages], 1):
                try:
                    raw = page.extract_text(extraction_mode="layout") or ""
                except Exception:
                    raw = page.extract_text() or ""
                rows: list[list[str]] = []
                for line in raw.splitlines():
                    if not line.strip():
                        continue
                    cols = [c.strip() for c in re.split(r"\s{2,}|\t|\|", line.strip()) if c.strip()]
                    if len(cols) >= 2:
                        rows.append(cols)
                extracted_pages.append({
                    "page": idx,
                    "row_count": len(rows),
                    "rows": rows[:120],
                    "text_preview": raw[:1200].strip(),
                })
            return {
                "path": str(target),
                "total_pages": len(reader.pages),
                "pages_scanned": len(extracted_pages),
                "pages": extracted_pages,
            }

        return await asyncio.to_thread(_extract)


class FileConvertArgs(BaseModel):
    source_path: str = Field(..., min_length=1, description="Input file (.json, .csv, .md, .txt)")
    target_path: str = Field(..., min_length=1, description="Destination file (.json, .csv, .md, .txt)")
    target_format: Optional[Literal["json", "csv", "md", "txt"]] = Field(
        default=None, description="Optional explicit output format (inferred from target_path if omitted)"
    )


class FileConvertTool(BaseTool):
    name = "file_convert"
    description = "Convert structured/text files cleanly across JSON, CSV, Markdown table, and TXT."
    risk_level = RiskLevel.CONTROLLED
    category = "03 Filesystem & Docs"
    args_schema = FileConvertArgs

    def __init__(self, workspace_root: Path, allow_unrestricted: bool = True):
        self.workspace_root = workspace_root
        self.allow_unrestricted = allow_unrestricted

    async def execute(
        self,
        source_path: str,
        target_path: str,
        target_format: Optional[str] = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        src = _resolve_path(source_path, self.workspace_root, self.allow_unrestricted)
        dst = _resolve_path(target_path, self.workspace_root, self.allow_unrestricted)
        if not src.is_file():
            raise FileNotFoundError(f"Source file not found: {src}")

        src_ext = src.suffix.lower().lstrip(".")
        dst_ext = (target_format or dst.suffix.lower().lstrip(".")).strip()
        if dst_ext not in {"json", "csv", "md", "txt"}:
            raise ValueError(f"Unsupported target format '{dst_ext}'. Supported: json, csv, md, txt.")

        raw_text = src.read_text(encoding="utf-8", errors="replace")
        rows: list[dict[str, Any]] | None = None

        if src_ext == "json":
            loaded = json.loads(raw_text)
            if isinstance(loaded, list) and all(isinstance(item, dict) for item in loaded):
                rows = loaded
            elif isinstance(loaded, dict):
                rows = [loaded]
        elif src_ext == "csv":
            reader = csv.DictReader(io.StringIO(raw_text))
            rows = [dict(r) for r in reader]

        if dst_ext == "json":
            out_text = json.dumps(rows if rows is not None else {"text": raw_text}, indent=2)
        elif dst_ext == "csv":
            if rows:
                headers = list(dict.fromkeys(k for r in rows for k in r.keys()))
                buf = io.StringIO()
                writer = csv.DictWriter(buf, fieldnames=headers, lineterminator="\n")
                writer.writeheader()
                for r in rows:
                    writer.writerow({h: r.get(h, "") for h in headers})
                out_text = buf.getvalue()
            else:
                buf = io.StringIO()
                writer = csv.writer(buf, lineterminator="\n")
                writer.writerow(["line_number", "content"])
                for idx, line in enumerate(raw_text.splitlines(), 1):
                    writer.writerow([idx, line])
                out_text = buf.getvalue()
        elif dst_ext == "md":
            if rows:
                headers = list(dict.fromkeys(k for r in rows for k in r.keys()))
                lines = [
                    "| " + " | ".join(headers) + " |",
                    "| " + " | ".join(["---"] * len(headers)) + " |",
                ]
                for r in rows:
                    lines.append("| " + " | ".join(str(r.get(h, "")).replace("|", "\\|") for h in headers) + " |")
                out_text = "\n".join(lines) + "\n"
            else:
                out_text = raw_text
        else:
            out_text = json.dumps(rows, indent=2) if src_ext == "json" and rows else raw_text

        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(out_text, encoding="utf-8")
        return {
            "source_path": str(src),
            "target_path": str(dst),
            "format": dst_ext,
            "bytes_written": len(out_text.encode("utf-8")),
        }


class TerminalTailLogArgs(BaseModel):
    path: str = Field(..., min_length=1, description="Log file path")
    lines: int = Field(default=80, ge=1, le=500, description="Number of trailing lines to return")
    contains: Optional[str] = Field(default=None, description="Optional substring filter")


class TerminalTailLogTool(BaseTool):
    name = "terminal_tail_log"
    description = "Read and secret-scrub the last N lines of a log file with optional filter."
    risk_level = RiskLevel.SAFE
    category = "04 Terminal & Dev"
    args_schema = TerminalTailLogArgs

    def __init__(self, workspace_root: Path, allow_unrestricted: bool = True):
        self.workspace_root = workspace_root
        self.allow_unrestricted = allow_unrestricted

    async def execute(
        self,
        path: str,
        lines: int = 80,
        contains: Optional[str] = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        target = _resolve_path(path, self.workspace_root, self.allow_unrestricted)
        if not target.is_file():
            raise FileNotFoundError(f"Log file not found: {target}")
        all_lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
        if contains:
            needle = contains.lower()
            all_lines = [ln for ln in all_lines if needle in ln.lower()]
        tail = [scrub_secrets(ln) for ln in all_lines[-lines:]]
        return {"path": str(target), "line_count": len(tail), "lines": tail}


class EmptyEnvArgs(BaseModel):
    pass


class EnvInspectTool(BaseTool):
    name = "env_inspect"
    description = "Inspect Python runtime, CLI binaries, key packages, and non-secret env var names."
    risk_level = RiskLevel.SAFE
    category = "04 Terminal & Dev"
    args_schema = EmptyEnvArgs

    async def execute(self, **kwargs: Any) -> dict[str, Any]:
        bins = {
            name: shutil.which(name)
            for name in ("python", "git", "dotnet", "node", "npm", "docker", "code", "ffmpeg", "tesseract")
        }
        packages = {
            pkg: (importlib.util.find_spec(pkg) is not None)
            for pkg in ("fastapi", "pydantic", "playwright", "PIL", "pypdf", "httpx", "psutil", "faster_whisper", "cv2")
        }
        safe_env_keys = sorted(k for k in os.environ.keys() if not _SECRET_ENV_KEY_RE.search(k))
        return {
            "python_executable": sys.executable,
            "python_version": sys.version.split()[0],
            "cwd": os.getcwd(),
            "cli_binaries": bins,
            "python_packages": packages,
            "non_secret_env_keys": safe_env_keys[:80],
        }


def register_data_docs_tools(
    registry: ToolRegistry,
    workspace_root: Path,
    allow_unrestricted: bool = True,
) -> list[str]:
    tools: list[BaseTool] = [
        FilePdfTablesTool(workspace_root, allow_unrestricted),
        FileConvertTool(workspace_root, allow_unrestricted),
        TerminalTailLogTool(workspace_root, allow_unrestricted),
        EnvInspectTool(),
    ]
    for tool in tools:
        registry.register(tool)
    return [t.name for t in tools]
