"""Agent tools for inspecting and managing NEXORA's Cache system."""

from __future__ import annotations

import asyncio
from typing import Any, Optional
from pydantic import BaseModel, Field

from backend.app.cache.store import CacheService
from backend.app.models.agent import RiskLevel
from backend.app.tools.base import BaseTool
from backend.app.tools.registry import ToolRegistry


class CacheStatsArgs(BaseModel):
    """No arguments required to inspect cache telemetry."""


class CacheStatsTool(BaseTool):
    name = "cache_stats"
    description = "Inspect NEXORA L1/L2 cache hit rates, entry counts, and namespace sizes."
    risk_level = RiskLevel.SAFE
    category = "09 Memory & Knowledge"
    args_schema = CacheStatsArgs

    def __init__(self, cache_service: CacheService) -> None:
        self.cache = cache_service

    async def execute(self, **kwargs: Any) -> dict[str, Any]:
        stats = await asyncio.to_thread(self.cache.get_stats)
        return stats.model_dump(mode="json")


class CacheClearArgs(BaseModel):
    namespace: Optional[str] = Field(
        default=None,
        description="Optional namespace to clear (file_content, embeddings, rag_retrieval, llm_response, web_research, conversation_context). Omit to clear all.",
    )


class CacheClearTool(BaseTool):
    name = "cache_clear"
    description = "Clear cached entries globally or for a specific cache namespace."
    risk_level = RiskLevel.CONTROLLED
    category = "09 Memory & Knowledge"
    args_schema = CacheClearArgs

    def __init__(self, cache_service: CacheService) -> None:
        self.cache = cache_service

    async def execute(self, namespace: Optional[str] = None, **kwargs: Any) -> dict[str, Any]:
        cleared = await asyncio.to_thread(self.cache.clear_namespace, namespace)
        return {"status": "ok", "namespace": namespace or "all", "cleared_entries": cleared}


def register_cache_tools(registry: ToolRegistry, cache_service: CacheService) -> list[str]:
    tools = [CacheStatsTool(cache_service), CacheClearTool(cache_service)]
    for t in tools:
        registry.register(t)
    return [t.name for t in tools]
