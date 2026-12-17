"""Wave 1 Governed HTTP/REST API Tool with SSRF Protection and XML Fencing."""

from __future__ import annotations

from typing import Any, Literal, Optional
import httpx
from pydantic import BaseModel, Field

from backend.app.core.security_scrubber import scrub_secrets
from backend.app.models.agent import RiskLevel
from backend.app.research.policy import DomainPolicy, validate_url_against_ssrf
from backend.app.tools.base import BaseTool
from backend.app.tools.registry import ToolRegistry


class HttpRequestArgs(BaseModel):
    method: Literal["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"] = Field(
        default="GET", description="HTTP method"
    )
    url: str = Field(..., min_length=8, description="Target https:// or http:// URL")
    headers: dict[str, str] = Field(default_factory=dict, description="Optional HTTP request headers")
    json_body: Optional[dict[str, Any]] = Field(default=None, description="Optional JSON payload")
    timeout_seconds: float = Field(default=15.0, ge=1.0, le=60.0)


class HttpRequestTool(BaseTool):
    name = "http_request"
    description = "Execute an SSRF-guarded HTTP/REST/GraphQL request with XML-fenced output."
    risk_level = RiskLevel.CONTROLLED
    category = "13 API & MCP"
    args_schema = HttpRequestArgs

    def get_risk_level(self, raw_args: dict[str, Any]) -> RiskLevel:
        method = str(raw_args.get("method", "GET")).upper()
        if method in ("GET", "HEAD"):
            return RiskLevel.CONTROLLED
        return RiskLevel.SENSITIVE

    async def execute(
        self,
        url: str,
        method: str = "GET",
        headers: Optional[dict[str, str]] = None,
        json_body: Optional[dict[str, Any]] = None,
        timeout_seconds: float = 15.0,
        **kwargs: Any,
    ) -> dict[str, Any]:
        validated_url = validate_url_against_ssrf(url, DomainPolicy())
        async with httpx.AsyncClient(timeout=timeout_seconds, follow_redirects=False) as client:
            resp = await client.request(
                method=method.upper(),
                url=validated_url,
                headers=headers or {},
                json=json_body,
            )

        body_preview = scrub_secrets(resp.text[:4000])
        fenced = f'<untrusted_web_evidence url="{validated_url}" status="{resp.status_code}">\n{body_preview}\n</untrusted_web_evidence>'
        return {
            "url": validated_url,
            "method": method.upper(),
            "status_code": resp.status_code,
            "fenced_body": fenced,
        }


def register_http_tools(registry: ToolRegistry) -> list[str]:
    tool = HttpRequestTool()
    registry.register(tool)
    return [tool.name]
