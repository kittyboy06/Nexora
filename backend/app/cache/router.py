"""FastAPI Router for NEXORA Multi-Tier Cache management and telemetry."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends

from backend.app.api.dependencies import require_app_state
from backend.app.cache.models import (
    CacheActionResponse,
    CacheClearRequest,
    CacheStatsResponse,
)

router = APIRouter(prefix="/api/cache", tags=["cache"])

_get_cache_service = require_app_state("cache_service", "Cache service is not initialized")


@router.get("/stats", response_model=CacheStatsResponse, summary="Get L1/L2 cache statistics")
async def get_cache_stats(svc: Any = Depends(_get_cache_service)) -> CacheStatsResponse:
    return await asyncio.to_thread(svc.get_stats)


@router.post("/clear", response_model=CacheActionResponse, summary="Clear all or a specific cache namespace")
async def clear_cache(payload: CacheClearRequest, svc: Any = Depends(_get_cache_service)) -> CacheActionResponse:
    cleared = await asyncio.to_thread(svc.clear_namespace, payload.namespace)
    return CacheActionResponse(
        status="ok",
        cleared_entries=cleared,
        namespace=payload.namespace,
    )


@router.post("/prune", response_model=CacheActionResponse, summary="Prune expired and over-budget cache entries")
async def prune_cache(svc: Any = Depends(_get_cache_service)) -> CacheActionResponse:
    expired, evicted = await asyncio.to_thread(svc.prune_expired)
    return CacheActionResponse(
        status="ok",
        pruned_expired=expired,
        pruned_evicted=evicted,
    )
