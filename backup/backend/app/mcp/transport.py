"""MCP Transport Abstractions and Subprocess Stdio Transport."""

from abc import ABC, abstractmethod
import asyncio
import json
import logging
import os
from typing import Any, Optional
import httpx

logger = logging.getLogger("nexora.mcp.transport")


class McpTransportError(Exception):
    """Raised when an error occurs during transport communication or process management."""
    pass


class McpTransport(ABC):
    """Abstract base class for MCP client transports."""

    @abstractmethod
    async def connect(self) -> None:
        """Establish transport connection or spawn child process."""
        pass

    @abstractmethod
    async def send_message(self, message: dict[str, Any]) -> None:
        """Serialize and send a JSON-RPC message."""
        pass

    @abstractmethod
    async def receive_message(self) -> Optional[dict[str, Any]]:
        """Read and parse the next JSON-RPC message, or None on EOF."""
        pass

    @abstractmethod
    async def close(self) -> None:
        """Gracefully terminate transport and release resources."""
        pass

    @property
    @abstractmethod
    def is_connected(self) -> bool:
        """Whether the transport is currently connected and active."""
        pass


class StdioTransport(McpTransport):
    """MCP transport communicating over standard input/output pipes of a spawned subprocess."""

    def __init__(
        self,
        command: str,
        args: Optional[list[str]] = None,
        env: Optional[dict[str, str]] = None,
        working_dir: Optional[str] = None,
    ):
        self.command = command
        self.args = args or []
        self.env = env or {}
        self.working_dir = working_dir
        self._process: Optional[asyncio.subprocess.Process] = None
        self._stderr_task: Optional[asyncio.Task] = None
        self._closed = False

    @property
    def is_connected(self) -> bool:
        return self._process is not None and self._process.returncode is None and not self._closed

    async def connect(self) -> None:
        """Spawn child process with tokenized arguments and redirected pipes."""
        if self.is_connected:
            return

        # Prepare environment inheriting minimal required system variables + vault overrides
        full_env = dict(os.environ)
        full_env.update(self.env)

        logger.info(
            "Spawning MCP stdio server: command='%s', args=%s, cwd='%s'",
            self.command,
            self.args,
            self.working_dir,
        )

        try:
            self._process = await asyncio.create_subprocess_exec(
                self.command,
                *self.args,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=full_env,
                cwd=self.working_dir,
            )
            self._closed = False
            # Start background stderr consumer to prevent pipe clogging
            self._stderr_task = asyncio.create_task(self._consume_stderr())
        except Exception as e:
            logger.error("Failed to spawn MCP server process '%s': %s", self.command, e)
            raise McpTransportError(f"Failed to spawn MCP server process: {e}") from e

    async def _consume_stderr(self) -> None:
        """Consume child process stderr in background and log diagnostics."""
        if not self._process or not self._process.stderr:
            return
        try:
            while not self._process.stderr.at_eof():
                line = await self._process.stderr.readline()
                if line:
                    decoded = line.decode("utf-8", errors="replace").strip()
                    if decoded:
                        logger.debug("[MCP %s stderr] %s", self.command, decoded)
        except asyncio.CancelledError:
            pass
        except Exception as e:
            logger.debug("Stderr stream closed for %s: %s", self.command, e)

    async def send_message(self, message: dict[str, Any]) -> None:
        """Send line-delimited JSON-RPC message to process stdin."""
        if not self.is_connected or not self._process or not self._process.stdin:
            raise McpTransportError("Cannot send message: MCP server process is not connected.")

        try:
            payload = json.dumps(message, separators=(",", ":")) + "\n"
            self._process.stdin.write(payload.encode("utf-8"))
            await self._process.stdin.drain()
        except Exception as e:
            logger.error("Failed to write to MCP server stdin: %s", e)
            raise McpTransportError(f"Error writing to MCP server pipe: {e}") from e

    async def receive_message(self) -> Optional[dict[str, Any]]:
        """Read next line-delimited JSON-RPC message from process stdout."""
        if not self._process or not self._process.stdout:
            return None

        while True:
            line = await self._process.stdout.readline()
            if not line:
                # EOF reached
                return None

            text = line.decode("utf-8", errors="replace").strip()
            if not text:
                continue

            try:
                return json.loads(text)
            except json.JSONDecodeError as e:
                logger.warning("Ignored non-JSON line from MCP stdout: '%s' (%s)", text[:100], e)
                continue

    async def close(self) -> None:
        """Gracefully terminate child process and close pipes."""
        self._closed = True
        if self._stderr_task:
            self._stderr_task.cancel()
            self._stderr_task = None

        if not self._process:
            return

        proc = self._process
        self._process = None

        if proc.returncode is not None:
            return

        try:
            if proc.stdin and not proc.stdin.is_closing():
                proc.stdin.close()
                await proc.stdin.wait_closed()
        except Exception:
            pass

        try:
            proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), timeout=2.0)
            except asyncio.TimeoutError:
                logger.warning("MCP server process did not terminate gracefully; killing PID %s", proc.pid)
                proc.kill()
                await proc.wait()
        except Exception as e:
            logger.debug("Error while closing MCP server process: %s", e)


