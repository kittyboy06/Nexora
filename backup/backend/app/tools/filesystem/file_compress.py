"""Compress files or directories into a .zip archive."""

import zipfile
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from backend.app.core.exceptions import FileAlreadyExistsException
from backend.app.models.agent import RiskLevel
from backend.app.services.filesystem_service import FilesystemService
from backend.app.tools.base import BaseTool


class FileCompressArgs(BaseModel):
    sources: list[str] = Field(..., min_length=1, description="List of file or folder paths to archive")
    destination: str = Field(..., min_length=1, description="Destination .zip archive path")
    overwrite: bool = Field(default=False, description="Overwrite existing .zip archive if present")


class FileCompressTool(BaseTool):
    """Create a .zip archive from one or more files or directories."""

    name = "file_compress"
    description = "Compress one or more files or directories into a .zip archive."
    risk_level = RiskLevel.SENSITIVE
    args_schema = FileCompressArgs

    def __init__(self, service: FilesystemService):
        self.service = service

    async def execute(
        self,
        sources: list[str],
        destination: str,
        overwrite: bool = False,
        **kwargs: Any,
    ) -> dict[str, Any]:
        dest_path = self.service.resolve_path(destination, must_exist=False)
        if dest_path.suffix.lower() != ".zip":
            dest_path = dest_path.with_suffix(".zip")
        if dest_path.exists() and not overwrite:
            raise FileAlreadyExistsException(f"Archive '{destination}' already exists.")
        dest_path.parent.mkdir(parents=True, exist_ok=True)

        resolved_sources = [self.service.resolve_path(s, must_exist=True) for s in sources]
        files_added = 0
        with zipfile.ZipFile(dest_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for src in resolved_sources:
                if src.is_file():
                    zf.write(src, arcname=src.name)
                    files_added += 1
                else:
                    for item in sorted(src.rglob("*")):
                        if item.is_file():
                            arcname = str(Path(src.name) / item.relative_to(src))
                            zf.write(item, arcname=arcname)
                            files_added += 1

        return {
            "archive_path": self.service.format_display_path(dest_path),
            "files_added": files_added,
            "size_bytes": dest_path.stat().st_size,
        }
