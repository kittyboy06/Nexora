"""Structured document reader for PDF, XLSX, CSV, JSON, and text files."""

import csv
import io
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from backend.app.core.exceptions import FileTooLargeException
from backend.app.models.agent import RiskLevel
from backend.app.services.filesystem_service import FilesystemService
from backend.app.tools.base import BaseTool


class FileReadDocumentArgs(BaseModel):
    path: str = Field(..., min_length=1, description="Path to document (.pdf, .xlsx, .csv, .txt, .md, .json). Can be relative or absolute.")
    max_chars: int = Field(default=50_000, ge=100, le=500_000, description="Maximum extracted text characters to return")


def _extract_pdf_text(file_path: Path) -> tuple[str, dict[str, Any]]:
    from pypdf import PdfReader

    reader = PdfReader(str(file_path))
    pages = [page.extract_text() or "" for page in reader.pages]
    return "\n\n".join(pages).strip(), {"page_count": len(reader.pages)}


def _extract_xlsx_text(file_path: Path) -> tuple[str, dict[str, Any]]:
    """Parse OOXML .xlsx sheets cleanly using stdlib zipfile + ElementTree."""
    ns = {"main": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    with zipfile.ZipFile(file_path, "r") as zf:
        shared_strings: list[str] = []
        if "xl/sharedStrings.xml" in zf.namelist():
            root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in root.findall("main:si", ns):
                parts = [t.text or "" for t in si.iter(f"{{{ns['main']}}}t")]
                shared_strings.append("".join(parts))

        sheet_names = sorted(n for n in zf.namelist() if n.startswith("xl/worksheets/sheet") and n.endswith(".xml"))
        if not sheet_names:
            raise ValueError("Invalid XLSX archive: no worksheet XML files found.")

        rendered_sheets: list[str] = []
        for sname in sheet_names:
            root = ET.fromstring(zf.read(sname))
            rows_out: list[str] = []
            for row in root.findall(".//main:sheetData/main:row", ns):
                vals: list[str] = []
                for cell in row.findall("main:c", ns):
                    ctype = cell.attrib.get("t", "")
                    val_node = cell.find("main:v", ns)
                    inline_node = cell.find("main:is/main:t", ns)
                    raw = ""
                    if inline_node is not None and inline_node.text is not None:
                        raw = inline_node.text
                    elif val_node is not None and val_node.text is not None:
                        if ctype == "s":
                            idx = int(val_node.text)
                            raw = shared_strings[idx] if 0 <= idx < len(shared_strings) else val_node.text
                        else:
                            raw = val_node.text
                    vals.append(raw)
                if any(vals):
                    rows_out.append("\t".join(vals))
            rendered_sheets.append(f"[{Path(sname).stem}]\n" + "\n".join(rows_out))

    return "\n\n".join(rendered_sheets).strip(), {"sheet_count": len(sheet_names)}


def _extract_csv_text(file_path: Path) -> tuple[str, dict[str, Any]]:
    raw = file_path.read_text(encoding="utf-8", errors="replace")
    rows = list(csv.reader(io.StringIO(raw)))
    rendered = "\n".join("\t".join(r) for r in rows)
    return rendered, {"row_count": len(rows)}


class FileReadDocumentTool(BaseTool):
    """Extract readable text from PDF, XLSX, CSV, or text documents on the filesystem."""

    name = "file_read_document"
    description = "Extract structured text from .pdf, .xlsx, .csv, or text documents on the filesystem."
    risk_level = RiskLevel.SAFE
    args_schema = FileReadDocumentArgs

    def __init__(self, service: FilesystemService):
        self.service = service

    async def execute(self, path: str, max_chars: int = 50_000, **kwargs: Any) -> dict[str, Any]:
        target = self.service.resolve_path(path, must_exist=True)
        if not target.is_file():
            raise IsADirectoryError(f"Target '{path}' is a directory, not a file.")

        size = target.stat().st_size
        if size > self.service.max_file_size_bytes:
            raise FileTooLargeException(
                message=f"File size ({size} bytes) exceeds maximum limit ({self.service.max_file_size_bytes} bytes)."
            )

        ext = target.suffix.lower()
        if ext == ".pdf":
            text, meta = _extract_pdf_text(target)
        elif ext == ".xlsx":
            text, meta = _extract_xlsx_text(target)
        elif ext in (".csv", ".tsv"):
            text, meta = _extract_csv_text(target)
        else:
            text = target.read_text(encoding="utf-8", errors="replace")
            meta = {}

        truncated = len(text) > max_chars
        rel_path = self.service.format_display_path(target)
        return {
            "path": rel_path,
            "format": ext.lstrip(".") or "text",
            "size_bytes": size,
            "truncated": truncated,
            "content": text[:max_chars],
            **meta,
        }
