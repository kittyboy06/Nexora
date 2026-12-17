"""FastAPI Router for NEXORA Hybrid RAG Knowledge Base."""

from __future__ import annotations

import asyncio
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from backend.app.api.dependencies import require_app_state
from backend.app.rag.models import (
    RagDirectoryIngestResult,
    RagDocumentRecord,
    RagIngestDirectoryRequest,
    RagIngestFileRequest,
    RagIngestResult,
    RagIngestTextRequest,
    RagModelConfigRequest,
    RagModelConfigResponse,
    RagQueryRequest,
    RagQueryResponse,
    RagStatusResponse,
)

router = APIRouter(prefix="/api/rag", tags=["rag"])

_get_rag_service = require_app_state("rag_service", "RAG service is not initialized")
_get_conv_service = require_app_state("conversation_service", "Conversation service is not initialized")


@router.get("/status", response_model=RagStatusResponse, summary="Get RAG index status and statistics")
async def get_rag_status(svc: Any = Depends(_get_rag_service)) -> RagStatusResponse:
    return await asyncio.to_thread(svc.get_status)


@router.get("/model", response_model=RagModelConfigResponse, summary="Get optional RAG embedding model configuration")
async def get_rag_model(svc: Any = Depends(_get_rag_service)) -> RagModelConfigResponse:
    return await asyncio.to_thread(svc.get_model_config)


@router.post("/model", response_model=RagModelConfigResponse, summary="Select or clear optional GGUF RAG embedding model")
async def set_rag_model(
    payload: RagModelConfigRequest,
    svc: Any = Depends(_get_rag_service),
) -> RagModelConfigResponse:
    try:
        return await asyncio.to_thread(
            svc.set_embedding_model,
            model=payload.model,
            reembed_existing=payload.reembed_existing,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/documents", response_model=list[RagDocumentRecord], summary="List indexed RAG documents")
async def list_rag_documents(
    svc: Any = Depends(_get_rag_service),
    source_type: Optional[str] = Query(default=None),
    query: Optional[str] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
) -> list[RagDocumentRecord]:
    return await asyncio.to_thread(svc.list_documents, source_type=source_type, query=query, limit=limit)


@router.post("/ingest/file", response_model=RagIngestResult, summary="Ingest and index a file into RAG")
async def ingest_rag_file(
    payload: RagIngestFileRequest,
    svc: Any = Depends(_get_rag_service),
) -> RagIngestResult:
    try:
        return await asyncio.to_thread(svc.ingest_file, payload.path, force=payload.force)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, IsADirectoryError, PermissionError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/ingest/directory", response_model=RagDirectoryIngestResult, summary="Ingest matching files in a directory into RAG")
async def ingest_rag_directory(
    payload: RagIngestDirectoryRequest,
    svc: Any = Depends(_get_rag_service),
) -> RagDirectoryIngestResult:
    try:
        return await asyncio.to_thread(
            svc.ingest_directory,
            path=payload.path,
            file_glob=payload.file_glob,
            recursive=payload.recursive,
            max_files=payload.max_files,
            force=payload.force,
        )
    except (FileNotFoundError, NotADirectoryError, PermissionError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/ingest/text", response_model=RagIngestResult, summary="Ingest raw text note into RAG")
async def ingest_rag_text(
    payload: RagIngestTextRequest,
    svc: Any = Depends(_get_rag_service),
) -> RagIngestResult:
    return await asyncio.to_thread(
        svc.ingest_text,
        source_type=payload.source_type,
        source_id=payload.source_id,
        title=payload.title,
        text=payload.text,
        metadata=payload.metadata,
        force=payload.force,
    )


@router.post("/query", response_model=RagQueryResponse, summary="Query hybrid FTS5 + vector RAG index")
async def query_rag(
    payload: RagQueryRequest,
    svc: Any = Depends(_get_rag_service),
) -> RagQueryResponse:
    return await asyncio.to_thread(
        svc.query,
        query_text=payload.query,
        top_k=payload.top_k,
        source_types=payload.source_types,
        source_ids=payload.source_ids,
        max_tokens=payload.max_tokens,
        use_cache=payload.use_cache,
    )


@router.delete("/documents/{doc_id}", summary="Remove an indexed document from RAG")
async def delete_rag_document(
    doc_id: str,
    svc: Any = Depends(_get_rag_service),
) -> dict[str, Any]:
    deleted = await asyncio.to_thread(svc.delete_document, doc_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"RAG document '{doc_id}' not found")
    return {"deleted": True, "doc_id": doc_id}


@router.post("/reindex/conversations", summary="Index all persisted conversations into RAG")
async def reindex_conversations(
    rag: Any = Depends(_get_rag_service),
    conv_svc: Any = Depends(_get_conv_service),
) -> dict[str, Any]:
    convs = await conv_svc.list_conversations()

    def _index_all() -> dict[str, Any]:
        indexed = 0
        skipped = 0
        for conv in convs:
            if not conv.messages:
                continue
            res = rag.ingest_conversation(conv)
            if res.skipped_unchanged:
                skipped += 1
            else:
                indexed += 1
        return {"total_conversations": len(convs), "indexed": indexed, "skipped_unchanged": skipped}

    return await asyncio.to_thread(_index_all)


@router.post("/reindex/capabilities", summary="Sync registered tools, MCP servers, and enabled skills into RAG")
async def reindex_capabilities(
    request: Request,
    rag: Any = Depends(_get_rag_service),
) -> dict[str, Any]:
    tool_reg = getattr(request.app.state, "tool_registry", None)
    mcp_reg = getattr(request.app.state, "mcp_registry", None)
    skill_mgr = getattr(request.app.state, "skill_manager", None)

    def _sync() -> dict[str, Any]:
        return {
            "tools": rag.sync_tools(tool_reg),
            "mcp_servers": rag.sync_mcp_servers(mcp_reg),
            "skills": rag.sync_skills(skill_mgr),
        }

    return await asyncio.to_thread(_sync)
