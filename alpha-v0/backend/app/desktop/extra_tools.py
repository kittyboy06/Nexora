"""Wave 3 Computer Control Extensions: Multi-monitor topology and Windows clipboard tools."""

from __future__ import annotations

import asyncio
import ctypes
from ctypes import wintypes
from typing import Any
from pydantic import BaseModel, Field

from backend.app.core.security_scrubber import scrub_secrets
from backend.app.models.agent import RiskLevel
from backend.app.tools.base import BaseTool
from backend.app.tools.registry import ToolRegistry

_CF_UNICODETEXT = 13
_GMEM_MOVEABLE = 0x0002


class _EmptyArgs(BaseModel):
    pass


class DesktopDisplaysInfoTool(BaseTool):
    name = "desktop_displays_info"
    description = "Enumerate attached Windows monitors with virtual coordinates, work area, and primary flag."
    risk_level = RiskLevel.SAFE
    category = "01 Computer Control"
    args_schema = _EmptyArgs

    async def execute(self, **kwargs: Any) -> dict[str, Any]:
        def _enum_monitors() -> list[dict[str, Any]]:
            if not hasattr(ctypes, "windll"):
                return []
            user32 = ctypes.windll.user32

            class RECT(ctypes.Structure):
                _fields_ = [
                    ("left", ctypes.c_long),
                    ("top", ctypes.c_long),
                    ("right", ctypes.c_long),
                    ("bottom", ctypes.c_long),
                ]

            class MONITORINFOEXW(ctypes.Structure):
                _fields_ = [
                    ("cbSize", wintypes.DWORD),
                    ("rcMonitor", RECT),
                    ("rcWork", RECT),
                    ("dwFlags", wintypes.DWORD),
                    ("szDevice", wintypes.WCHAR * 32),
                ]

            monitors: list[dict[str, Any]] = []
            cb_type = ctypes.WINFUNCTYPE(
                wintypes.BOOL,
                ctypes.c_void_p,
                ctypes.c_void_p,
                ctypes.POINTER(RECT),
                ctypes.c_longlong,
            )

            def _cb(hmon: int, _hdc: int, _rect: Any, _data: int) -> bool:
                info = MONITORINFOEXW()
                info.cbSize = ctypes.sizeof(MONITORINFOEXW)
                if user32.GetMonitorInfoW(ctypes.c_void_p(hmon), ctypes.byref(info)):
                    mr = info.rcMonitor
                    wr = info.rcWork
                    monitors.append({
                        "device": info.szDevice,
                        "is_primary": bool(info.dwFlags & 1),
                        "bounds": {
                            "x": mr.left,
                            "y": mr.top,
                            "width": mr.right - mr.left,
                            "height": mr.bottom - mr.top,
                        },
                        "work_area": {
                            "x": wr.left,
                            "y": wr.top,
                            "width": wr.right - wr.left,
                            "height": wr.bottom - wr.top,
                        },
                    })
                return True

            user32.EnumDisplayMonitors(None, None, cb_type(_cb), 0)
            return monitors

        displays = await asyncio.to_thread(_enum_monitors)
        return {"count": len(displays), "displays": displays}


class DesktopClipboardReadTool(BaseTool):
    name = "desktop_clipboard_read"
    description = "Read and secret-scrub text currently stored on the Windows clipboard."
    risk_level = RiskLevel.SENSITIVE
    category = "01 Computer Control"
    args_schema = _EmptyArgs

    async def execute(self, **kwargs: Any) -> dict[str, Any]:
        def _read_clip() -> str:
            if not hasattr(ctypes, "windll"):
                raise RuntimeError("Windows clipboard API is unavailable on this platform.")
            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
            user32.OpenClipboard.argtypes = [wintypes.HWND]
            user32.OpenClipboard.restype = wintypes.BOOL
            user32.GetClipboardData.argtypes = [wintypes.UINT]
            user32.GetClipboardData.restype = ctypes.c_void_p
            kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
            kernel32.GlobalLock.restype = ctypes.c_void_p
            kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
            kernel32.GlobalUnlock.restype = wintypes.BOOL

            if not user32.OpenClipboard(None):
                raise RuntimeError("Unable to open Windows clipboard.")
            try:
                if not user32.IsClipboardFormatAvailable(_CF_UNICODETEXT):
                    return ""
                handle = user32.GetClipboardData(_CF_UNICODETEXT)
                if not handle:
                    return ""
                ptr = kernel32.GlobalLock(handle)
                if not ptr:
                    return ""
                try:
                    return ctypes.wstring_at(ptr)
                finally:
                    kernel32.GlobalUnlock(handle)
            finally:
                user32.CloseClipboard()

        raw_text = await asyncio.to_thread(_read_clip)
        scrubbed = scrub_secrets(raw_text[:8000])
        return {"length": len(raw_text), "text": scrubbed}


class ClipboardWriteArgs(BaseModel):
    text: str = Field(..., max_length=20_000, description="Text content to copy to the Windows clipboard")


class DesktopClipboardWriteTool(BaseTool):
    name = "desktop_clipboard_write"
    description = "Write plain text onto the Windows clipboard (requires operator approval)."
    risk_level = RiskLevel.SENSITIVE
    category = "01 Computer Control"
    args_schema = ClipboardWriteArgs

    async def execute(self, text: str, **kwargs: Any) -> dict[str, Any]:
        def _write_clip() -> int:
            if not hasattr(ctypes, "windll"):
                raise RuntimeError("Windows clipboard API is unavailable on this platform.")
            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
            kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
            kernel32.GlobalAlloc.restype = ctypes.c_void_p
            kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
            kernel32.GlobalFree.restype = ctypes.c_void_p
            kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
            kernel32.GlobalLock.restype = ctypes.c_void_p
            kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
            kernel32.GlobalUnlock.restype = wintypes.BOOL
            user32.SetClipboardData.argtypes = [wintypes.UINT, ctypes.c_void_p]
            user32.SetClipboardData.restype = ctypes.c_void_p

            encoded = (text + "\0").encode("utf-16-le")
            hmem = kernel32.GlobalAlloc(_GMEM_MOVEABLE, len(encoded))
            if not hmem:
                raise MemoryError("Failed to allocate clipboard global memory.")
            owned_by_clipboard = False
            try:
                ptr = kernel32.GlobalLock(hmem)
                if not ptr:
                    raise MemoryError("Failed to lock clipboard global memory.")
                try:
                    ctypes.memmove(ptr, encoded, len(encoded))
                finally:
                    kernel32.GlobalUnlock(hmem)

                if not user32.OpenClipboard(None):
                    raise RuntimeError("Unable to open Windows clipboard.")
                try:
                    user32.EmptyClipboard()
                    if not user32.SetClipboardData(_CF_UNICODETEXT, hmem):
                        raise RuntimeError("SetClipboardData failed.")
                    owned_by_clipboard = True
                finally:
                    user32.CloseClipboard()
            finally:
                if not owned_by_clipboard:
                    kernel32.GlobalFree(hmem)
            return len(text)

        written_chars = await asyncio.to_thread(_write_clip)
        return {"copied": True, "length": written_chars}


def register_desktop_extra_tools(registry: ToolRegistry) -> list[str]:
    tools: list[BaseTool] = [
        DesktopDisplaysInfoTool(),
        DesktopClipboardReadTool(),
        DesktopClipboardWriteTool(),
    ]
    for tool in tools:
        registry.register(tool)
    return [t.name for t in tools]
