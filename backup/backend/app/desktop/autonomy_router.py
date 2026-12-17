"""Autonomous Desktop Session Endpoints (Phase 15)."""

import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request

from backend.app.api.dependencies import require_app_state
from backend.app.desktop.autonomy import AutonomousSessionController
from backend.app.desktop.models import (
    AutonomousSessionConfig,
    AutonomousSessionState,
    AutonomousStepResult,
    DesktopActionRequest,
)
from backend.app.desktop.service import DesktopService

logger = logging.getLogger("nexora.desktop.autonomy_router")
router = APIRouter(prefix="/autonomy", tags=["desktop-autonomy"])

_get_desktop_service = require_app_state("desktop_service", "Desktop service is not initialized")


def get_autonomy_controller(
    request: Request,
    service: DesktopService = Depends(_get_desktop_service),
) -> AutonomousSessionController:
    """Resolve or lazily bind AutonomousSessionController onto app.state."""
    controller = getattr(request.app.state, "desktop_autonomy", None)
    if not controller:
        controller = AutonomousSessionController(desktop_service=service)
        request.app.state.desktop_autonomy = controller
    return controller


@router.post("/start", response_model=AutonomousSessionState)
async def start_autonomous_session(
    config: AutonomousSessionConfig,
    controller: AutonomousSessionController = Depends(get_autonomy_controller),
) -> AutonomousSessionState:
    """Start a bounded autonomous desktop session."""
    try:
        return controller.start_session(config)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{session_id}/step", response_model=AutonomousStepResult)
async def execute_autonomous_step(
    session_id: str,
    action: Optional[DesktopActionRequest] = None,
    controller: AutonomousSessionController = Depends(get_autonomy_controller),
) -> AutonomousStepResult:
    """Execute a single bounded step within an autonomous session."""
    try:
        return await controller.execute_step(session_id=session_id, action=action)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{session_id}/pause", response_model=AutonomousSessionState)
async def pause_autonomous_session(
    session_id: str,
    controller: AutonomousSessionController = Depends(get_autonomy_controller),
) -> AutonomousSessionState:
    """Pause an active autonomous session."""
    state = controller.pause_session(session_id)
    if not state:
        raise HTTPException(status_code=404, detail=f"Session '{session_id}' not found.")
    return state


@router.post("/{session_id}/resume", response_model=AutonomousSessionState)
async def resume_autonomous_session(
    session_id: str,
    controller: AutonomousSessionController = Depends(get_autonomy_controller),
) -> AutonomousSessionState:
    """Resume a paused autonomous session."""
    state = controller.resume_session(session_id)
    if not state:
        raise HTTPException(status_code=404, detail=f"Session '{session_id}' not found.")
    return state


@router.post("/{session_id}/stop", response_model=AutonomousSessionState)
async def stop_autonomous_session(
    session_id: str,
    reason: Optional[str] = "Stopped by operator",
    controller: AutonomousSessionController = Depends(get_autonomy_controller),
) -> AutonomousSessionState:
    """Permanently stop an autonomous session."""
    state = controller.stop_session(session_id, reason=reason or "Stopped by operator")
    if not state:
        raise HTTPException(status_code=404, detail=f"Session '{session_id}' not found.")
    return state


@router.get("/{session_id}", response_model=AutonomousSessionState)
async def get_autonomous_session(
    session_id: str,
    controller: AutonomousSessionController = Depends(get_autonomy_controller),
) -> AutonomousSessionState:
    """Retrieve runtime state of an autonomous session."""
    state = controller.get_session(session_id)
    if not state:
        raise HTTPException(status_code=404, detail=f"Session '{session_id}' not found.")
    return state
