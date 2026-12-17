"""Tool to execute allowlisted terminal commands."""

from typing import Any
from pydantic import BaseModel, Field

from backend.app.models.agent import RiskLevel
from backend.app.services.terminal_service import TerminalService
from backend.app.tools.base import BaseTool


class TerminalRunAllowlistedArgs(BaseModel):
    command: str = Field(..., description="System command or binary name (e.g. python, git, powershell, cmd, docker, whoami).")
    args: list[str] | None = Field(default=None, description="Optional command-line argument list.")


class TerminalRunAllowlistedTool(BaseTool):
    """Execute a terminal command on the host system."""

    name = "terminal_run_allowlisted"
    description = (
        "Execute a terminal command on the system. Standard developer/diagnostic binaries run as CONTROLLED; "
        "arbitrary host binaries require SENSITIVE approval when enabled."
    )
    risk_level = RiskLevel.CONTROLLED
    args_schema = TerminalRunAllowlistedArgs

    def __init__(self, service: TerminalService):
        self._service = service

    def get_risk_level(self, raw_args: dict[str, Any]) -> RiskLevel:
        cmd = str(raw_args.get("command", "")).strip().lower()
        cmd_base = cmd[:-4] if cmd.endswith(".exe") else cmd
        if cmd in self._service.allowed_commands or cmd_base in self._service.allowed_commands:
            return RiskLevel.CONTROLLED
        return RiskLevel.SENSITIVE

    async def execute(self, command: str, args: list[str] | None = None, **kwargs: Any) -> dict[str, Any]:
        return await self._service.execute_command(command=command, args=args)
