"""Agent tool exposing registered MCP servers from McpServerRegistry."""

from typing import Any
from pydantic import BaseModel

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
                    "status": r.status.value,
                    "is_approved": r.config.is_approved,
                    "is_enabled": r.config.is_enabled,
                    "advertised_tools": [t.name for t in r.advertised_tools],
                }
                for r in records
            ],
        }


def register_mcp_tools(tool_registry: ToolRegistry, mcp_registry: McpServerRegistry) -> list[str]:
    """Register MCP inspection tools into ToolRegistry."""
    tool = McpListServersTool(mcp_registry)
    tool_registry.register(tool)
    return [tool.name]
