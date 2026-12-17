"""FastAPI Router for Phase 11 Memory and Persistence Platform."""

from __future__ import annotations

import asyncio
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from backend.app.api.dependencies import require_app_state
from backend.app.memory.models import (
    MemoryAuditEntry,
    MemoryBackupInfo,
    MemoryCategory,
    MemoryProposal,
    MemoryRecord,
    MemoryStatus,
    MemoryUpdateRequest,
)
from backend.app.memory.security import MemorySecurityException

router = APIRouter(prefix="/api/memory", tags=["memory"])

_get_memory_service = require_app_state("memory_service", "Memory service is not initialized")


@router.get("/records", response_model=list[MemoryRecord])
async def list_memories(
    category: Optional[MemoryCategory] = None,
    status: Optional[MemoryStatus] = None,
    query: Optional[str] = None,
    limit: int = Query(50, ge=1, le=200),
    service: Any = Depends(_get_memory_service),
) -> list[MemoryRecord]:
    """List or search durable memory records."""
    return await asyncio.to_thread(
        service.list_memories, category=category, status=status, query=query, limit=limit
    )


@router.post("/records", response_model=MemoryRecord)
async def create_memory(
    proposal: MemoryProposal,
    auto_approve: bool = False,
    service: Any = Depends(_get_memory_service),
) -> MemoryRecord:
    """Propose or record a new memory."""
    try:
        return await asyncio.to_thread(
            service.propose_memory, proposal, auto_approve=auto_approve, actor="operator"
        )
    except MemorySecurityException as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.get("/records/{memory_id}", response_model=MemoryRecord)
async def get_memory(
    memory_id: str,
    service: Any = Depends(_get_memory_service),
) -> MemoryRecord:
    """Fetch details of a specific memory record."""
    record = await asyncio.to_thread(service.get_memory, memory_id)
    if not record:
        raise HTTPException(status_code=404, detail=f"Memory record '{memory_id}' not found")
    return record


@router.patch("/records/{memory_id}", response_model=MemoryRecord)
async def update_memory(
    memory_id: str,
    updates: MemoryUpdateRequest,
    service: Any = Depends(_get_memory_service),
) -> MemoryRecord:
    """Update an existing memory record."""
    try:
        updated = await asyncio.to_thread(service.update_memory, memory_id, updates, actor="operator")
    except MemorySecurityException as e:
        raise HTTPException(status_code=400, detail=str(e)) from e

    if not updated:
        raise HTTPException(status_code=404, detail=f"Memory record '{memory_id}' not found")
    return updated


@router.post("/records/{memory_id}/approve", response_model=MemoryRecord)
async def approve_memory(
    memory_id: str,
    service: Any = Depends(_get_memory_service),
) -> MemoryRecord:
    """Approve a pending memory record."""
    record = await asyncio.to_thread(service.approve_memory, memory_id, reviewer="operator")
    if not record:
        raise HTTPException(status_code=404, detail=f"Memory record '{memory_id}' not found")
    return record


@router.post("/records/{memory_id}/revoke")
async def revoke_memory(
    memory_id: str,
    reason: str = "Revoked by operator",
    service: Any = Depends(_get_memory_service),
) -> dict[str, Any]:
    """Revoke a memory record, removing it from model recall."""
    success = await asyncio.to_thread(service.revoke_memory, memory_id, actor="operator", reason=reason)
    if not success:
        raise HTTPException(status_code=404, detail=f"Memory record '{memory_id}' not found")
    return {"revoked": True, "id": memory_id}


@router.delete("/records/{memory_id}")
async def delete_memory(
    memory_id: str,
    service: Any = Depends(_get_memory_service),
) -> dict[str, Any]:
    """Permanently delete a memory record."""
    success = await asyncio.to_thread(service.delete_memory, memory_id, actor="operator")
    if not success:
        raise HTTPException(status_code=404, detail=f"Memory record '{memory_id}' not found")
    return {"deleted": True, "id": memory_id}


@router.get("/audit", response_model=list[MemoryAuditEntry])
async def list_audit(
    memory_id: Optional[str] = None,
    limit: int = Query(50, ge=1, le=200),
    service: Any = Depends(_get_memory_service),
) -> list[MemoryAuditEntry]:
    """Fetch memory audit timeline."""
    return await asyncio.to_thread(service.store.list_audit_entries, memory_id=memory_id, limit=limit)


@router.get("/export")
async def export_memories(
    format: str = Query("json", pattern="^(json|csv)$"),
    service: Any = Depends(_get_memory_service),
) -> Response:
    """Export all active memories formatted as JSON or CSV."""
    content = await asyncio.to_thread(service.export_memories, format=format)
    media_type = "text/csv" if format == "csv" else "application/json"
    filename = f"nexora_memories_export.{format}"
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@router.post("/backup", response_model=MemoryBackupInfo)
async def create_backup(service: Any = Depends(_get_memory_service)) -> MemoryBackupInfo:
    """Trigger a point-in-time online SQLite backup."""
    return await asyncio.to_thread(service.create_backup)


@router.get("/backups", response_model=list[MemoryBackupInfo])
async def list_backups(service: Any = Depends(_get_memory_service)) -> list[MemoryBackupInfo]:
    """List existing backups."""
    return await asyncio.to_thread(service.list_backups)


@router.post("/restore")
async def restore_backup(
    backup_path: str = Query(..., description="Full path to verified backup file"),
    service: Any = Depends(_get_memory_service),
) -> dict[str, Any]:
    """Restore database from a verified backup."""
    try:
        await asyncio.to_thread(service.restore_backup, backup_path)
        return {"restored": True, "backup_path": backup_path}
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Restore failed: {e}") from e
