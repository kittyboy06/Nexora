"""Structure-aware and streaming file/conversation chunkers for NEXORA RAG."""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
import hashlib
import io
from pathlib import Path
import re
from typing import Any, Iterator, Optional
import xml.etree.ElementTree as ET
import zipfile

_CODE_EXTENSIONS = frozenset({
    ".py", ".cs", ".js", ".jsx", ".ts", ".tsx", ".java", ".go", ".rs",
    ".cpp", ".c", ".h", ".hpp", ".ps1", ".sh", ".sql", ".rb", ".php",
})

_MARKDOWN_EXTENSIONS = frozenset({".md", ".markdown", ".rst", ".txt", ".log", ".json", ".yaml", ".yml", ".toml", ".xml", ".ini", ".cfg", ".xaml"})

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
        # Handle ultra-long single line (e.g. minified JSON)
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
            # Carry tail lines for overlap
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
    idx = 0
    # Coalesce tiny adjacent code blocks up to max_chars, split oversized ones
    pending_lines: list[str] = []
    pending_start = 1
    pending_title = ""
    pending_chars = 0

    def _flush_pending() -> None:
        nonlocal idx, pending_lines, pending_chars
        if not pending_lines:
            return
        joined = "\n".join(pending_lines).strip()
        if joined:
            chunks.append(
                TextChunk(
                    chunk_index=idx,
                    text=joined,
                    start_line=pending_start,
                    end_line=pending_start + len(pending_lines) - 1,
                    section_title=pending_title,
                )
            )
            idx += 1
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
                            chunk_index=idx,
                            text=piece.strip(),
                            start_line=s_line,
                            end_line=e_line,
                            section_title=title,
                        )
                    )
                    idx += 1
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
    idx = 0
    for sec_title, sec_start, sec_lines in sections:
        sec_text = "\n".join(sec_lines)
        if not sec_text.strip():
            continue
        for piece, s_line, e_line, title in _split_oversized_text(
            sec_text, max_chars=max_chars, overlap_chars=overlap_chars, start_line=sec_start, section_title=sec_title
        ):
            cleaned = piece.strip()
            if not cleaned:
                continue
            chunks.append(
                TextChunk(
                    chunk_index=idx,
                    text=cleaned,
                    start_line=s_line,
                    end_line=e_line,
                    section_title=title,
                )
            )
            idx += 1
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
    """
    Stream arbitrarily large text/code/log files in bounded memory batches.
    Enables indexing multi-megabyte or 100MB+ files without blowing RAM.
    """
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
            batch_text = "\n".join(lines)
            batch_chunks = chunk_fn(batch_text, max_chars=max_chars, overlap_chars=overlap_chars)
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
    """
    Extract chunks from PDF, XLSX, CSV/TSV, or streaming text/code files.
    Returns `(chunks, total_chars)`.
    """
    ext = file_path.suffix.lower()
    if ext == ".pdf":
        from pypdf import PdfReader

        reader = PdfReader(str(file_path))
        chunks: list[TextChunk] = []
        total_chars = 0
        idx = 0
        for page_num, page in enumerate(reader.pages, 1):
            page_text = (page.extract_text() or "").strip()
            if not page_text:
                continue
            total_chars += len(page_text)
            for piece, _, _, _ in _split_oversized_text(
                page_text, max_chars=max_chars, overlap_chars=overlap_chars, start_line=1, section_title=f"Page {page_num}"
            ):
                if piece.strip():
                    chunks.append(
                        TextChunk(
                            chunk_index=idx,
                            text=piece.strip(),
                            section_title=f"Page {page_num}",
                            metadata={"page": page_num, "total_pages": len(reader.pages)},
                        )
                    )
                    idx += 1
        return chunks, total_chars

    if ext == ".xlsx":
        ns = {"main": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
        chunks = []
        total_chars = 0
        idx = 0
        with zipfile.ZipFile(file_path, "r") as zf:
            shared_strings: list[str] = []
            if "xl/sharedStrings.xml" in zf.namelist():
                root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
                for si in root.findall("main:si", ns):
                    shared_strings.append("".join(t.text or "" for t in si.iter(f"{{{ns['main']}}}t")))
            sheet_names = sorted(n for n in zf.namelist() if n.startswith("xl/worksheets/sheet") and n.endswith(".xml"))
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
                                sidx = int(val_node.text)
                                raw = shared_strings[sidx] if 0 <= sidx < len(shared_strings) else val_node.text
                            else:
                                raw = val_node.text
                        vals.append(raw)
                    if any(vals):
                        rows_out.append("\t".join(vals))
                sheet_label = Path(sname).stem
                sheet_text = "\n".join(rows_out)
                total_chars += len(sheet_text)
                for piece, s_line, e_line, _ in _split_oversized_text(
                    sheet_text, max_chars=max_chars, overlap_chars=overlap_chars, start_line=1, section_title=sheet_label
                ):
                    if piece.strip():
                        chunks.append(
                            TextChunk(
                                chunk_index=idx,
                                text=piece.strip(),
                                start_line=s_line,
                                end_line=e_line,
                                section_title=sheet_label,
                                metadata={"sheet": sheet_label},
                            )
                        )
                        idx += 1
        return chunks, total_chars

    if ext in (".csv", ".tsv"):
        delim = "\t" if ext == ".tsv" else ","
        chunks = []
        total_chars = 0
        idx = 0
        with file_path.open("r", encoding="utf-8", errors="replace", newline="") as fh:
            reader = csv.reader(fh, delimiter=delim)
            header = next(reader, None)
            header_line = "\t".join(header) if header else ""
            buf: list[str] = [header_line] if header_line else []
            buf_chars = len(header_line)
            start_row = 2 if header_line else 1
            row_num = start_row - 1
            for row in reader:
                row_num += 1
                line = "\t".join(row)
                total_chars += len(line) + 1
                if buf and buf_chars + len(line) + 1 > max_chars:
                    chunks.append(
                        TextChunk(
                            chunk_index=idx,
                            text="\n".join(buf),
                            start_line=start_row,
                            end_line=row_num - 1,
                            section_title=f"Rows {start_row}-{row_num - 1}",
                        )
                    )
                    idx += 1
                    buf = [header_line] if header_line else []
                    buf_chars = len(header_line)
                    start_row = row_num
                buf.append(line)
                buf_chars += len(line) + 1
            if buf and (len(buf) > 1 or not header_line):
                chunks.append(
                    TextChunk(
                        chunk_index=idx,
                        text="\n".join(buf),
                        start_line=start_row,
                        end_line=row_num,
                        section_title=f"Rows {start_row}-{row_num}",
                    )
                )
        return chunks, total_chars

    # Streaming text / code / log / markdown reader
    chunks = list(stream_text_file_chunks(file_path, max_chars=max_chars, overlap_chars=overlap_chars))
    total_chars = sum(len(c.text) for c in chunks)
    return chunks, total_chars


def chunk_conversation_messages(
    conversation_id: str,
    title: str,
    messages: list[Any],
    work_items: Optional[list[Any]] = None,
    max_chars: int = 1200,
) -> list[TextChunk]:
    """Group conversation messages and completed work-item summaries into searchable turn chunks."""
    chunks: list[TextChunk] = []
    idx = 0
    clean_think = re.compile(r"<think>.*?</think>\s*", re.DOTALL)

    for turn_idx, msg in enumerate(messages):
        role = getattr(msg, "role", "user")
        raw_content = getattr(msg, "content", "") or ""
        cleaned = clean_think.sub("", raw_content).strip()
        if not cleaned:
            continue
        msg_id = getattr(msg, "message_id", f"msg_{turn_idx}")
        created_at = getattr(msg, "created_at", "")
        created_str = created_at.isoformat() if hasattr(created_at, "isoformat") else str(created_at)

        header = f"[{role.upper()} | turn {turn_idx + 1} | {title}]"
        full_text = f"{header}\n{cleaned}"
        if len(full_text) <= max_chars:
            chunks.append(
                TextChunk(
                    chunk_index=idx,
                    text=full_text,
                    start_line=turn_idx + 1,
                    end_line=turn_idx + 1,
                    section_title=f"Turn {turn_idx + 1} ({role})",
                    metadata={
                        "conversation_id": conversation_id,
                        "message_id": msg_id,
                        "turn_index": turn_idx,
                        "role": role,
                        "created_at": created_str,
                    },
                )
            )
            idx += 1
        else:
            for piece, _, _, _ in _split_oversized_text(
                cleaned, max_chars=max_chars - len(header) - 2, overlap_chars=120
            ):
                chunks.append(
                    TextChunk(
                        chunk_index=idx,
                        text=f"{header}\n{piece.strip()}",
                        start_line=turn_idx + 1,
                        end_line=turn_idx + 1,
                        section_title=f"Turn {turn_idx + 1} ({role})",
                        metadata={
                            "conversation_id": conversation_id,
                            "message_id": msg_id,
                            "turn_index": turn_idx,
                            "role": role,
                            "created_at": created_str,
                        },
                    )
                )
                idx += 1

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
                    chunk_index=idx,
                    text=piece.strip(),
                    section_title=f"Work Item: {summary[:80]}",
                    metadata={
                        "conversation_id": conversation_id,
                        "work_item_id": wi_id,
                        "intent": str(intent),
                    },
                )
            )
            idx += 1

    return chunks