class HttpTransport(McpTransport):
    """MCP transport over Streamable HTTP / JSON-RPC + SSE responses."""

    def __init__(
        self,
        url: str,
        headers: Optional[dict[str, str]] = None,
        timeout_seconds: float = 30.0,
    ):
        self.url = url.strip()
        self.headers = dict(headers or {})
        self.timeout_seconds = timeout_seconds
        self._client: Optional[httpx.AsyncClient] = None
        self._session_id: Optional[str] = None
        self._recv_queue: asyncio.Queue[Optional[dict[str, Any]]] = asyncio.Queue()
        self._closed = False

    @property
    def is_connected(self) -> bool:
        return self._client is not None and not self._closed

    async def connect(self) -> None:
        if self.is_connected:
            return
        self._closed = False
        self._client = httpx.AsyncClient(timeout=httpx.Timeout(self.timeout_seconds))

    async def send_message(self, message: dict[str, Any]) -> None:
        if not self.is_connected or self._client is None:
            raise McpTransportError("Cannot send message: HTTP MCP transport is not connected.")

        req_headers = {
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
            **self.headers,
        }
        if self._session_id:
            req_headers["Mcp-Session-Id"] = self._session_id

        try:
            resp = await self._client.post(self.url, json=message, headers=req_headers)
        except Exception as e:
            raise McpTransportError(f"HTTP MCP request failed: {e}") from e

        if resp.status_code >= 400:
            snippet = resp.text[:250].strip()
            raise McpTransportError(f"HTTP MCP server returned {resp.status_code}: {snippet}")

        session_hdr = resp.headers.get("Mcp-Session-Id") or resp.headers.get("mcp-session-id")
        if session_hdr:
            self._session_id = session_hdr.strip()

        if resp.status_code == 202 or not resp.content:
            return

        content_type = (resp.headers.get("content-type") or "").lower()
        if "text/event-stream" in content_type:
            for line in resp.text.splitlines():
                stripped = line.strip()
                if stripped.startswith("data:"):
                    payload_str = stripped[len("data:"):].strip()
                    if not payload_str or payload_str == "[DONE]":
                        continue
                    try:
                        parsed = json.loads(payload_str)
                        if isinstance(parsed, dict):
                            await self._recv_queue.put(parsed)
                    except json.JSONDecodeError:
                        logger.warning("Ignored malformed SSE data from HTTP MCP: %s", payload_str[:100])
            return

        try:
            parsed = resp.json()
        except Exception as e:
            raise McpTransportError(f"Invalid JSON from HTTP MCP server: {e}") from e

        if isinstance(parsed, dict):
            await self._recv_queue.put(parsed)
        elif isinstance(parsed, list):
            for item in parsed:
                if isinstance(item, dict):
                    await self._recv_queue.put(item)

    async def receive_message(self) -> Optional[dict[str, Any]]:
        if self._closed and self._recv_queue.empty():
            return None
        return await self._recv_queue.get()

    async def close(self) -> None:
        self._closed = True
        if self._client is not None:
            try:
                await self._client.aclose()
            except Exception:
                pass
            self._client = None
        while not self._recv_queue.empty():
            try:
                self._recv_queue.get_nowait()
            except asyncio.QueueEmpty:
                break


def create_mcp_transport(
    config: Any,
    resolved_env: Optional[dict[str, str]] = None,
    resolved_headers: Optional[dict[str, str]] = None,
) -> McpTransport:
    """Instantiate the appropriate McpTransport for a server config."""
    transport_kind = getattr(config, "transport", "stdio")
    if transport_kind in ("http", "sse"):
        return HttpTransport(
            url=str(getattr(config, "url", "") or ""),
            headers=resolved_headers or {},
        )
    return StdioTransport(
        command=getattr(config, "command", ""),
        args=getattr(config, "args", []) or [],
        env=resolved_env or {},
        working_dir=getattr(config, "working_dir", None),
    )
