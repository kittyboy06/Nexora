"""Shared hardened document extractors for PDF, OOXML XLSX, and CSV/TSV files."""

from __future__ import annotations

import csv
import io
from pathlib import Path
from typing import Any, Iterator, Optional
import xml.etree.ElementTree as ET
import zipfile

_XLSX_NS = {"main": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def extract_pdf_pages(
    file_path: Path,
    *,
    layout: bool = False,
    max_pages: Optional[int] = None,
) -> tuple[list[tuple[int, str]], int]:
    """Extract per-page text from a PDF file, returning `(pages, total_pages)`."""
    from pypdf import PdfReader

    reader = PdfReader(str(file_path))
    total_pages = len(reader.pages)
    target_pages = reader.pages[:max_pages] if max_pages is not None else reader.pages
    pages: list[tuple[int, str]] = []

    for page_num, page in enumerate(target_pages, 1):
        if layout:
            try:
                raw = page.extract_text(extraction_mode="layout") or ""
            except Exception:
                raw = page.extract_text() or ""
        else:
            raw = page.extract_text() or ""
        pages.append((page_num, raw))
    return pages, total_pages


def extract_pdf_text(file_path: Path) -> tuple[str, dict[str, Any]]:
    """Extract concatenated PDF text and page count metadata."""
    pages, total_pages = extract_pdf_pages(file_path)
    return "\n\n".join(text for _, text in pages).strip(), {"page_count": total_pages}


def extract_xlsx_sheets(file_path: Path) -> list[tuple[str, list[str]]]:
    """Extract `(sheet_label, tab_delimited_rows)` pairs from an OOXML .xlsx workbook."""
    sheets: list[tuple[str, list[str]]] = []
    with zipfile.ZipFile(file_path, "r") as zf:
        shared_strings: list[str] = []
        if "xl/sharedStrings.xml" in zf.namelist():
            root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            tag = f"{{{_XLSX_NS['main']}}}t"
            for si in root.findall("main:si", _XLSX_NS):
                shared_strings.append("".join(t.text or "" for t in si.iter(tag)))

        sheet_names = sorted(
            n for n in zf.namelist() if n.startswith("xl/worksheets/sheet") and n.endswith(".xml")
        )
        if not sheet_names:
            raise ValueError("Invalid XLSX archive: no worksheet XML files found.")

        for sname in sheet_names:
            root = ET.fromstring(zf.read(sname))
            rows_out: list[str] = []
            for row in root.findall(".//main:sheetData/main:row", _XLSX_NS):
                vals: list[str] = []
                for cell in row.findall("main:c", _XLSX_NS):
                    ctype = cell.attrib.get("t", "")
                    val_node = cell.find("main:v", _XLSX_NS)
                    inline_node = cell.find("main:is/main:t", _XLSX_NS)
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
            sheets.append((Path(sname).stem, rows_out))
    return sheets


def extract_xlsx_text(file_path: Path) -> tuple[str, dict[str, Any]]:
    """Extract rendered sheet text and sheet count metadata from an .xlsx workbook."""
    sheets = extract_xlsx_sheets(file_path)
    rendered = [f"[{label}]\n" + "\n".join(rows) for label, rows in sheets]
    return "\n\n".join(rendered).strip(), {"sheet_count": len(sheets)}


def iter_csv_rows(file_path: Path) -> Iterator[list[str]]:
    """Stream CSV/TSV rows cleanly with UTF-8 replacement decoding."""
    delim = "\t" if file_path.suffix.lower() == ".tsv" else ","
    with file_path.open("r", encoding="utf-8", errors="replace", newline="") as fh:
        yield from csv.reader(fh, delimiter=delim)


def extract_csv_text(file_path: Path) -> tuple[str, dict[str, Any]]:
    """Extract tab-delimited text and row count from a CSV/TSV file."""
    rows = list(iter_csv_rows(file_path))
    return "\n".join("\t".join(r) for r in rows), {"row_count": len(rows)}
