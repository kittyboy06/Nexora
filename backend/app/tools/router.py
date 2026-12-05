"""Unified /api/tools API Router for the Central Tool Marketplace."""

from __future__ import annotations

from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel

from backend.app.models.agent import RiskLevel
from backend.app.tools.ledger import ToolExecutionLedger
from backend.app.tools.registry import ToolRegistry

router = APIRouter(prefix="/api/tools", tags=["Tools Marketplace"])


def get_central_tool_registry(request: Request) -> ToolRegistry:
    reg = getattr(request.app.state, "tool_registry", None)
    if reg is None:
        raise HTTPException(status_code=503, detail="ToolRegistry not initialized.")
    return reg


def get_tool_ledger(request: Request) -> Optional[ToolExecutionLedger]:
    return getattr(request.app.state, "tool_ledger", None)


class ToolPatchRequest(BaseModel):
    enabled: Optional[bool] = None
    risk_level: Optional[RiskLevel] = None


@router.get("", summary="List all registered tools (Native, MCP, Generated)")
async def list_registered_tools(
    source: Optional[str] = Query(default=None),
    category: Optional[str] = Query(default=None),
    registry: ToolRegistry = Depends(get_central_tool_registry),
) -> dict[str, object]:
    items = registry.list_metadata()
    if source and source.lower() != "all":
        items = [t for t in items if t["source"].lower() == source.lower()]
    if category and category.lower() != "all":
        items = [t for t in items if category.lower() in t["category"].lower()]
    return {"count": len(items), "tools": items}


@router.patch("/{tool_name}", summary="Enable/disable a tool or override its risk level")
async def patch_tool_settings(
    tool_name: str,
    payload: ToolPatchRequest,
    registry: ToolRegistry = Depends(get_central_tool_registry),
) -> dict[str, object]:
    tool = registry.get(tool_name)
    if tool is None:
        raise HTTPException(status_code=404, detail=f"Tool '{tool_name}' not found.")

    if payload.enabled is not None:
        registry.set_enabled(tool_name, payload.enabled)
    if payload.risk_level is not None:
        registry.set_risk_override(tool_name, payload.risk_level)

    updated = next((t for t in registry.list_metadata() if t["name"] == tool_name), None)
    return {"tool": updated}


@router.get("/history", summary="Query governed tool execution history")
async def get_tool_execution_history(
    tool_name: Optional[str] = Query(default=None),
    source: Optional[str] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    ledger: Optional[ToolExecutionLedger] = Depends(get_tool_ledger),
) -> dict[str, object]:
    if ledger is None:
        return {"count": 0, "entries": []}
    entries = ledger.query(tool_name=tool_name, source=source, limit=limit)
    return {"count": len(entries), "entries": entries}
