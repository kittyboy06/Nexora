"""Shared async/thread streaming and subprocess execution helpers."""

from __future__ import annotations

import asyncio
from pathlib import Path
import threading
from typing import Any, AsyncIterator, Callable, Optional


async def async_thread_stream(
    worker_fn: Callable[[asyncio.AbstractEventLoop, asyncio.Queue[tuple[str, Any]]], None],
    *,
    timeout: float,
    timeout_exc_factory: Callable[[], Exception],
    thread_name: str = "nexora-stream-worker",
    cancel_event: Optional[asyncio.Event] = None,
    on_cleanup: Optional[Callable[[], None]] = None,
) -> AsyncIterator[str]:
    """Bridge a blocking producer function on a daemon thread to an async token iterator."""
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()

    thread = threading.Thread(target=worker_fn, args=(loop, queue), name=thread_name, daemon=True)
    thread.start()

    try:
        while True:
            if cancel_event is not None and cancel_event.is_set():
                break
            try:
                kind, payload = (
                    await asyncio.wait_for(queue.get(), timeout=timeout)
                    if timeout > 0
                    else await queue.get()
                )
            except (TimeoutError, asyncio.TimeoutError) as exc:
                raise timeout_exc_factory() from exc
            if kind == "token":
                yield str(payload)
            elif kind == "done":
                break
            elif kind == "error":
                raise payload
    finally:
        if on_cleanup is not None:
            on_cleanup()


async def run_subprocess_async(
    cmd: list[str],
    *,
    cwd: Optional[Path | str] = None,
    timeout: float = 30.0,
    env: Optional[dict[str, str]] = None,
) -> tuple[int, str, str]:
    """Execute a subprocess asynchronously with bounded timeout and guaranteed cleanup."""
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        cwd=str(cwd) if cwd is not None else None,
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        try:
            proc.kill()
            await proc.wait()
        except Exception:
            pass
        raise
    return (
        int(proc.returncode or 0),
        (stdout_b or b"").decode("utf-8", errors="replace"),
        (stderr_b or b"").decode("utf-8", errors="replace"),
    )
