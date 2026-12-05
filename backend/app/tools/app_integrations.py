"""Wave 3 App Integration Tools & Curated MCP Presets (VS Code, Docker, Obsidian, Blender, Stitch)."""

from __future__ import annotations

import asyncio
from pathlib import Path
import shutil
import subprocess
from typing import Any, Literal, Optional
from pydantic import BaseModel, Field

from backend.app.models.agent import RiskLevel
from backend.app.tools.base import BaseTool
from backend.app.tools.registry import ToolRegistry

_CURATED_APP_PRESETS: list[dict[str, Any]] = [
    {
        "id": "vscode",
        "name": "Visual Studio Code",
        "binary": "code",
        "mcp_template": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-filesystem"]},
        "notes": "Open files/workspaces or inspect installed extensions via VS Code CLI.",
    },
    {
        "id": "docker",
        "name": "Docker Engine",
        "binary": "docker",
        "mcp_template": {"command": "uvx", "args": ["mcp-server-docker"]},
        "notes": "Inspect running containers and local images via Docker CLI or MCP.",
    },
    {
        "id": "obsidian",
        "name": "Obsidian Vault",
        "binary": "obsidian",
        "mcp_template": {"command": "npx", "args": ["-y", "obsidian-mcp"]},
        "notes": "Connect local Markdown knowledge vaults safely via MCP.",
    },
    {
        "id": "blender",
        "name": "Blender 3D",
        "binary": "blender",
        "mcp_template": {"command": "uvx", "args": ["blender-mcp"]},
        "notes": "Automate local Blender scenes via blender-mcp bridge.",
    },
    {
        "id": "stitch",
        "name": "Google Stitch",
        "binary": "npx",
        "mcp_template": {"command": "npx", "args": ["-y", "@_davideast/stitch-mcp"]},
        "notes": "UI design synthesis and asset extraction via Stitch MCP.",
    },
    {
        "id": "github",
        "name": "GitHub",
        "binary": "gh",
        "mcp_template": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-github"]},
        "notes": "Issues, PRs, and repositories using vault-backed GitHub token.",
    },
]


class _EmptyAppArgs(BaseModel):
    pass


class AppIntegrationPresetsTool(BaseTool):
    name = "app_integration_presets"
    description = "List curated desktop/MCP app integration templates (VS Code, Docker, Obsidian, Blender, Stitch)."
    risk_level = RiskLevel.SAFE
    category = "06 App Integrations"
    args_schema = _EmptyAppArgs

    async def execute(self, **kwargs: Any) -> dict[str, Any]:
        presets: list[dict[str, Any]] = []
        for entry in _CURATED_APP_PRESETS:
            resolved = shutil.which(entry["binary"])
            presets.append({
                "id": entry["id"],
                "name": entry["name"],
                "binary": entry["binary"],
                "binary_available": bool(resolved),
                "binary_path": resolved,
                "mcp_template": entry["mcp_template"],
                "notes": entry["notes"],
            })
        return {"count": len(presets), "presets": presets}


class AppVscodeArgs(BaseModel):
    action: Literal["status", "list_extensions", "open_path"] = Field(
        default="list_extensions",
        description="VS Code CLI operation to execute",
    )
    target_path: Optional[str] = Field(
        default=None,
        description="File or directory path when action='open_path'",
    )


class AppVscodeTool(BaseTool):
    name = "app_vscode_command"
    description = "Run bounded VS Code CLI commands (list extensions, status, or open a path)."
    risk_level = RiskLevel.CONTROLLED
    category = "06 App Integrations"
    args_schema = AppVscodeArgs

    def __init__(self, workspace_root: Path, allow_unrestricted: bool = True):
        self.workspace_root = workspace_root
        self.allow_unrestricted = allow_unrestricted

    def get_risk_level(self, raw_args: dict[str, Any]) -> RiskLevel:
        if raw_args.get("action") == "open_path":
            return RiskLevel.SENSITIVE
        return RiskLevel.SAFE

    async def execute(
        self,
        action: str = "list_extensions",
        target_path: Optional[str] = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        code_bin = shutil.which("code")
        if not code_bin:
            raise RuntimeError("VS Code CLI ('code') was not found on PATH.")

        if action == "status":
            cmd = [code_bin, "--status"]
        elif action == "list_extensions":
            cmd = [code_bin, "--list-extensions", "--show-versions"]
        elif action == "open_path":
            if not target_path:
                raise ValueError("target_path is required for action='open_path'.")
            p = Path(target_path)
            resolved = p.resolve() if p.is_absolute() else (self.workspace_root / p).resolve()
            if not self.allow_unrestricted:
                ws = self.workspace_root.resolve()
                if resolved != ws and ws not in resolved.parents:
                    raise ValueError(f"Path '{resolved}' is outside workspace '{ws}'.")
            cmd = [code_bin, str(resolved)]
        else:
            raise ValueError(f"Unsupported VS Code action: {action}")

        def _exec() -> dict[str, Any]:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
            if proc.returncode != 0:
                raise RuntimeError(f"VS Code CLI failed: {proc.stderr.strip() or proc.stdout.strip()}")
            return {
                "action": action,
                "command": cmd,
                "output": proc.stdout.strip()[:4000],
            }

        return await asyncio.to_thread(_exec)


class AppDockerArgs(BaseModel):
    action: Literal["ps", "images", "version"] = Field(
        default="ps",
        description="Read-only Docker inspection action",
    )


class AppDockerStatusTool(BaseTool):
    name = "app_docker_status"
    description = "Inspect local Docker containers, images, or engine version (read-only)."
    risk_level = RiskLevel.SAFE
    category = "06 App Integrations"
    args_schema = AppDockerArgs

    async def execute(self, action: str = "ps", **kwargs: Any) -> dict[str, Any]:
        docker_bin = shutil.which("docker")
        if not docker_bin:
            raise RuntimeError("Docker CLI ('docker') was not found on PATH.")

        if action == "ps":
            cmd = [docker_bin, "ps", "--all", "--format", "{{.ID}}\t{{.Image}}\t{{.Status}}\t{{.Names}}"]
        elif action == "images":
            cmd = [docker_bin, "images", "--format", "{{.Repository}}:{{.Tag}}\t{{.Size}}"]
        elif action == "version":
            cmd = [docker_bin, "version", "--format", "{{.Client.Version}}"]
        else:
            raise ValueError(f"Unsupported Docker action: {action}")

        def _exec() -> dict[str, Any]:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
            if proc.returncode != 0:
                raise RuntimeError(f"Docker CLI failed: {proc.stderr.strip() or proc.stdout.strip()}")
            lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
            return {"action": action, "count": len(lines), "lines": lines[:80]}

        return await asyncio.to_thread(_exec)


def register_app_integration_tools(
    registry: ToolRegistry,
    workspace_root: Path,
    allow_unrestricted: bool = True,
) -> list[str]:
    tools: list[BaseTool] = [
        AppIntegrationPresetsTool(),
        AppVscodeTool(workspace_root, allow_unrestricted),
        AppDockerStatusTool(),
    ]
    for tool in tools:
        registry.register(tool)
    return [t.name for t in tools]
