"""Vault-backed GitHub Pull Request tools using httpx and McpVaultService."""

from typing import Any, Optional
import httpx
from pydantic import BaseModel, Field

from backend.app.mcp.vault import McpVaultKeyNotFoundError, McpVaultService
from backend.app.models.agent import RiskLevel
from backend.app.research.policy import validate_url_against_ssrf
from backend.app.tools.base import BaseTool


class GithubGetPrArgs(BaseModel):
    owner: str = Field(..., min_length=1, description="GitHub repository owner or organization")
    repo: str = Field(..., min_length=1, description="GitHub repository name")
    pr_number: int = Field(..., ge=1, description="Pull Request number")


class GithubPostPrCommentArgs(BaseModel):
    owner: str = Field(..., min_length=1, description="GitHub repository owner or organization")
    repo: str = Field(..., min_length=1, description="GitHub repository name")
    pr_number: int = Field(..., ge=1, description="Pull Request number")
    body: str = Field(..., min_length=1, max_length=65536, description="Comment Markdown body")


def _build_github_headers(vault: McpVaultService, require_token: bool) -> dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "NEXORA-Connector/1.0",
    }
    try:
        token = vault.get_secret("github_token")
    except McpVaultKeyNotFoundError:
        token = ""
    if not token:
        if require_token:
            raise PermissionError("Missing 'github_token' in McpVaultService. Configure a GitHub PAT in the vault first.")
        return headers
    headers["Authorization"] = f"Bearer {token}"
    return headers


class GithubGetPrTool(BaseTool):
    """Fetch metadata and diff summary for a GitHub Pull Request."""

    name = "github_get_pr"
    description = "Fetch metadata, state, and changed files summary for a GitHub Pull Request via GitHub REST API."
    risk_level = RiskLevel.CONTROLLED
    args_schema = GithubGetPrArgs

    def __init__(self, vault: McpVaultService, api_base: str = "https://api.github.com") -> None:
        self.vault = vault
        self.api_base = api_base.rstrip("/")

    async def execute(self, owner: str, repo: str, pr_number: int, **kwargs: Any) -> dict[str, Any]:
        url = f"{self.api_base}/repos/{owner.strip()}/{repo.strip()}/pulls/{pr_number}"
        validate_url_against_ssrf(url)
        headers = _build_github_headers(self.vault, require_token=False)
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(url, headers=headers)
            resp.raise_for_status()
            data = resp.json()
        return {
            "number": data.get("number"),
            "title": data.get("title"),
            "state": data.get("state"),
            "user": (data.get("user") or {}).get("login"),
            "changed_files": data.get("changed_files"),
            "additions": data.get("additions"),
            "deletions": data.get("deletions"),
            "html_url": data.get("html_url"),
            "body": (data.get("body") or "")[:4000],
        }


class GithubPostPrCommentTool(BaseTool):
    """Post a review comment on a GitHub Pull Request (requires vault github_token and Tier-2 approval)."""

    name = "github_post_pr_comment"
    description = "Post a comment on a GitHub Pull Request using the vaulted github_token (Requires approval)."
    risk_level = RiskLevel.SENSITIVE
    args_schema = GithubPostPrCommentArgs

    def __init__(self, vault: McpVaultService, api_base: str = "https://api.github.com") -> None:
        self.vault = vault
        self.api_base = api_base.rstrip("/")

    async def execute(self, owner: str, repo: str, pr_number: int, body: str, **kwargs: Any) -> dict[str, Any]:
        url = f"{self.api_base}/repos/{owner.strip()}/{repo.strip()}/issues/{pr_number}/comments"
        validate_url_against_ssrf(url)
        headers = _build_github_headers(self.vault, require_token=True)
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(url, headers=headers, json={"body": body})
            resp.raise_for_status()
            data = resp.json()
        return {
            "id": data.get("id"),
            "html_url": data.get("html_url"),
            "created_at": data.get("created_at"),
            "status": "comment_posted",
        }
