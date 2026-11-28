"""Safely extract a .zip archive with zip-slip traversal protection."""

import zipfile
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from backend.app.core.exceptions import PathTraversalException
from backend.app.models.agent import RiskLevel
from backend.app.services.filesystem_service import FilesystemService
from backend.app.tools.base import BaseTool


class FileExtractArchiveArgs(BaseModel):
    archive_path: str = Field(..., min_length=1, description="Path to the .zip archive to extract")
    destination_dir: str = Field(..., min_length=1, description="Target directory for extracted files")


class FileExtractArchiveTool(BaseTool):
    """Extract a .zip archive into a target folder while blocking zip-slip path escapes."""

    name = "file_extract_archive"
    description = "Extract a .zip archive into a target directory with zip-slip path traversal protection."
    risk_level = RiskLevel.SENSITIVE
    args_schema = FileExtractArchiveArgs

    def __init__(self, service: FilesystemService):
        self.service = service

    async def execute(self, archive_path: str, destination_dir: str, **kwargs: Any) -> dict[str, Any]:
        src_zip = self.service.resolve_path(archive_path, must_exist=True)
        dest_root = self.service.resolve_path(destination_dir, must_exist=False)
        dest_root.mkdir(parents=True, exist_ok=True)
        dest_resolved = dest_root.resolve()

        extracted: list[str] = []
        with zipfile.ZipFile(src_zip, "r") as zf:
            for member in zf.infolist():
                member_path = Path(member.filename)
                if member_path.is_absolute() or ".." in member_path.parts:
                    raise PathTraversalException(f"Unsafe zip entry blocked (zip-slip): '{member.filename}'")
                target = (dest_resolved / member_path).resolve()
                if not target.is_relative_to(dest_resolved):
                    raise PathTraversalException(f"Unsafe zip entry escapes target directory: '{member.filename}'")
                if member.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(member, "r") as src_f, open(target, "wb") as out_f:
                        out_f.write(src_f.read())
                    extracted.append(str(target.relative_to(dest_resolved)).replace("\\", "/"))

        return {
            "archive_path": self.service.format_display_path(src_zip),
            "destination_dir": self.service.format_display_path(dest_resolved),
            "extracted_count": len(extracted),
            "files": extracted[:100],
        }
