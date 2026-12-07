"""Managed HTTP client lifecycle and SSRF-safe bounded streaming helpers."""

from __future__ import annotations

import contextlib
from dataclasses import dataclass
from typing import Any, Callable, Optional
import httpx

DEFAULT_WEB_HEADERS: dict[str, str] = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

_shared_client: Optional[httpx.AsyncClient] = None


def get_shared_async_client() -> httpx.AsyncClient:
    """Return a shared pooled AsyncClient for outbound HTTP calls."""
    global _shared_client
    if _shared_client is None or _shared_client.is_closed:
        _shared_client = httpx.AsyncClient(
            timeout=20.0,
            follow_redirects=False,
            headers=DEFAULT_WEB_HEADERS,
            limits=httpx.Limits(max_connections=32, max_keepalive_connections=16),
        )
    return _shared_client


async def close_shared_async_client() -> None:
    """Close the shared AsyncClient during application shutdown."""
    global _shared_client
    if _shared_client is not None and not _shared_client.is_closed:
        await _shared_client.aclose()
    _shared_client = None


@dataclass
class SsrfStreamResult:
    final_url: str
    status_code: int
    headers: dict[str, str]
    body: bytes


async def safe_ssrf_fetch_stream(
    url: str,
    *,
    policy: Any,
    validate_fn: Callable[[str, Any], str],
    security_exc_cls: type[Exception],
    headers: Optional[dict[str, str]] = None,
    async_client_cls: type[httpx.AsyncClient] = httpx.AsyncClient,
    client: Optional[httpx.AsyncClient] = None,
    require_ok_status: bool = False,
    chunk_sink: Optional[Callable[[bytes], None]] = None,
    size_error_prefix: str = "Response size exceeded max limit",
) -> SsrfStreamResult:
    """
    Perform an SSRF-checked HTTP GET following redirects manually with byte-limit enforcement.

    If `chunk_sink` is provided, bytes are streamed directly to it and `result.body` is empty.
    """
    current_url = validate_fn(url, policy)
    redirect_count = 0
    buffer = bytearray()
    total_bytes = 0
    req_headers = headers or DEFAULT_WEB_HEADERS

    @contextlib.asynccontextmanager
    async def _borrow_client():
        if client is not None:
            yield client
        else:
            async with async_client_cls(
                timeout=policy.timeout_seconds,
                follow_redirects=False,
                headers=req_headers,
            ) as owned:
                yield owned

    async with _borrow_client() as active_client:
        while True:
            validate_fn(current_url, policy)
            stream_kwargs = (
                {"headers": req_headers, "timeout": policy.timeout_seconds}
                if client is not None
                else {}
            )
            async with active_client.stream("GET", current_url, **stream_kwargs) as resp:
                if getattr(resp, "is_redirect", False):
                    redirect_count += 1
                    if redirect_count > policy.max_redirects:
                        raise security_exc_cls(
                            f"Too many redirects ({redirect_count} > {policy.max_redirects}) for URL '{url}'."
                        )
                    location = resp.headers.get("location")
                    if not location:
                        raise security_exc_cls("Redirect encountered without Location header.")
                    current_url = str(httpx.URL(current_url).join(location))
                    continue

                if require_ok_status and resp.status_code != 200:
                    raise RuntimeError(f"Download failed with HTTP status {resp.status_code}.")

                async for chunk in resp.aiter_bytes():
                    total_bytes += len(chunk)
                    if total_bytes > policy.max_response_bytes:
                        raise security_exc_cls(
                            f"{size_error_prefix} ({total_bytes} > {policy.max_response_bytes} bytes)."
                        )
                    if chunk_sink is not None:
                        chunk_sink(chunk)
                    else:
                        buffer.extend(chunk)

                return SsrfStreamResult(
                    final_url=current_url,
                    status_code=resp.status_code,
                    headers={str(k).lower(): str(v) for k, v in resp.headers.items()},
                    body=bytes(buffer),
                )
