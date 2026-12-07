"""MCP Client Session Engine and Idle Connection Pool."""

import asyncio
from datetime import datetime, timezone
import logging
import time
from typing import Any, Optional

from backend.app.core.config import get_settings
from backend.app.mcp.models import (
    McpServerRecord,
    McpServerStatus,
    fingerprint_for_config,
)
from backend.app.mcp.protocol import McpProtocolError, McpProtocolHandler
from backend.app.mcp.registry import McpServerRegistry
from backend.app.mcp.transport import McpTransport, create_mcp_transport
from backend.app.mcp.vault import McpVaultService

logger = logging.getLogger("nexora.mcp.session")


class McpSecurityError(Exception):
    """Raised when an unapproved server attempts execution or security policy is violated."""


class McpClientSession:
    """Manages an active connection session, protocol handshake, and tool dispatch to an MCP server."""

    def __init__(
        self,
        record: McpServerRecord,
        vault: McpVaultService,
        transport: Optional[McpTransport] = None,
        idle_timeout_seconds: float = 600.0,
    ):
        self.record = record
        self.vault = vault
        self.transport = transport
        self.idle_timeout_seconds = idle_timeout_seconds

        self._protocol = McpProtocolHandler()
        self._lock = asyncio.Lock()
        self._last_active_at = time.time()
        self._idle_task: Optional[asyncio.Task[Any]] = None

    @property
    def is_connected(self) -> bool:
        return (
            self.record.status == McpServerStatus.CONNECTED
            and self.transport is not None
            and self.transport.is_connected
        )

    async def _connect_locked(self) -> None:
        """Establish connection and run handshake while caller already holds `self._lock`."""
        if self.is_connected:
            return

        if not self.record.config.is_approved:
            raise McpSecurityError(
                f"Cannot connect to MCP server '{self.record.config.id}': Launch configuration is not approved by operator."
            )

        current_fp = fingerprint_for_config(self.record.config)
        if self.record.approved_fingerprint and self.record.approved_fingerprint != current_fp:
            self.record.config.is_approved = False
            self.record.status = McpServerStatus.DISCOVERED
            raise McpSecurityError(
                f"Cannot connect to MCP server '{self.record.config.id}': Launch configuration has been modified since approval (fingerprint mismatch). Re-authorization required."
            )

        if not self.record.config.is_enabled:
            raise McpSecurityError(
                f"Cannot connect to MCP server '{self.record.config.id}': Server is disabled by operator policy."
            )

        logger.info("Connecting to MCP server '%s'...", self.record.config.id)
        try:
            if self.transport is None:
                resolved_env = self.vault.resolve_environment(self.record.config.env, strict=True)
                resolved_headers = self.vault.resolve_environment(self.record.config.headers, strict=True)
                self.transport = create_mcp_transport(
                    self.record.config,
                    resolved_env=resolved_env,
                    resolved_headers=resolved_headers,
                )

            await self.transport.connect()
            proto_ver, discovered_tools = await self._protocol.perform_handshake(
                self.transport,
                client_name="Nexora",
                client_version=get_settings().APP_VERSION,
                timeout_seconds=10.0,
            )
            self.record.protocol_version = proto_ver
            self.record.advertised_tools = discovered_tools
            self.record.status = McpServerStatus.CONNECTED
            self.record.last_connected_at = datetime.now(timezone.utc).isoformat()
            self.record.last_error = None
            self._last_active_at = time.time()

            if self._idle_task is None or self._idle_task.done():
                self._idle_task = asyncio.create_task(self._monitor_idle())

            logger.info(
                "Connected to MCP server '%s' (v%s, %d tools advertised).",
                self.record.config.id,
                self.record.protocol_version,
                len(self.record.advertised_tools),
            )
        except Exception as exc:
            self.record.status = McpServerStatus.ERROR
            self.record.last_error = str(exc)
            logger.error("Connection failed for MCP server '%s': %s", self.record.config.id, exc)
            if self.transport:
                await self.transport.close()
            raise

    async def connect(self) -> None:
        """Establish transport connection, execute protocol handshake, and discover capabilities."""
        async with self._lock:
            await self._connect_locked()

    async def _monitor_idle(self) -> None:
        """Background coroutine that shuts down idle transport after timeout."""
        try:
            while self.is_connected:
                await asyncio.sleep(15.0)
                idle_duration = time.time() - self._last_active_at
                if idle_duration >= self.idle_timeout_seconds:
                    logger.info(
                        "MCP server '%s' reached idle timeout (%.1f s); cleanly shutting down process.",
                        self.record.config.id,
                        idle_duration,
                    )
                    await self.disconnect()
                    break
        except asyncio.CancelledError:
            pass

    async def call_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        timeout_seconds: float = 30.0,
    ) -> Any:
        """Invoke an advertised tool on the remote server with timeout enforcement."""
        async with self._lock:
            if not self.is_connected:
                await self._connect_locked()
            self._last_active_at = time.time()
            req_id, call_msg = self._protocol.build_tools_call(tool_name, arguments)

            try:
                return await self._protocol.send_and_receive(
                    self.transport, req_id, call_msg, timeout_seconds
                )
            except (asyncio.TimeoutError, TimeoutError):
                logger.error("Tool '%s' on server '%s' timed out after %.1f s", tool_name, self.record.config.id, timeout_seconds)
                raise McpProtocolError(-32000, f"Tool execution timed out after {timeout_seconds}s")
            except Exception as exc:
                logger.error("Tool execution failed on MCP server '%s': %s", self.record.config.id, exc)
                raise

    async def ping(self) -> float:
        """Send JSON-RPC ping request and measure roundtrip latency in milliseconds."""
        async with self._lock:
            if not self.is_connected:
                await self._connect_locked()
            self._last_active_at = time.time()
            req_id, ping_msg = self._protocol.build_ping()
            start = time.perf_counter()
            await self._protocol.send_and_receive(self.transport, req_id, ping_msg, 5.0)
            latency_ms = (time.perf_counter() - start) * 1000.0
            self.record.ping_latency_ms = round(latency_ms, 2)
            return self.record.ping_latency_ms

    async def disconnect(self) -> None:
        """Cleanly close connection and terminate server subprocess."""
        idle_task = self._idle_task
        self._idle_task = None
        if idle_task and idle_task is not asyncio.current_task():
            idle_task.cancel()
            try:
                await idle_task
            except asyncio.CancelledError:
                pass

        async with self._lock:
            if self.transport:
                await self.transport.close()
            self.record.status = McpServerStatus.STOPPED
            logger.info("Disconnected MCP server '%s'.", self.record.config.id)


