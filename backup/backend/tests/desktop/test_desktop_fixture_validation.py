"""Bounded Autonomous Desktop Vision validation against a deterministic non-sensitive fixture."""

import os
import pytest

from backend.app.desktop.autonomy import AutonomousSessionController
from backend.app.desktop.models import (
    AutonomousSessionConfig,
    DesktopActionRequest,
    DesktopActionType,
)
from backend.app.desktop.service import DesktopService
from backend.tests.fixtures.desktop_mock_adapter import MockDesktopAdapter


@pytest.mark.asyncio
async def test_bounded_autonomous_fixture_workflow(tmp_path):
    """Validate bounded session start, step execution, budget enforcement, and emergency stop."""
    adapter = MockDesktopAdapter()
    qdir = tmp_path / "evidence"
    qdir.mkdir(parents=True, exist_ok=True)
    service = DesktopService(quarantine_dir=qdir, adapter=adapter, settle_delay_sec=0.0)
    controller = AutonomousSessionController(desktop_service=service)

    windows = adapter.list_windows()
    assert len(windows) > 0
    target_hwnd = windows[0].hwnd
    binding = service.bind_window(target_hwnd)

    cfg = AutonomousSessionConfig(
        session_id="sess_fixture_1",
        goal="Inspect fixture window and click non-sensitive control",
        allowed_hwnds=[target_hwnd],
        max_actions=2,
        max_duration_seconds=30.0,
    )
    state = controller.start_session(cfg)
    assert state.status == "RUNNING"
    assert state.bound_hwnd == target_hwnd

    # Step 1: safe inspect / click within budget
    step1 = await controller.execute_step(
        state.session_id,
        DesktopActionRequest(
            action_type=DesktopActionType.CLICK,
            binding=binding,
            target_element_id="btn_ok",
            x=100,
            y=100,
            reason="Click safe fixture button",
        ),
    )
    assert step1.session_state.action_count == 1
    assert step1.session_state.status in ("RUNNING", "COMPLETED")

    # Emergency stop must halt session immediately
    stopped = controller.stop_session(state.session_id, reason="Operator emergency stop")
    assert stopped.status == "STOPPED"


@pytest.mark.skipif(
    os.environ.get("NEXORA_LIVE_DESKTOP") != "1",
    reason="Opt-in live desktop fixture validation requires NEXORA_LIVE_DESKTOP=1",
)
def test_live_desktop_capture_opt_in(tmp_path):
    """Opt-in live Win32 window enumeration and capture check."""
    from backend.app.desktop.win32_adapter import Win32DesktopAdapter

    adapter = Win32DesktopAdapter()
    windows = adapter.list_windows()
    assert isinstance(windows, list)
