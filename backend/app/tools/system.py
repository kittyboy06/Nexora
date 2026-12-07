"""Wave 1 System & Hardware Intelligence Tools."""

from __future__ import annotations

import asyncio
import subprocess
from typing import Any, Optional

import psutil
from pydantic import BaseModel, Field

from backend.app.models.agent import RiskLevel
from backend.app.tools.base import BaseTool
from backend.app.tools.registry import ToolRegistry


class EmptyArgs(BaseModel):
    pass


class SystemGpuVramTool(BaseTool):
    name = "system_gpu_vram"
    description = "Inspect GPU devices, total/free VRAM, and system RAM availability."
    risk_level = RiskLevel.SAFE
    category = "12 System & Hardware"
    args_schema = EmptyArgs

    async def execute(self, **kwargs: Any) -> dict[str, Any]:
        vm = psutil.virtual_memory()

        def _query_nvidia() -> list[dict[str, Any]]:
            found: list[dict[str, Any]] = []
            try:
                proc = subprocess.run(
                    [
                        "nvidia-smi",
                        "--query-gpu=name,memory.total,memory.free,memory.used,utilization.gpu",
                        "--format=csv,noheader,nounits",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=4,
                )
                if proc.returncode == 0:
                    for line in proc.stdout.strip().splitlines():
                        parts = [p.strip() for p in line.split(",")]
                        if len(parts) >= 5:
                            found.append({
                                "name": parts[0],
                                "total_vram_mb": float(parts[1]),
                                "free_vram_mb": float(parts[2]),
                                "used_vram_mb": float(parts[3]),
                                "gpu_util_percent": float(parts[4]),
                            })
            except Exception:
                pass
            return found

        gpus = await asyncio.to_thread(_query_nvidia)
        return {
            "ram_total_gb": round(vm.total / (1024**3), 2),
            "ram_available_gb": round(vm.available / (1024**3), 2),
            "ram_percent_used": vm.percent,
            "gpus": gpus,
        }


class SystemProcessesArgs(BaseModel):
    filter_name: Optional[str] = Field(default=None, description="Optional substring filter on process name")
    limit: int = Field(default=20, ge=1, le=50)


class SystemProcessesTool(BaseTool):
    name = "system_processes"
    description = "List top running Windows processes sorted by memory usage."
    risk_level = RiskLevel.SAFE
    category = "12 System & Hardware"
    args_schema = SystemProcessesArgs

    async def execute(
        self,
        filter_name: Optional[str] = None,
        limit: int = 20,
        **kwargs: Any,
    ) -> dict[str, Any]:
        def _collect() -> list[dict[str, Any]]:
            needle = (filter_name or "").strip().lower()
            procs: list[dict[str, Any]] = []
            for p in psutil.process_iter(["pid", "name", "memory_info"]):
                try:
                    name = p.info.get("name") or ""
                    if needle and needle not in name.lower():
                        continue
                    mem_info = p.info.get("memory_info")
                    mem_mb = round((mem_info.rss if mem_info else 0) / (1024 * 1024), 1)
                    procs.append({"pid": p.info["pid"], "name": name, "memory_mb": mem_mb})
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue
            procs.sort(key=lambda x: x["memory_mb"], reverse=True)
            return procs[:limit]

        top = await asyncio.to_thread(_collect)
        return {"count": len(top), "processes": top}


class SystemNetworkStatusTool(BaseTool):
    name = "system_network_status"
    description = "Inspect active network interfaces and listening local TCP ports."
    risk_level = RiskLevel.SAFE
    category = "12 System & Hardware"
    args_schema = EmptyArgs

    async def execute(self, **kwargs: Any) -> dict[str, Any]:
        def _collect() -> dict[str, Any]:
            interfaces = [name for name, stats in psutil.net_if_stats().items() if stats.isup]
            listening_ports: set[int] = set()
            try:
                for conn in psutil.net_connections(kind="tcp"):
                    if conn.status == "LISTEN" and conn.laddr:
                        listening_ports.add(int(conn.laddr.port))
            except Exception:
                pass
            return {
                "active_interfaces": interfaces[:20],
                "listening_tcp_ports": sorted(listening_ports)[:30],
            }

        return await asyncio.to_thread(_collect)


def register_system_tools(registry: ToolRegistry) -> list[str]:
    tools = [
        SystemGpuVramTool(),
        SystemProcessesTool(),
        SystemNetworkStatusTool(),
    ]
    for t in tools:
        registry.register(t)
    return [t.name for t in tools]
