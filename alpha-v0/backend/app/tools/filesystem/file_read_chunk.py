"""Chunked large-file reader tool supporting files of arbitrary size with auto-RAG indexing."""

from typing import Any
from pydantic import BaseModel, Field

from backend.app.models.agent import RiskLevel
from backend.app.services.filesystem_service import FilesystemService
from backend.app.tools.base import BaseTool


class FileReadChunkArgs(BaseModel):
    path: str = Field(..., min_length=1, description="File path to read (relative to workspace or absolute).")
    start_line: int = Field(default=1, ge=1, description="1-based starting line number.")
    num_lines: int = Field(default=200, ge=1, le=1000, description="Number of lines to read in this window.")
    index_in_rag: bool = Field(default=True, description="Automatically index this file in RAG so all sections can be queried.")


class FileReadChunkTool(BaseTool):
    name = "file_read_chunk"
    description = "Read a specific line window from a large file of any size and optionally remember it in RAG."
    risk_level = RiskLevel.SAFE
    category = "03 Filesystem & Docs"
    args_schema = FileReadChunkArgs

    def __init__(self, service: FilesystemService):
        self.service = service

    async def execute(
        self,
        path: str,
        start_line: int = 1,
        num_lines: int = 200,
        index_in_rag: bool = True,
        **kwargs: Any,
    ) -> dict[str, Any]:
        return self.service.read_file_chunk(
            path=path,
            start_line=start_line,
            num_lines=num_lines,
            index_in_rag=index_in_rag,
        )
