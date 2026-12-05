"""Structured document reader for PDF, XLSX, CSV, JSON, and text files with Cache + RAG support."""

import csv
import io
import logging
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from backend.app.core.exceptions import FileTooLargeException
from backend.app.models.agent import RiskLevel
from backend.app.services.filesystem_service import FilesystemService
from backend.app.tools.base import BaseTool

logger = logging.getLogger("nexora.tools.file_read_document")


class FileReadDocumentArgs(BaseModel):
    path: str = Field(..., min_length=1, description="Path to document (.pdf, .xlsx, .csv, .txt, .md, .json). Can be relative or absolute.")
    max_chars: int = Field(default=50_000, ge=100, le=500_000, description="Maximum extracted text characters to return")
    start_char: int = Field(default=0, ge=0, description="Character offset for reading subsequent pages/chunks of large documents")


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
    """Extract readable text from PDF, XLSX, CSV, or text documents with Cache and RAG auto-indexing."""

    name = "file_read_document"
    description = "Extract structured text from .pdf, .xlsx, .csv, or text documents on the filesystem (supports large files via pagination & RAG)."
    risk_level = RiskLevel.SAFE
    args_schema = FileReadDocumentArgs

    def __init__(self, service: FilesystemService):
        self.service = service

    def _extract_document(self, target: Path) -> tuple[str, dict[str, Any]]:
        ext = target.suffix.lower()
        if ext == ".pdf":
            return _extract_pdf_text(target)
        if ext == ".xlsx":
            return _extract_xlsx_text(target)
        if ext in (".csv", ".tsv"):
            return _extract_csv_text(target)
        return target.read_text(encoding="utf-8", errors="replace"), {}

    async def execute(self, path: str, max_chars: int = 50_000, start_char: int = 0, **kwargs: Any) -> dict[str, Any]:
        target = self.service.resolve_path(path, must_exist=True)
        if not target.is_file():
            raise IsADirectoryError(f"Target '{path}' is a directory, not a file.")

        size = target.stat().st_size
        rag_service = getattr(self.service, "rag_service", None)
        cache_service = getattr(self.service, "cache_service", None)

        if size > self.service.max_file_size_bytes and rag_service is None:
            raise FileTooLargeException(
                message=f"File size ({size} bytes) exceeds maximum limit ({self.service.max_file_size_bytes} bytes)."
            )

        ext = target.suffix.lower()
        from_cache = False
        if cache_service is not None and size <= max(self.service.max_file_size_bytes, 25_000_000):
            def _compute_doc() -> dict[str, Any]:
                extracted_text, extracted_meta = self._extract_document(target)
                return {"text": extracted_text, "meta": extracted_meta}

            cached_payload, from_cache = cache_service.get_file_cached(
                target,
                extra_key=("doc_extract", ext),
                compute_fn=_compute_doc,
            )
            text = str(cached_payload.get("text", ""))
            meta = dict(cached_payload.get("meta") or {})
        else:
            if size > self.service.max_file_size_bytes and ext not in (".pdf", ".xlsx"):
                # Stream only up to start_char + max_chars for massive plain text files
                text = ""
                with target.open("r", encoding="utf-8", errors="replace") as fh:
                    if start_char > 0:
                        fh.read(start_char)
                    text = fh.read(max_chars + 1)
                meta = {"streamed_large_file": True}
                truncated = len(text) > max_chars
                content_slice = text[:max_chars]
                rag_doc_id = None
                if rag_service is not None:
                    try:
                        rag_doc_id = rag_service.ingest_file(target).doc_id
                    except Exception as exc:
                        logger.debug("RAG ingest skipped for large doc %s: %s", target, exc)
                res = {
                    "path": self.service.format_display_path(target),
                    "format": ext.lstrip(".") or "text",
                    "size_bytes": size,
                    "start_char": start_char,
                    "truncated": truncated,
                    "next_start_char": (start_char + max_chars) if truncated else None,
                    "content": content_slice,
                    **meta,
                }
                if rag_doc_id:
                    res["rag_doc_id"] = rag_doc_id
                    res["rag_indexed"] = True
                return res
            text, meta = self._extract_document(target)

        total_chars = len(text)
        slice_end = start_char + max_chars
        truncated = total_chars > slice_end
        content_slice = text[start_char:slice_end]

        rag_doc_id = None
        if rag_service is not None and (
            truncated or size >= getattr(rag_service, "auto_index_threshold_bytes", 16_384)
        ):
            try:
                rag_doc_id = rag_service.ingest_file(target).doc_id
            except Exception as exc:
                logger.debug("Auto-RAG ingest skipped for %s: %s", target, exc)

        rel_path = self.service.format_display_path(target)
        out: dict[str, Any] = {
            "path": rel_path,
            "format": ext.lstrip(".") or "text",
            "size_bytes": size,
            "total_chars": total_chars,
            "start_char": start_char,
            "truncated": truncated,
            "next_start_char": slice_end if truncated else None,
            "content": content_slice,
            **meta,
        }
        if from_cache:
            out["from_cache"] = True
        if rag_doc_id:
            out["rag_doc_id"] = rag_doc_id
            out["rag_indexed"] = True
        return out
