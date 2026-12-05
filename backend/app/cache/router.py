"""FastAPI Router for NEXORA Multi-Tier Cache management and telemetry."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from backend.app.cache.models import (
    CacheActionResponse,
    CacheClearRequest,
    CacheStatsResponse,
)

router = APIRouter(prefix="/api/cache", tags=["cache"])


def _get_cache_service(request: Request):
    svc = getattr(request.app.state, "cache_service", None)
    if svc is None:
        raise HTTPException(status_code=503, detail="Cache service is not initialized")
    return svc


@router.get("/stats", response_model=CacheStatsResponse, summary="Get L1/L2 cache statistics")
async def get_cache_stats(request: Request) -> CacheStatsResponse:
    return _get_cache_service(request).get_stats()


@router.post("/clear", response_model=CacheActionResponse, summary="Clear all or a specific cache namespace")
async def clear_cache(payload: CacheClearRequest, request: Request) -> CacheActionResponse:
    svc = _get_cache_service(request)
    cleared = svc.clear_namespace(payload.namespace)
    return CacheActionResponse(
        status="ok",
        cleared_entries=cleared,
        namespace=payload.namespace,
    )


@router.post("/prune", response_model=CacheActionResponse, summary="Prune expired and over-budget cache entries")
async def prune_cache(request: Request) -> CacheActionResponse:
    svc = _get_cache_service(request)
    expired, evicted = svc.prune_expired()
    return CacheActionResponse(
        status="ok",
        pruned_expired=expired,
        pruned_evicted=evicted,
    )
