from typing import Any
from pydantic import BaseModel, Field
from backend.app.models.agent import RiskLevel
from backend.app.services.filesystem_service import FilesystemService
from backend.app.tools.base import BaseTool


class FileListArgs(BaseModel):
    path: str = Field(default=".", description="Folder path to list. Use '.' for current workspace, or an absolute path like 'D:\\\\' or 'C:\\\\Users'.")


class FileListTool(BaseTool):
    name = "file_list"
    description = "List files and subdirectories at a given path on the filesystem."
    risk_level = RiskLevel.SAFE
    args_schema = FileListArgs

    def __init__(self, service: FilesystemService):
        self.service = service

    async def execute(self, path: str = ".") -> dict[str, Any]:
        return self.service.list_dir(path=path)
