"""Vault-backed External Connector Tools (GitHub & Email)."""

from backend.app.mcp.vault import McpVaultService
from backend.app.tools.connectors.email_tools import EmailListInboxTool, EmailSendTool
from backend.app.tools.connectors.github_tools import GithubGetPrTool, GithubPostPrCommentTool
from backend.app.tools.registry import ToolRegistry


def register_connector_tools(registry: ToolRegistry, vault: McpVaultService) -> list[str]:
    """Register GitHub and Email connector tools into ToolRegistry."""
    tools = [
        GithubGetPrTool(vault),
        GithubPostPrCommentTool(vault),
        EmailListInboxTool(vault),
        EmailSendTool(vault),
    ]
    for tool in tools:
        registry.register(tool)
    return [t.name for t in tools]


__all__ = [
    "GithubGetPrTool",
    "GithubPostPrCommentTool",
    "EmailListInboxTool",
    "EmailSendTool",
    "register_connector_tools",
]