class McpSessionPool:
    """Manages active McpClientSession instances and idle pooling across all registered servers."""

    def __init__(
        self,
        registry: McpServerRegistry,
        vault: McpVaultService,
        idle_timeout_seconds: float = 600.0,
    ):
        self.registry = registry
        self.vault = vault
        self.idle_timeout_seconds = idle_timeout_seconds
        self._sessions: dict[str, McpClientSession] = {}

    def get_session(self, server_id: str) -> Optional[McpClientSession]:
        """Retrieve existing active session for a server."""
        return self._sessions.get(server_id)

    def get_or_create_session(
        self,
        server_id: str,
        transport: Optional[McpTransport] = None,
    ) -> McpClientSession:
        """Retrieve or instantiate a session for a registered server."""
        if server_id in self._sessions:
            sess = self._sessions[server_id]
            if transport is not None and sess.transport is not transport:
                sess.transport = transport
            return sess

        record = self.registry.get_server(server_id)
        if not record:
            raise ValueError(f"MCP server '{server_id}' is not registered.")

        session = McpClientSession(
            record=record,
            vault=self.vault,
            transport=transport,
            idle_timeout_seconds=self.idle_timeout_seconds,
        )
        self._sessions[server_id] = session
        return session

    async def disconnect_server(self, server_id: str) -> None:
        """Disconnect and evict a server session."""
        session = self._sessions.pop(server_id, None)
        if session:
            await session.disconnect()
            self.registry.update_runtime_state(server_id, status=McpServerStatus.STOPPED)

    async def disconnect_all(self) -> None:
        """Cleanly disconnect all active server sessions (e.g. during shutdown)."""
        logger.info("Closing all active MCP server sessions (%d active)...", len(self._sessions))
        for sid, session in list(self._sessions.items()):
            try:
                await session.disconnect()
            except Exception as exc:
                logger.warning("Error disconnecting MCP server '%s': %s", sid, exc)
        self._sessions.clear()
