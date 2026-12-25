"""Structured document reader for PDF, XLSX, CSV, JSON, and text files with Cache + RAG support."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from backend.app.core.exceptions import FileTooLargeException
from backend.app.models.agent import RiskLevel
from backend.app.services.filesystem_service import FilesystemService
from backend.app.tools.base import BaseTool
from backend.app.tools.document_extractors import (
    extract_csv_text,
    extract_pdf_text,
    extract_xlsx_text,
)

logger = logging.getLogger("nexora.tools.file_read_document")


class FileReadDocumentArgs(BaseModel):
    path: str = Field(..., min_length=1, description="Path to document (.pdf, .xlsx, .csv, .txt, .md, .json). Can be relative or absolute.")
    max_chars: int = Field(default=50_000, ge=100, le=500_000, description="Maximum extracted text characters to return")
    start_char: int = Field(default=0, ge=0, description="Character offset for reading subsequent pages/chunks of large documents")


class FileReadDocumentTool(BaseTool):
    """Extract readable text from PDF, XLSX, CSV, or text documents with Cache and RAG auto-indexing."""

    name = "file_read_document"
    description = "Extract structured text from .pdf, .xlsx, .csv, or text documents on the filesystem (supports large files via pagination & RAG)."
    risk_level = RiskLevel.SAFE
    args_schema = FileReadDocumentArgs

    def __init__(self, service: FilesystemService):
        self.service = service

    @staticmethod
    def _extract_document(target: Path) -> tuple[str, dict[str, Any]]:
        ext = target.suffix.lower()
        if ext == ".pdf":
            return extract_pdf_text(target)
        if ext == ".xlsx":
            return extract_xlsx_text(target)
        if ext in (".csv", ".tsv"):
            return extract_csv_text(target)
        return target.read_text(encoding="utf-8", errors="replace"), {}

    def _run_sync(self, path: str, max_chars: int, start_char: int) -> dict[str, Any]:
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
        elif size > self.service.max_file_size_bytes and ext not in (".pdf", ".xlsx"):
            with target.open("r", encoding="utf-8", errors="replace") as fh:
                if start_char > 0:
                    fh.read(start_char)
                text = fh.read(max_chars + 1)
            truncated = len(text) > max_chars
            content_slice = text[:max_chars]
            rag_doc_id = self._maybe_ingest_rag(rag_service, target)
            res: dict[str, Any] = {
                "path": self.service.format_display_path(target),
                "format": ext.lstrip(".") or "text",
                "size_bytes": size,
                "start_char": start_char,
                "truncated": truncated,
                "next_start_char": (start_char + max_chars) if truncated else None,
                "content": content_slice,
                "streamed_large_file": True,
            }
            if rag_doc_id:
                res["rag_doc_id"] = rag_doc_id
                res["rag_indexed"] = True
            return res
        else:
            text, meta = self._extract_document(target)

        total_chars = len(text)
        slice_end = start_char + max_chars
        truncated = total_chars > slice_end
        content_slice = text[start_char:slice_end]

        rag_doc_id = None
        if rag_service is not None and (
            truncated or size >= getattr(rag_service, "auto_index_threshold_bytes", 16_384)
        ):
            rag_doc_id = self._maybe_ingest_rag(rag_service, target)

        out: dict[str, Any] = {
            "path": self.service.format_display_path(target),
            "format": ext.lstrip(".") or "text",
            "size_bytes": size,
            "total_chars": total_chars,
            "start_char": start_char,
            "truncated": truncated,
            "next_start_char": slice_end if truncated else None,
            "from_cache": from_cache,
            "content": content_slice,
            **meta,
        }
        if rag_doc_id:
            out["rag_doc_id"] = rag_doc_id
            out["rag_indexed"] = True
        return out

    @staticmethod
    def _maybe_ingest_rag(rag_service: Any, target: Path) -> str | None:
        if rag_service is None:
            return None
        try:
            return rag_service.ingest_file(target).doc_id
        except Exception as exc:
            logger.debug("Auto-RAG ingest skipped for %s: %s", target, exc)
            return None

    async def execute(self, path: str, max_chars: int = 50_000, start_char: int = 0, **kwargs: Any) -> dict[str, Any]:
        return await asyncio.to_thread(self._run_sync, path, max_chars, start_char)
