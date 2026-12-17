"""Agent tools for ingesting, querying, and managing NEXORA's Hybrid RAG knowledge base."""

from __future__ import annotations

import asyncio
from typing import Any, Optional
from pydantic import BaseModel, Field

from backend.app.models.agent import RiskLevel
from backend.app.rag.service import RagService
from backend.app.tools.base import BaseTool
from backend.app.tools.registry import ToolRegistry


class RagIngestFileArgs(BaseModel):
    path: str = Field(..., min_length=1, description="Absolute or workspace-relative path to a file of any size (.txt, .md, .py, .pdf, .xlsx, .csv, .log, etc.)")
    force: bool = Field(default=False, description="Force re-indexing even if unchanged")


class RagIngestFileTool(BaseTool):
    name = "rag_ingest_file"
    description = "Chunk, embed, and persistently remember a file (including large multi-MB files and PDFs) in NEXORA's RAG index."
    risk_level = RiskLevel.SAFE
    category = "09 Memory & Knowledge"
    args_schema = RagIngestFileArgs

    def __init__(self, rag_service: RagService) -> None:
        self.rag = rag_service

    async def execute(self, path: str, force: bool = False, **kwargs: Any) -> dict[str, Any]:
        res = await asyncio.to_thread(self.rag.ingest_file, path=path, force=force)
        return res.model_dump(mode="json")


class RagIngestDirectoryArgs(BaseModel):
    path: str = Field(default=".", description="Directory path to scan and index")
    file_glob: str = Field(default="*", description="Filename glob filter (e.g. '*.py', '*.md')")
    recursive: bool = Field(default=True)
    max_files: int = Field(default=150, ge=1, le=1000)
    force: bool = Field(default=False)


class RagIngestDirectoryTool(BaseTool):
    name = "rag_ingest_directory"
    description = "Incrementally index text, code, and document files inside a directory into NEXORA's RAG index."
    risk_level = RiskLevel.SAFE
    category = "09 Memory & Knowledge"
    args_schema = RagIngestDirectoryArgs

    def __init__(self, rag_service: RagService) -> None:
        self.rag = rag_service

    async def execute(
        self,
        path: str = ".",
        file_glob: str = "*",
        recursive: bool = True,
        max_files: int = 150,
        force: bool = False,
        **kwargs: Any,
    ) -> dict[str, Any]:
        res = await asyncio.to_thread(
            self.rag.ingest_directory,
            path=path,
            file_glob=file_glob,
            recursive=recursive,
            max_files=max_files,
            force=force,
        )
        return res.model_dump(mode="json")


class RagQueryArgs(BaseModel):
    query: str = Field(..., min_length=1, description="Question or keywords to search across indexed files, chat history, tasks, tools, MCP servers, and skills")
    top_k: int = Field(default=6, ge=1, le=20)
    source_types: Optional[list[str]] = Field(
        default=None,
        description="Optional source type filter: file, conversation, memory, task, research, tool, mcp, skill",
    )
    max_tokens: int = Field(default=1600, ge=200, le=6000)


class RagQueryTool(BaseTool):
    name = "rag_query"
    description = "Hybrid semantic + keyword search across remembered large files, past chats, tools, MCP servers, skills, tasks, and web research."
    risk_level = RiskLevel.SAFE
    category = "09 Memory & Knowledge"
    args_schema = RagQueryArgs

    def __init__(self, rag_service: RagService) -> None:
        self.rag = rag_service

    async def execute(
        self,
        query: str,
        top_k: int = 6,
        source_types: Optional[list[str]] = None,
        max_tokens: int = 1600,
        **kwargs: Any,
    ) -> dict[str, Any]:
        res = await asyncio.to_thread(
            self.rag.query,
            query_text=query,
            top_k=top_k,
            source_types=source_types,
            max_tokens=max_tokens,
        )
        return res.model_dump(mode="json")


class RagListDocumentsArgs(BaseModel):
    source_type: Optional[str] = Field(default=None, description="Optional filter: file, conversation, memory, task, research")
    query: Optional[str] = Field(default=None, description="Optional title/path substring filter")
    limit: int = Field(default=50, ge=1, le=200)


class RagListDocumentsTool(BaseTool):
    name = "rag_list_documents"
    description = "List documents, files, and conversations currently indexed in NEXORA's RAG knowledge base."
    risk_level = RiskLevel.SAFE
    category = "09 Memory & Knowledge"
    args_schema = RagListDocumentsArgs

    def __init__(self, rag_service: RagService) -> None:
        self.rag = rag_service

    async def execute(
        self,
        source_type: Optional[str] = None,
        query: Optional[str] = None,
        limit: int = 50,
        **kwargs: Any,
    ) -> dict[str, Any]:
        docs = await asyncio.to_thread(self.rag.list_documents, source_type=source_type, query=query, limit=limit)
        return {
            "count": len(docs),
            "documents": [d.model_dump(mode="json") for d in docs],
        }


class RagRemoveDocumentArgs(BaseModel):
    doc_id: str = Field(..., min_length=1, description="Document ID (from rag_list_documents) to remove from RAG")


class RagRemoveDocumentTool(BaseTool):
    name = "rag_remove_document"
    description = "Delete an indexed document and all of its chunks from NEXORA's RAG knowledge base."
    risk_level = RiskLevel.CONTROLLED
    category = "09 Memory & Knowledge"
    args_schema = RagRemoveDocumentArgs

    def __init__(self, rag_service: RagService) -> None:
        self.rag = rag_service

    async def execute(self, doc_id: str, **kwargs: Any) -> dict[str, Any]:
        deleted = await asyncio.to_thread(self.rag.delete_document, doc_id)
        return {"deleted": deleted, "doc_id": doc_id}


def register_rag_tools(registry: ToolRegistry, rag_service: RagService) -> list[str]:
    tools = [
        RagIngestFileTool(rag_service),
        RagIngestDirectoryTool(rag_service),
        RagQueryTool(rag_service),
        RagListDocumentsTool(rag_service),
        RagRemoveDocumentTool(rag_service),
    ]
    for t in tools:
        registry.register(t)
    return [t.name for t in tools]
