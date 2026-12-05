"""Unit and API tests for NEXORA's Multi-Tier Cache system."""

from __future__ import annotations

import os
from pathlib import Path
import time

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from backend.app.cache.models import CacheNamespace
from backend.app.cache.router import router as cache_router
from backend.app.cache.store import CacheService, make_cache_key
from backend.app.cache.tools import CacheClearTool, CacheStatsTool


def test_cache_l1_l2_hits_and_persistence(tmp_path: Path):
    db_path = tmp_path / "cache" / "test_cache.db"
    cache = CacheService(db_path=db_path, l1_max_entries=16, l1_max_bytes=1024 * 1024)

    cache.set(CacheNamespace.LLM_RESPONSE, "k1", {"intent": "answer", "summary": "Test"}, ttl_seconds=60.0)
    # L1 hit
    assert cache.get(CacheNamespace.LLM_RESPONSE, "k1") == {"intent": "answer", "summary": "Test"}
    stats1 = cache.get_stats()
    assert stats1.l1_hits == 1
    assert stats1.l2_entries == 1

    # New instance sharing same SQLite DB -> L2 hit warms L1
    cache2 = CacheService(db_path=db_path, l1_max_entries=16, l1_max_bytes=1024 * 1024)
    assert cache2.get(CacheNamespace.LLM_RESPONSE, "k1") == {"intent": "answer", "summary": "Test"}
    assert cache2.get_stats().l2_hits == 1
    assert cache2.get(CacheNamespace.LLM_RESPONSE, "k1") == {"intent": "answer", "summary": "Test"}
    assert cache2.get_stats().l1_hits == 1


def test_cache_ttl_expiration_and_prune(tmp_path: Path):
    cache = CacheService(db_path=tmp_path / "cache.db")
    cache.set(CacheNamespace.WEB_RESEARCH, "exp_key", {"url": "https://example.com"}, ttl_seconds=0.05)
    time.sleep(0.08)
    assert cache.get(CacheNamespace.WEB_RESEARCH, "exp_key") is None

    cache.set(CacheNamespace.WEB_RESEARCH, "exp_key2", "stale", ttl_seconds=0.02)
    time.sleep(0.05)
    expired, _ = cache.prune_expired()
    assert expired >= 1


def test_cache_l1_lru_and_l2_budget_eviction(tmp_path: Path):
    # Tiny L2 max_bytes (262_144 min) — verify L1 entry eviction at l1_max_entries=16
    cache = CacheService(db_path=tmp_path / "cache.db", l1_max_entries=16, l1_max_bytes=65_536)
    for i in range(25):
        cache.set(CacheNamespace.FILE_CONTENT, f"item_{i}", f"payload_{i}")
    stats = cache.get_stats()
    assert stats.l1_entries <= 16
    assert stats.evictions > 0
    # Oldest item still recoverable from L2!
    assert cache.get(CacheNamespace.FILE_CONTENT, "item_0") == "payload_0"


def test_cache_file_mtime_invalidation_and_secret_scrubbing(tmp_path: Path):
    cache = CacheService(db_path=tmp_path / "cache.db")
    sample = tmp_path / "notes.txt"
    sample.write_text("v1 content sk-secretkey1234567890abcdefghij", encoding="utf-8")

    calls = {"count": 0}

    def _read():
        calls["count"] += 1
        return sample.read_text(encoding="utf-8")

    val1, hit1 = cache.get_file_cached(sample, compute_fn=_read)
    assert hit1 is False
    assert calls["count"] == 1
    assert "sk-secretkey" not in val1
    assert "[REDACTED_SECRET]" in val1

    val2, hit2 = cache.get_file_cached(sample, compute_fn=_read)
    assert hit2 is True
    assert calls["count"] == 1

    # Modify file content & mtime -> automatic invalidation
    sample.write_text("v2 updated content", encoding="utf-8")
    os.utime(sample, (time.time() + 5, time.time() + 5))
    val3, hit3 = cache.get_file_cached(sample, compute_fn=_read)
    assert hit3 is False
    assert calls["count"] == 2
    assert val3 == "v2 updated content"


def test_cache_namespace_version_bump_and_clear(tmp_path: Path):
    cache = CacheService(db_path=tmp_path / "cache.db")
    v1 = cache.get_namespace_version(CacheNamespace.RAG_RETRIEVAL)
    v2 = cache.bump_namespace_version(CacheNamespace.RAG_RETRIEVAL)
    assert v2 == v1 + 1

    cache.set(CacheNamespace.LLM_RESPONSE, make_cache_key("a"), "1")
    cache.set(CacheNamespace.WEB_RESEARCH, make_cache_key("b"), "2")
    cleared = cache.clear_namespace(CacheNamespace.LLM_RESPONSE)
    assert cleared == 1
    assert cache.get(CacheNamespace.WEB_RESEARCH, make_cache_key("b")) == "2"


@pytest.mark.asyncio
async def test_cache_router_and_tools(tmp_path: Path):
    cache = CacheService(db_path=tmp_path / "cache.db")
    cache.set(CacheNamespace.FILE_CONTENT, "f1", "hello")

    stats_tool = CacheStatsTool(cache)
    s_out = await stats_tool.execute()
    assert s_out["l2_entries"] == 1

    app = FastAPI()
    app.include_router(cache_router)
    app.state.cache_service = cache

    client = TestClient(app)
    r_stats = client.get("/api/cache/stats")
    assert r_stats.status_code == 200
    assert r_stats.json()["l2_entries"] == 1

    r_prune = client.post("/api/cache/prune")
    assert r_prune.status_code == 200

    clear_tool = CacheClearTool(cache)
    c_out = await clear_tool.execute(namespace="file_content")
    assert c_out["cleared_entries"] == 1

    cache.set(CacheNamespace.WEB_RESEARCH, "w1", "data")
    r_clear = client.post("/api/cache/clear", json={})
    assert r_clear.status_code == 200
    assert r_clear.json()["cleared_entries"] == 1
