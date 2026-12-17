"""Pure-Python OOXML .xlsx spreadsheet writer without third-party dependencies."""

from __future__ import annotations

import asyncio
from typing import Any
from xml.sax.saxutils import escape
import xml.etree.ElementTree as ET
import zipfile

from pydantic import BaseModel, Field, field_validator

from backend.app.core.exceptions import FileAlreadyExistsException
from backend.app.core.json_utils import parse_json_or_literal
from backend.app.models.agent import RiskLevel
from backend.app.services.filesystem_service import FilesystemService
from backend.app.tools.base import BaseTool


class FileWriteXlsxArgs(BaseModel):
    path: str = Field(..., min_length=1, description="Destination .xlsx workbook path")
    sheet_name: str = Field(default="Sheet1", min_length=1, max_length=31, description="Worksheet tab name")
    rows: list[list[Any]] = Field(..., min_length=1, description="2D array of rows and cell values")
    overwrite: bool = Field(default=True, description="Whether to overwrite existing .xlsx file")

    @field_validator("rows", mode="before")
    @classmethod
    def _coerce_rows(cls, value: Any) -> Any:
        """Accept JSON or Python-literal stringified 2D row arrays from LLM tool calls."""
        if isinstance(value, str):
            parsed = parse_json_or_literal(value)
            if isinstance(parsed, list):
                return parsed
        return value


def _col_letter(col_idx: int) -> str:
    """Convert 1-based column index to Excel column letters (1 -> A, 27 -> AA)."""
    letters = []
    n = col_idx
    while n > 0:
        n, rem = divmod(n - 1, 26)
        letters.append(chr(65 + rem))
    return "".join(reversed(letters))


def _build_sheet_xml(rows: list[list[Any]]) -> bytes:
    ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    ET.register_namespace("", ns)
    ws = ET.Element(f"{{{ns}}}worksheet")
    sheet_data = ET.SubElement(ws, f"{{{ns}}}sheetData")

    for r_idx, row in enumerate(rows, start=1):
        row_el = ET.SubElement(sheet_data, f"{{{ns}}}row", {"r": str(r_idx)})
        for c_idx, val in enumerate(row, start=1):
            ref = f"{_col_letter(c_idx)}{r_idx}"
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                c_el = ET.SubElement(row_el, f"{{{ns}}}c", {"r": ref})
                v_el = ET.SubElement(c_el, f"{{{ns}}}v")
                v_el.text = str(val)
            else:
                c_el = ET.SubElement(row_el, f"{{{ns}}}c", {"r": ref, "t": "inlineStr"})
                is_el = ET.SubElement(c_el, f"{{{ns}}}is")
                t_el = ET.SubElement(is_el, f"{{{ns}}}t")
                t_el.text = "" if val is None else str(val)

    return ET.tostring(ws, encoding="utf-8", xml_declaration=True)


class FileWriteXlsxTool(BaseTool):
    """Create or update an .xlsx spreadsheet workbook from tabular rows."""

    name = "file_write_xlsx"
    description = "Write tabular row data to a valid OOXML .xlsx spreadsheet workbook."
    risk_level = RiskLevel.SENSITIVE
    args_schema = FileWriteXlsxArgs

    def __init__(self, service: FilesystemService):
        self.service = service

    def _write_sync(self, path: str, rows: list[list[Any]], sheet_name: str, overwrite: bool) -> dict[str, Any]:
        target = self.service.resolve_path(path, must_exist=False)
        if target.suffix.lower() != ".xlsx":
            target = target.with_suffix(".xlsx")
        if target.exists() and not overwrite:
            raise FileAlreadyExistsException(f"Workbook '{path}' already exists.")
        target.parent.mkdir(parents=True, exist_ok=True)

        safe_sheet = escape((sheet_name or "Sheet1").strip() or "Sheet1", {'"': "&quot;"})
        content_types = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            "</Types>"
        )
        root_rels = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
            'Target="xl/workbook.xml"/>'
            "</Relationships>"
        )
        workbook_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            f'<sheets><sheet name="{safe_sheet}" sheetId="1" r:id="rId1"/></sheets>'
            "</workbook>"
        )
        wb_rels = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
            'Target="worksheets/sheet1.xml"/>'
            "</Relationships>"
        )
        sheet_xml = _build_sheet_xml(rows)

        with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("[Content_Types].xml", content_types)
            zf.writestr("_rels/.rels", root_rels)
            zf.writestr("xl/workbook.xml", workbook_xml)
            zf.writestr("xl/_rels/workbook.xml.rels", wb_rels)
            zf.writestr("xl/worksheets/sheet1.xml", sheet_xml)

        return {
            "path": self.service.format_display_path(target),
            "sheet_name": sheet_name,
            "row_count": len(rows),
            "size_bytes": target.stat().st_size,
        }

    async def execute(
        self,
        path: str,
        rows: list[list[Any]],
        sheet_name: str = "Sheet1",
        overwrite: bool = True,
        **kwargs: Any,
    ) -> dict[str, Any]:
        return await asyncio.to_thread(self._write_sync, path, rows, sheet_name, overwrite)
