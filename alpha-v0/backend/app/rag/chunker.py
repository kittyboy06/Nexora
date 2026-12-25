"""Structure-aware and streaming file/conversation chunkers for NEXORA RAG."""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
from pathlib import Path
import re
from typing import Any, Iterator, Optional

from backend.app.core.json_utils import clean_llm_text
from backend.app.tools.document_extractors import (
    extract_pdf_pages,
    extract_xlsx_sheets,
    iter_csv_rows,
)

_CODE_EXTENSIONS = frozenset({
    ".py", ".cs", ".js", ".jsx", ".ts", ".tsx", ".java", ".go", ".rs",
    ".cpp", ".c", ".h", ".hpp", ".ps1", ".sh", ".sql", ".rb", ".php",
})

_CODE_BOUNDARY_RE = re.compile(
    r"^\s*(?:async\s+def|def|class|public|private|protected|internal|function|export\s+(?:async\s+)?function|func|fn|struct|interface|impl)\b"
)
_MD_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")


@dataclass
class TextChunk:
    chunk_index: int
    text: str
    start_line: Optional[int] = None
    end_line: Optional[int] = None
    section_title: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def text_hash(self) -> str:
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()

    @property
    def token_estimate(self) -> int:
        return max(1, len(self.text) // 4)


def _split_oversized_text(
    text: str,
    max_chars: int,
    overlap_chars: int,
    start_line: int = 1,
    section_title: str = "",
) -> list[tuple[str, int, int, str]]:
    """Split a large single block cleanly at line/sentence boundaries with overlap."""
    lines = text.splitlines()
    if not lines:
        return []

    out: list[tuple[str, int, int, str]] = []
    buf: list[str] = []
    buf_chars = 0
    chunk_start_line = start_line

    for offset, line in enumerate(lines):
        cur_line = start_line + offset
        if len(line) > max_chars:
            if buf:
                out.append(("\n".join(buf), chunk_start_line, cur_line - 1, section_title))
                buf = []
                buf_chars = 0
            step = max(100, max_chars - overlap_chars)
            for pos in range(0, len(line), step):
                piece = line[pos : pos + max_chars]
                if piece.strip():
                    out.append((piece, cur_line, cur_line, section_title))
            chunk_start_line = cur_line + 1
            continue

        added = len(line) + (1 if buf else 0)
        if buf and buf_chars + added > max_chars:
            out.append(("\n".join(buf), chunk_start_line, cur_line - 1, section_title))
            overlap_buf: list[str] = []
            overlap_sz = 0
            for prev in reversed(buf):
                if overlap_sz + len(prev) + 1 > overlap_chars:
                    break
                overlap_buf.insert(0, prev)
                overlap_sz += len(prev) + 1
            buf = overlap_buf
            buf_chars = sum(len(x) for x in buf) + max(0, len(buf) - 1)
            chunk_start_line = cur_line - len(buf)

        if not buf:
            chunk_start_line = cur_line
        buf.append(line)
        buf_chars += len(line) + (1 if len(buf) > 1 else 0)

    if buf:
        out.append(("\n".join(buf), chunk_start_line, start_line + len(lines) - 1, section_title))
    return out


def chunk_code(text: str, max_chars: int = 1200, overlap_chars: int = 180) -> list[TextChunk]:
    """Chunk source code along class/function boundaries while tracking line ranges."""
    lines = text.splitlines()
    sections: list[tuple[str, int, list[str]]] = []
    cur_title = "module"
    cur_start = 1
    cur_lines: list[str] = []

    for line_no, line in enumerate(lines, 1):
        if _CODE_BOUNDARY_RE.match(line) and cur_lines:
            sections.append((cur_title, cur_start, cur_lines))
            cur_title = line.strip()[:90]
            cur_start = line_no
            cur_lines = [line]
        else:
            if not cur_lines and _CODE_BOUNDARY_RE.match(line):
                cur_title = line.strip()[:90]
            cur_lines.append(line)

    if cur_lines:
        sections.append((cur_title, cur_start, cur_lines))

    chunks: list[TextChunk] = []
    pending_lines: list[str] = []
    pending_start = 1
    pending_title = ""
    pending_chars = 0

    def _flush_pending() -> None:
        nonlocal pending_lines, pending_chars
        if not pending_lines:
            return
        joined = "\n".join(pending_lines).strip()
        if joined:
            chunks.append(
                TextChunk(
                    chunk_index=len(chunks),
                    text=joined,
                    start_line=pending_start,
                    end_line=pending_start + len(pending_lines) - 1,
                    section_title=pending_title,
                )
            )
        pending_lines = []
        pending_chars = 0

    for sec_title, sec_start, sec_lines in sections:
        sec_text = "\n".join(sec_lines)
        if len(sec_text) > max_chars:
            _flush_pending()
            for piece, s_line, e_line, title in _split_oversized_text(
                sec_text, max_chars=max_chars, overlap_chars=overlap_chars, start_line=sec_start, section_title=sec_title
            ):
                if piece.strip():
                    chunks.append(
                        TextChunk(
                            chunk_index=len(chunks),
                            text=piece.strip(),
                            start_line=s_line,
                            end_line=e_line,
                            section_title=title,
                        )
                    )
            continue

        if pending_lines and pending_chars + len(sec_text) + 1 > max_chars:
            _flush_pending()
        if not pending_lines:
            pending_start = sec_start
            pending_title = sec_title
        pending_lines.extend(sec_lines)
        pending_chars += len(sec_text) + 1

    _flush_pending()
    return chunks


def chunk_markdown_or_text(
    text: str,
    max_chars: int = 1200,
    overlap_chars: int = 180,
) -> list[TextChunk]:
    """Chunk Markdown or prose documents by headings and paragraphs."""
    lines = text.splitlines()
    sections: list[tuple[str, int, list[str]]] = []
    cur_title = ""
    cur_start = 1
    cur_lines: list[str] = []

    for line_no, line in enumerate(lines, 1):
        m = _MD_HEADING_RE.match(line)
        if m:
            if cur_lines:
                sections.append((cur_title, cur_start, cur_lines))
            cur_title = m.group(2).strip()[:120]
            cur_start = line_no
            cur_lines = [line]
        else:
            cur_lines.append(line)

    if cur_lines:
        sections.append((cur_title, cur_start, cur_lines))

    chunks: list[TextChunk] = []
    for sec_title, sec_start, sec_lines in sections:
        sec_text = "\n".join(sec_lines)
        if not sec_text.strip():
            continue
        for piece, s_line, e_line, title in _split_oversized_text(
            sec_text, max_chars=max_chars, overlap_chars=overlap_chars, start_line=sec_start, section_title=sec_title
        ):
            cleaned = piece.strip()
            if cleaned:
                chunks.append(
                    TextChunk(
                        chunk_index=len(chunks),
                        text=cleaned,
                        start_line=s_line,
                        end_line=e_line,
                        section_title=title,
                    )
                )
    return chunks


def chunk_text_auto(
    text: str,
    filename: str = "",
    max_chars: int = 1200,
    overlap_chars: int = 180,
) -> list[TextChunk]:
    """Select the best chunker for the given file extension or plain text."""
    ext = Path(filename).suffix.lower() if filename else ""
    if ext in _CODE_EXTENSIONS:
        return chunk_code(text, max_chars=max_chars, overlap_chars=overlap_chars)
    return chunk_markdown_or_text(text, max_chars=max_chars, overlap_chars=overlap_chars)


def stream_text_file_chunks(
    file_path: Path,
    max_chars: int = 1200,
    overlap_chars: int = 180,
    batch_lines: int = 2000,
) -> Iterator[TextChunk]:
    """Stream large text/code/log files in bounded memory batches."""
    ext = file_path.suffix.lower()
    chunk_fn = chunk_code if ext in _CODE_EXTENSIONS else chunk_markdown_or_text
    idx = 0
    line_offset = 0

    with file_path.open("r", encoding="utf-8", errors="replace") as fh:
        while True:
            lines: list[str] = []
            for _ in range(batch_lines):
                line = fh.readline()
                if not line:
                    break
                lines.append(line.rstrip("\r\n"))
            if not lines:
                break

            # Extend past incomplete trailing block up to a clean boundary for code/markdown
            extra_cap = 250
            if len(lines) == batch_lines:
                for _ in range(extra_cap):
                    pos = fh.tell()
                    nxt = fh.readline()
                    if not nxt:
                        break
                    stripped = nxt.rstrip("\r\n")
                    is_boundary = (
                        _CODE_BOUNDARY_RE.match(stripped)
                        if ext in _CODE_EXTENSIONS
                        else (_MD_HEADING_RE.match(stripped) or not stripped.strip())
                    )
                    if is_boundary:
                        fh.seek(pos)
                        break
                    lines.append(stripped)

            batch_chunks = chunk_fn("\n".join(lines), max_chars=max_chars, overlap_chars=overlap_chars)
            for ch in batch_chunks:
                ch.chunk_index = idx
                if ch.start_line is not None:
                    ch.start_line += line_offset
                if ch.end_line is not None:
                    ch.end_line += line_offset
                yield ch
                idx += 1
            line_offset += len(lines)


def extract_document_chunks_and_text(
    file_path: Path,
    max_chars: int = 1200,
    overlap_chars: int = 180,
) -> tuple[list[TextChunk], int]:
    """Extract chunks from PDF, XLSX, CSV/TSV, or streaming text/code files."""
    ext = file_path.suffix.lower()
    if ext == ".pdf":
        pages, total_pages = extract_pdf_pages(file_path)
        chunks: list[TextChunk] = []
        total_chars = 0
        for page_num, page_text in pages:
            cleaned = page_text.strip()
            if not cleaned:
                continue
            total_chars += len(cleaned)
            for piece, _, _, _ in _split_oversized_text(
                cleaned, max_chars=max_chars, overlap_chars=overlap_chars, start_line=1, section_title=f"Page {page_num}"
            ):
                if piece.strip():
                    chunks.append(
                        TextChunk(
                            chunk_index=len(chunks),
                            text=piece.strip(),
                            section_title=f"Page {page_num}",
                            metadata={"page": page_num, "total_pages": total_pages},
                        )
                    )
        return chunks, total_chars

    if ext == ".xlsx":
        sheets = extract_xlsx_sheets(file_path)
        chunks = []
        total_chars = 0
        for sheet_label, rows_out in sheets:
            sheet_text = "\n".join(rows_out)
            total_chars += len(sheet_text)
            for piece, s_line, e_line, _ in _split_oversized_text(
                sheet_text, max_chars=max_chars, overlap_chars=overlap_chars, start_line=1, section_title=sheet_label
            ):
                if piece.strip():
                    chunks.append(
                        TextChunk(
                            chunk_index=len(chunks),
                            text=piece.strip(),
                            start_line=s_line,
                            end_line=e_line,
                            section_title=sheet_label,
                            metadata={"sheet": sheet_label},
                        )
                    )
        return chunks, total_chars

    if ext in (".csv", ".tsv"):
        rows_iter = iter_csv_rows(file_path)
        header = next(rows_iter, None)
        header_line = "\t".join(header) if header else ""
        buf: list[str] = [header_line] if header_line else []
        buf_chars = len(header_line)
        start_row = 2 if header_line else 1
        row_num = start_row - 1
        chunks = []
        total_chars = 0

        for row in rows_iter:
            row_num += 1
            line = "\t".join(row)
            total_chars += len(line) + 1
            if buf and buf_chars + len(line) + 1 > max_chars:
                chunks.append(
                    TextChunk(
                        chunk_index=len(chunks),
                        text="\n".join(buf),
                        start_line=start_row,
                        end_line=row_num - 1,
                        section_title=f"Rows {start_row}-{row_num - 1}",
                    )
                )
                buf = [header_line] if header_line else []
                buf_chars = len(header_line)
                start_row = row_num
            buf.append(line)
            buf_chars += len(line) + 1
        if buf and (len(buf) > 1 or not header_line):
            chunks.append(
                TextChunk(
                    chunk_index=len(chunks),
                    text="\n".join(buf),
                    start_line=start_row,
                    end_line=row_num,
                    section_title=f"Rows {start_row}-{row_num}",
                )
            )
        return chunks, total_chars

    chunks = list(stream_text_file_chunks(file_path, max_chars=max_chars, overlap_chars=overlap_chars))
    return chunks, sum(len(c.text) for c in chunks)


def chunk_conversation_messages(
    conversation_id: str,
    title: str,
    messages: list[Any],
    work_items: Optional[list[Any]] = None,
    max_chars: int = 1200,
) -> list[TextChunk]:
    """Group conversation messages and completed work-item summaries into searchable turn chunks."""
    chunks: list[TextChunk] = []

    for turn_idx, msg in enumerate(messages):
        role = getattr(msg, "role", "user")
        cleaned = clean_llm_text(getattr(msg, "content", "") or "")
        if not cleaned:
            continue
        msg_id = getattr(msg, "message_id", f"msg_{turn_idx}")
        created_at = getattr(msg, "created_at", "")
        created_str = created_at.isoformat() if hasattr(created_at, "isoformat") else str(created_at)

        header = f"[{role.upper()} | turn {turn_idx + 1} | {title}]"
        meta = {
            "conversation_id": conversation_id,
            "message_id": msg_id,
            "turn_index": turn_idx,
            "role": role,
            "created_at": created_str,
        }
        full_text = f"{header}\n{cleaned}"
        if len(full_text) <= max_chars:
            chunks.append(
                TextChunk(
                    chunk_index=len(chunks),
                    text=full_text,
                    start_line=turn_idx + 1,
                    end_line=turn_idx + 1,
                    section_title=f"Turn {turn_idx + 1} ({role})",
                    metadata=meta,
                )
            )
        else:
            for piece, _, _, _ in _split_oversized_text(
                cleaned, max_chars=max_chars - len(header) - 2, overlap_chars=120
            ):
                chunks.append(
                    TextChunk(
                        chunk_index=len(chunks),
                        text=f"{header}\n{piece.strip()}",
                        start_line=turn_idx + 1,
                        end_line=turn_idx + 1,
                        section_title=f"Turn {turn_idx + 1} ({role})",
                        metadata=meta,
                    )
                )

    for wi in (work_items or []):
        result_summary = (getattr(wi, "result_summary", None) or "").strip()
        if not result_summary:
            continue
        summary = getattr(wi, "summary", "")
        intent = getattr(getattr(wi, "intent", None), "value", getattr(wi, "intent", "task"))
        wi_id = getattr(wi, "work_item_id", "")
        wi_text = f"[WORK ITEM ({intent}): {summary}]\n{result_summary}"
        for piece, _, _, _ in _split_oversized_text(wi_text, max_chars=max_chars, overlap_chars=120):
            chunks.append(
                TextChunk(
                    chunk_index=len(chunks),
                    text=piece.strip(),
                    section_title=f"Work Item: {summary[:80]}",
                    metadata={
                        "conversation_id": conversation_id,
                        "work_item_id": wi_id,
                        "intent": str(intent),
                    },
                )
            )

    return chunks
