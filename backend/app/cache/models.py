"""Domain models and schemas for NEXORA's multi-tier Cache system."""

from __future__ import annotations

from enum import Enum
from typing import Any, Optional
from pydantic import BaseModel, Field


class CacheNamespace(str, Enum):
    """Logical namespaces separating cached artifacts by invalidation policy."""

    FILE_CONTENT = "file_content"
    EMBEDDINGS = "embeddings"
    RAG_RETRIEVAL = "rag_retrieval"
    LLM_RESPONSE = "llm_response"
    WEB_RESEARCH = "web_research"
    CONVERSATION_CONTEXT = "conversation_context"


class CacheNamespaceStats(BaseModel):
    namespace: str
    entries: int = 0
    total_bytes: int = 0
    l1_entries: int = 0
    l1_hits: int = 0
    l2_hits: int = 0
    misses: int = 0
    sets: int = 0
    invalidations: int = 0


class CacheStatsResponse(BaseModel):
    db_path: str
    l1_entries: int = 0
    l1_bytes: int = 0
    l1_max_entries: int = 512
    l1_max_bytes: int = 33_554_432
    l2_entries: int = 0
    l2_bytes: int = 0
    l2_max_bytes: int = 268_435_456
    l1_hits: int = 0
    l2_hits: int = 0
    misses: int = 0
    sets: int = 0
    evictions: int = 0
    invalidations: int = 0
    hit_rate: float = 0.0
    namespaces: dict[str, CacheNamespaceStats] = Field(default_factory=dict)


class CacheClearRequest(BaseModel):
    namespace: Optional[str] = Field(
        default=None,
        description="Optional cache namespace to clear. Omit to clear all namespaces.",
    )


class CacheActionResponse(BaseModel):
    status: str = "ok"
    cleared_entries: int = 0
    pruned_expired: int = 0
    pruned_evicted: int = 0
    namespace: Optional[str] = None
