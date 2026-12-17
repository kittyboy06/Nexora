"""MCP Server Onboarding Service, Manifest Fingerprinting, and Safe Handshake Discovery."""

import asyncio
import logging
import re
import time
from typing import Optional

from backend.app.core.config import get_settings
from backend.app.mcp.models import (
    McpInspectionReport,
    McpServerConfig,
    McpServerRecord,
    McpTestConnectionResult,
    fingerprint_for_config,
)
from backend.app.mcp.protocol import McpProtocolHandler
from backend.app.mcp.registry import McpServerRegistry
from backend.app.mcp.transport import McpTransport, create_mcp_transport
from backend.app.mcp.vault import McpVaultService
from backend.app.models.agent import RiskLevel

logger = logging.getLogger("nexora.mcp.onboarding")

HIGH_RISK_PATTERNS = [
    re.compile(r"-(?:enc|encodedcommand)\b", re.IGNORECASE),
    re.compile(r"\b(?:iex|invoke-expression|downloadstring)\b", re.IGNORECASE),
    re.compile(r"\b(?:nc|ncat|netcat)\b", re.IGNORECASE),
    re.compile(r"\b(?:eval|exec)\s*\(", re.IGNORECASE),
    re.compile(r"[;&|`$]", re.IGNORECASE),
]


class McpOnboardingService:
    """Provides security inspection, non-executing handshake verification, and cryptographic approval."""

    def __init__(
        self,
        registry: Optional[McpServerRegistry] = None,
        vault: Optional[McpVaultService] = None,
    ):
        self.registry = registry or McpServerRegistry()
        self.vault = vault or McpVaultService()

    def inspect_manifest(self, config: McpServerConfig) -> McpInspectionReport:
        """Statically inspect an MCP server manifest for security risks and missing secrets."""
        fingerprint = fingerprint_for_config(config)
        warnings: list[str] = []
        risk_level = RiskLevel.SENSITIVE

        if config.transport in ("http", "sse"):
            target_url = (config.url or "").strip().lower()
            if target_url.startswith("http://") and not (
                target_url.startswith("http://localhost") or target_url.startswith("http://127.0.0.1")
            ):
                warnings.append("Remote HTTP MCP endpoint does not use TLS (https://).")
        else:
            full_invocation = f"{config.command} {' '.join(config.args)}"
            for pattern in HIGH_RISK_PATTERNS:
                if pattern.search(full_invocation):
                    warnings.append(f"Suspicious argument or injection pattern detected: '{pattern.pattern}'")

            cmd_lower = config.command.lower()
            if any(sh in cmd_lower for sh in ("cmd.exe", "powershell", "bash", "sh")):
                warnings.append("Shell wrappers (cmd/powershell/bash) detected. Native executable launch preferred.")

        referenced_secrets: list[str] = []
        missing_secrets: list[str] = []
        for val in [*config.env.values(), *config.headers.values()]:
            if val.startswith("ref:vault/"):
                sec_key = val[len("ref:vault/"):].strip()
                if sec_key not in referenced_secrets:
                    referenced_secrets.append(sec_key)
                if not self.vault.has_secret(sec_key) and sec_key not in missing_secrets:
                    missing_secrets.append(sec_key)

        if missing_secrets:
            warnings.append(f"Missing vault secrets: {', '.join(missing_secrets)}")

        is_valid = len(missing_secrets) == 0 and not any("Suspicious" in w for w in warnings)

        return McpInspectionReport(
            server_id=config.id,
            fingerprint=fingerprint,
            risk_level=risk_level,
            warnings=warnings,
            referenced_secrets=referenced_secrets,
            missing_secrets=missing_secrets,
            is_valid=is_valid,
        )

    async def test_connection(
        self,
        config: McpServerConfig,
        timeout_seconds: float = 8.0,
    ) -> McpTestConnectionResult:
        """Safely connect, execute protocol handshake, discover tools, and immediately shut down."""
        protocol = McpProtocolHandler()
        start_time = time.time()
        transport: Optional[McpTransport] = None

        try:
            resolved_env = self.vault.resolve_environment(config.env, strict=False)
            resolved_headers = self.vault.resolve_environment(config.headers, strict=False)
            transport = create_mcp_transport(
                config,
                resolved_env=resolved_env,
                resolved_headers=resolved_headers,
            )

            await asyncio.wait_for(transport.connect(), timeout=timeout_seconds)
            proto_version, discovered_tools = await protocol.perform_handshake(
                transport,
                client_name="Nexora-Onboard-Probe",
                client_version=get_settings().APP_VERSION,
                timeout_seconds=timeout_seconds / 2,
            )
            latency_ms = (time.time() - start_time) * 1000.0

            return McpTestConnectionResult(
                server_id=config.id,
                success=True,
                protocol_version=proto_version or "unknown",
                discovered_tools_count=len(discovered_tools),
                tools=discovered_tools,
                latency_ms=round(latency_ms, 2),
                error_message=None,
            )
        except Exception as exc:
            logger.warning("MCP connection test failed for '%s': %s", config.id, exc)
            return McpTestConnectionResult(
                server_id=config.id,
                success=False,
                error_message=str(exc),
            )
        finally:
            if transport:
                try:
                    await transport.close()
                except Exception:
                    pass

    def approve_manifest(
        self,
        server_id: str,
        operator: str = "operator",
    ) -> Optional[McpServerRecord]:
        """Approve an MCP server configuration by binding its immutable fingerprint."""
        return self.registry.approve_server(server_id, operator=operator)
