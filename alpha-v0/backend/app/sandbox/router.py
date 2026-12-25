"""FastAPI Router for Phase 10 Generated Tools and Sandbox Platform."""

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from backend.app.api.dependencies import require_app_state
from backend.app.sandbox.bridge import GeneratedToolBridgeManager
from backend.app.sandbox.models import (
    GeneratedToolProposal,
    GeneratedToolRecord,
    SandboxRunResult,
    ToolPromotionRequest,
    ToolUpdateRequest,
    ToolValidationReport,
    TrialRunRequest,
)
from backend.app.sandbox.registry import GeneratedToolRegistry
from backend.app.sandbox.service import SandboxOrchestrationService

logger = logging.getLogger("nexora.sandbox.router")

router = APIRouter(prefix="/api/sandbox", tags=["sandbox"])

_get_sandbox_service = require_app_state("sandbox_service", "Sandbox service is not initialized")
_get_generated_registry = require_app_state("generated_tool_registry", "Generated tool registry is not initialized")
_get_generated_bridge = require_app_state("generated_tool_bridge", "Sandbox platform components not fully initialized")


@router.post("/validate", response_model=ToolValidationReport)
async def validate_tool_proposal(
    proposal: GeneratedToolProposal,
    service: SandboxOrchestrationService = Depends(_get_sandbox_service),
) -> ToolValidationReport:
    """Run deterministic AST static security analysis on a proposed tool."""
    return service.validate_proposal(proposal)


@router.post("/trial", response_model=SandboxRunResult)
async def run_sandbox_trial(
    req: TrialRunRequest,
    service: SandboxOrchestrationService = Depends(_get_sandbox_service),
) -> SandboxRunResult:
    """Execute a proposed tool trial inside the isolated Windows Job Object sandbox."""
    return await service.run_trial(
        proposal=req.proposal,
        mode=req.mode,
        runtime_arguments=req.runtime_arguments,
    )


@router.get("/evidence", response_model=list[SandboxRunResult])
async def list_sandbox_evidence(
    limit: int = Query(50, ge=1, le=200),
    service: SandboxOrchestrationService = Depends(_get_sandbox_service),
) -> list[SandboxRunResult]:
    """Retrieve past sandbox execution evidence and telemetry records."""
    return service.list_evidence(limit=limit)


@router.get("/evidence/{run_id}", response_model=SandboxRunResult)
async def get_sandbox_evidence(
    run_id: str,
    service: SandboxOrchestrationService = Depends(_get_sandbox_service),
) -> SandboxRunResult:
    """Fetch specific sandbox run evidence by unique run ID."""
    evidence = service.get_evidence(run_id)
    if not evidence:
        raise HTTPException(status_code=404, detail=f"Evidence for run '{run_id}' not found")
    return evidence


@router.get("/tools", response_model=list[GeneratedToolRecord])
async def list_generated_tools(
    gen_reg: GeneratedToolRegistry = Depends(_get_generated_registry),
) -> list[GeneratedToolRecord]:
    """List all registered generated tools with their active versions."""
    return gen_reg.list_tools()


@router.get("/tools/{tool_name}", response_model=GeneratedToolRecord)
async def get_generated_tool(
    tool_name: str,
    version: str | None = None,
    gen_reg: GeneratedToolRegistry = Depends(_get_generated_registry),
) -> GeneratedToolRecord:
    """Fetch details of a generated tool by name and optional version."""
    record = gen_reg.get_tool(tool_name, version=version)
    if not record:
        raise HTTPException(status_code=404, detail=f"Generated tool '{tool_name}' not found")
    return record


@router.get("/tools/{tool_name}/versions", response_model=list[str])
async def list_generated_tool_versions(
    tool_name: str,
    gen_reg: GeneratedToolRegistry = Depends(_get_generated_registry),
) -> list[str]:
    """List all available versions for a generated tool."""
    return gen_reg.list_versions(tool_name)


@router.post("/tools/promote", response_model=GeneratedToolRecord)
async def promote_tool(
    req: ToolPromotionRequest,
    service: SandboxOrchestrationService = Depends(_get_sandbox_service),
    gen_reg: GeneratedToolRegistry = Depends(_get_generated_registry),
    bridge_mgr: GeneratedToolBridgeManager = Depends(_get_generated_bridge),
) -> GeneratedToolRecord:
    """Promote a validated proposal with proven sandbox trial evidence to the active catalog."""
    evidence = service.get_evidence(req.evidence_run_id)
    if not evidence:
        raise HTTPException(
            status_code=404,
            detail=f"Evidence run ID '{req.evidence_run_id}' not found. Cannot promote without proven trial run.",
        )

    try:
        record = gen_reg.promote(proposal=req.proposal, evidence=evidence, reviewer=req.reviewer)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    bridge_mgr.register_tool(record)
    logger.info("Promoted and mounted generated tool: gen__%s", record.manifest.name)
    return record


@router.post("/tools/{tool_name}/update", response_model=GeneratedToolRecord)
async def update_generated_tool(
    tool_name: str,
    req: ToolUpdateRequest,
    gen_reg: GeneratedToolRegistry = Depends(_get_generated_registry),
    bridge_mgr: GeneratedToolBridgeManager = Depends(_get_generated_bridge),
) -> GeneratedToolRecord:
    """Update enabled state or rollback active version of a generated tool."""
    if not gen_reg.get_tool(tool_name):
        raise HTTPException(status_code=404, detail=f"Generated tool '{tool_name}' not found")

    if req.is_enabled is not None:
        gen_reg.set_enabled(tool_name, req.is_enabled)
        if req.is_enabled:
            updated_rec = gen_reg.get_tool(tool_name)
            if updated_rec:
                bridge_mgr.register_tool(updated_rec)
        else:
            bridge_mgr.unregister_tool(tool_name)

    if req.target_version is not None:
        if not gen_reg.rollback(tool_name, req.target_version):
            raise HTTPException(
                status_code=400,
                detail=f"Version '{req.target_version}' does not exist for tool '{tool_name}'",
            )
        updated_rec = gen_reg.get_tool(tool_name)
        if updated_rec and updated_rec.is_enabled:
            bridge_mgr.register_tool(updated_rec)

    updated_record = gen_reg.get_tool(tool_name)
    if not updated_record:
        raise HTTPException(status_code=500, detail="Failed to fetch updated record")
    return updated_record


@router.delete("/tools/{tool_name}")
async def delete_generated_tool(
    tool_name: str,
    gen_reg: GeneratedToolRegistry = Depends(_get_generated_registry),
    bridge_mgr: GeneratedToolBridgeManager = Depends(_get_generated_bridge),
) -> dict[str, Any]:
    """Delete a generated tool and unmount it from the active ToolRegistry."""
    bridge_mgr.unregister_tool(tool_name)
    if not gen_reg.delete_tool(tool_name):
        raise HTTPException(status_code=404, detail=f"Generated tool '{tool_name}' not found")
    return {"deleted": True, "tool_name": tool_name}
