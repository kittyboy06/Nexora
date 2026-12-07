"""JSON-RPC 2.0 Protocol Framing, Handshake Negotiation, and Message Dispatch."""

import asyncio
import logging
from typing import Any, Optional

from backend.app.mcp.models import McpToolDefinition

logger = logging.getLogger("nexora.mcp.protocol")

LATEST_PROTOCOL_VERSION = "2024-11-05"
SUPPORTED_PROTOCOL_VERSIONS = ["2024-11-05", "2024-10-07"]


class McpProtocolError(Exception):
    """Raised when an MCP server returns a JSON-RPC error response."""

    def __init__(self, code: int, message: str, data: Optional[Any] = None):
        super().__init__(f"MCP Error [{code}]: {message}")
        self.code = code
        self.message = message
        self.data = data


class McpProtocolHandler:
    """Encapsulates JSON-RPC 2.0 framing and standard MCP specification workflows."""

    def __init__(self):
        self._id_counter = 0

    def next_id(self) -> int:
        """Generate monotonically increasing request ID."""
        self._id_counter += 1
        return self._id_counter

    def build_request(
        self, method: str, params: Optional[dict[str, Any]] = None, req_id: Optional[int] = None
    ) -> tuple[int, dict[str, Any]]:
        """Construct a JSON-RPC 2.0 request frame."""
        msg_id = req_id if req_id is not None else self.next_id()
        msg: dict[str, Any] = {
            "jsonrpc": "2.0",
            "id": msg_id,
            "method": method,
        }
        if params is not None:
            msg["params"] = params
        return msg_id, msg

    def build_notification(
        self, method: str, params: Optional[dict[str, Any]] = None
    ) -> dict[str, Any]:
        """Construct a JSON-RPC 2.0 notification frame without an ID."""
        msg: dict[str, Any] = {
            "jsonrpc": "2.0",
            "method": method,
        }
        if params is not None:
            msg["params"] = params
        return msg

    def build_initialize(
        self, client_name: str = "Nexora", client_version: str = "0.1.0"
    ) -> tuple[int, dict[str, Any]]:
        """Build standard MCP 'initialize' handshake request."""
        params = {
            "protocolVersion": LATEST_PROTOCOL_VERSION,
            "capabilities": {
                "tools": {},
            },
            "clientInfo": {
                "name": client_name,
                "version": client_version,
            },
        }
        return self.build_request("initialize", params)

    def build_initialized(self) -> dict[str, Any]:
        """Build standard MCP 'notifications/initialized' notification."""
        return self.build_notification("notifications/initialized")

    def build_tools_list(self) -> tuple[int, dict[str, Any]]:
        """Build 'tools/list' request to discover advertised server tools."""
        return self.build_request("tools/list", {})

    def build_tools_call(self, tool_name: str, arguments: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Build 'tools/call' request to execute an advertised tool."""
        params = {
            "name": tool_name,
            "arguments": arguments,
        }
        return self.build_request("tools/call", params)

    def build_ping(self) -> tuple[int, dict[str, Any]]:
        """Build 'ping' request for latency measurement and health check."""
        return self.build_request("ping", {})

    def parse_response(self, response: dict[str, Any], expected_id: Optional[int] = None) -> Any:
        """Validate JSON-RPC framing and extract result or raise McpProtocolError."""
        if not isinstance(response, dict):
            raise McpProtocolError(-32600, "Invalid Response: payload is not a JSON object")

        if response.get("jsonrpc") != "2.0":
            logger.warning("MCP response missing or invalid jsonrpc version: %s", response)

        resp_id = response.get("id")
        if expected_id is not None and resp_id != expected_id:
            logger.warning("Mismatched response ID: expected %s, got %s", expected_id, resp_id)

        if "error" in response:
            err = response["error"]
            if isinstance(err, dict):
                raise McpProtocolError(
                    code=err.get("code", -32000),
                    message=err.get("message", "Unknown server error"),
                    data=err.get("data"),
                )
            raise McpProtocolError(-32000, str(err))

        return response.get("result")

    async def send_and_receive(
        self,
        transport: Any,
        request_id: int,
        message: dict[str, Any],
        timeout_seconds: float,
    ) -> Any:
        """Send JSON-RPC request and read responses (skipping notifications) until matching ID arrives."""
        await transport.send_message(message)
        deadline = asyncio.get_running_loop().time() + timeout_seconds
        while True:
            remaining = max(0.05, deadline - asyncio.get_running_loop().time())
            resp = await asyncio.wait_for(transport.receive_message(), timeout=remaining)
            if resp is None:
                raise McpProtocolError(-32000, "MCP server closed connection unexpectedly.")
            if isinstance(resp, dict) and resp.get("id") is None and "method" in resp:
                logger.debug("Ignoring MCP notification during request %s: %s", request_id, resp.get("method"))
                continue
            return self.parse_response(resp, expected_id=request_id)

    async def perform_handshake(
        self,
        transport: Any,
        *,
        client_name: str = "Nexora",
        client_version: str = "0.1.0",
        timeout_seconds: float = 10.0,
    ) -> tuple[Optional[str], list[McpToolDefinition]]:
        """Execute initialize -> notifications/initialized -> tools/list handshake."""
        init_id, init_msg = self.build_initialize(
            client_name=client_name,
            client_version=client_version,
        )
        init_result = await self.send_and_receive(transport, init_id, init_msg, timeout_seconds)
        protocol_version = init_result.get("protocolVersion") if isinstance(init_result, dict) else None

        await transport.send_message(self.build_initialized())

        tools_id, tools_msg = self.build_tools_list()
        tools_result = await self.send_and_receive(transport, tools_id, tools_msg, timeout_seconds)

        discovered: list[McpToolDefinition] = []
        raw_tools = tools_result.get("tools", []) if isinstance(tools_result, dict) else []
        for t in raw_tools:
            if isinstance(t, dict):
                discovered.append(
                    McpToolDefinition(
                        name=t.get("name", ""),
                        description=t.get("description", ""),
                        input_schema=t.get("inputSchema", {}),
                    )
                )
        return protocol_version, discovered
