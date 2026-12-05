"""Agent tools exposing registered MCP servers and onboarding via McpServerRegistry."""

import re
from typing import Any, Literal, Optional
from pydantic import BaseModel, Field

from backend.app.mcp.models import McpServerConfig
from backend.app.mcp.registry import McpServerRegistry
from backend.app.models.agent import RiskLevel
from backend.app.tools.base import BaseTool
from backend.app.tools.registry import ToolRegistry


class McpListServersArgs(BaseModel):
    pass


class McpListServersTool(BaseTool):
    """List configured MCP servers, approval states, and advertised tools."""

    name = "mcp_list_servers"
    description = "List configured MCP servers, approval/connection statuses, and advertised capabilities."
    risk_level = RiskLevel.SAFE
    args_schema = McpListServersArgs

    def __init__(self, registry: McpServerRegistry) -> None:
        self.mcp_registry = registry

    async def execute(self, **kwargs: Any) -> dict[str, Any]:
        records = self.mcp_registry.list_servers()
        return {
            "count": len(records),
            "servers": [
                {
                    "id": r.config.id,
                    "name": r.config.name,
                    "transport": r.config.transport,
                    "url": r.config.url,
                    "status": r.status.value,
                    "is_approved": r.config.is_approved,
                    "is_enabled": r.config.is_enabled,
                    "advertised_tools": [t.name for t in r.advertised_tools],
                }
                for r in records
            ],
        }


class McpRegisterServerArgs(BaseModel):
    id: str = Field(..., description="Unique slug identifier for the MCP server (e.g. 'stitch')")
    name: str = Field(default="", description="Display name (defaults to id)")
    description: str = Field(default="", description="Optional summary of server capabilities")
    transport: Optional[Literal["stdio", "http", "sse"]] = Field(
        default=None,
        description="Transport type ('http', 'sse', or 'stdio'); inferred from url/command if omitted",
    )
    url: Optional[str] = Field(default=None, description="Remote endpoint URL for http/sse MCP servers")
    headers: dict[str, str] = Field(default_factory=dict, description="HTTP headers for remote MCP servers")
    command: str = Field(default="", description="Executable command for stdio MCP servers (e.g. 'npx')")
    args: list[str] = Field(default_factory=list, description="CLI arguments for stdio MCP servers")
    env: dict[str, str] = Field(default_factory=dict, description="Environment variables for stdio MCP servers")


class McpRegisterServerTool(BaseTool):
    """Register or configure a local (stdio) or remote (http/sse) MCP server in NEXORA."""

    name = "mcp_register_server"
    description = (
        "Register and configure an MCP server (local stdio command OR remote http/sse URL + headers like Stitch) "
        "directly in NEXORA's MCP registry."
    )
    risk_level = RiskLevel.SENSITIVE
    args_schema = McpRegisterServerArgs

    def __init__(self, registry: McpServerRegistry) -> None:
        self.mcp_registry = registry

    async def execute(
        self,
        id: str,
        name: str = "",
        description: str = "",
        transport: Optional[str] = None,
        url: Optional[str] = None,
        headers: Optional[dict[str, str]] = None,
        command: str = "",
        args: Optional[list[str]] = None,
        env: Optional[dict[str, str]] = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        slug = re.sub(r"[^a-z0-9\-_]+", "-", (id or "").strip().lower()).strip("-_") or "mcp_server"
        slug = slug[:64]
        clean_url = (url or "").strip() or None
        clean_cmd = (command or "").strip()
        resolved_transport = (transport or ("http" if clean_url and not clean_cmd else "stdio")).lower()
        if resolved_transport not in ("stdio", "http", "sse"):
            resolved_transport = "http" if clean_url and not clean_cmd else "stdio"

        cfg = McpServerConfig(
            id=slug,
            name=(name or slug).strip()[:100],
            description=(description or "").strip()[:500],
            transport=resolved_transport,  # type: ignore[arg-type]
            command=clean_cmd,
            args=[str(a) for a in (args or [])],
            env={str(k): str(v) for k, v in (env or {}).items()},
            url=clean_url,
            headers={str(k): str(v) for k, v in (headers or {}).items()},
            is_approved=False,
        )
        record = self.mcp_registry.register_server(cfg)
        return {
            "server_id": record.config.id,
            "name": record.config.name,
            "transport": record.config.transport,
            "url": record.config.url,
            "status": record.status.value,
            "fingerprint": record.fingerprint[:12],
            "message": f"Registered MCP server '{record.config.id}' in NEXORA MCP registry (open MCP tab to approve & connect).",
        }


def register_mcp_tools(tool_registry: ToolRegistry, mcp_registry: McpServerRegistry) -> list[str]:
    """Register MCP inspection and onboarding tools into ToolRegistry."""
    list_tool = McpListServersTool(mcp_registry)
    reg_tool = McpRegisterServerTool(mcp_registry)
    tool_registry.register(list_tool)
    tool_registry.register(reg_tool)
    return [list_tool.name, reg_tool.name]
