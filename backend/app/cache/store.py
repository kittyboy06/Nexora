"""NEXORA Multi-Tier Cache Service (L1 In-Memory LRU + L2 SQLite WAL)."""

from __future__ import annotations

import asyncio
from collections import OrderedDict, defaultdict
from collections.abc import Awaitable, Callable
import hashlib
import json
import logging
from pathlib import Path
import sqlite3
import threading
import time
from typing import Any, Optional

from backend.app.cache.models import (
    CacheNamespace,
    CacheNamespaceStats,
    CacheStatsResponse,
)
from backend.app.core.security_scrubber import scrub_secrets

logger = logging.getLogger("nexora.cache")

_INIT_SQL = """
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;

CREATE TABLE IF NOT EXISTS cache_entries (
    namespace TEXT NOT NULL,
    cache_key TEXT NOT NULL,
    value_blob BLOB NOT NULL,
    value_type TEXT NOT NULL,
    content_sha256 TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    created_at REAL NOT NULL,
    expires_at REAL,
    last_accessed_at REAL NOT NULL,
    hit_count INTEGER NOT NULL DEFAULT 0,
    meta_json TEXT,
    PRIMARY KEY (namespace, cache_key)
);

CREATE INDEX IF NOT EXISTS idx_cache_expires ON cache_entries(expires_at);
CREATE INDEX IF NOT EXISTS idx_cache_lru ON cache_entries(last_accessed_at);
CREATE INDEX IF NOT EXISTS idx_cache_ns ON cache_entries(namespace);

CREATE TABLE IF NOT EXISTS cache_versions (
    namespace TEXT PRIMARY KEY,
    version INTEGER NOT NULL DEFAULT 1,
    updated_at REAL NOT NULL
);
"""


def make_cache_key(*parts: Any) -> str:
    """Create a deterministic SHA-256 cache key from arbitrary JSON-serializable parts."""
    normalized = json.dumps(parts, sort_keys=True, default=str, ensure_ascii=False)
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _scrub_value(value: Any) -> Any:
    """Recursively scrub secret patterns from string payloads before persistence."""
    if isinstance(value, str):
        return scrub_secrets(value)
    if isinstance(value, list):
        return [_scrub_value(v) for v in value]
    if isinstance(value, tuple):
        return [_scrub_value(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _scrub_value(v) for k, v in value.items()}
    return value


def _serialize_value(value: Any, scrub: bool = True) -> tuple[bytes, str, int]:
    """Serialize Python objects, bytes, or float vectors for L2 SQLite storage."""
    if isinstance(value, (bytes, bytearray)):
        raw = bytes(value)
        return raw, "bytes", len(raw)

    safe_val = _scrub_value(value) if scrub else value
    raw = json.dumps(safe_val, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return raw, "json", len(raw)


def _deserialize_value(blob: bytes, value_type: str) -> Any:
    if value_type == "bytes":
        return bytes(blob)
    return json.loads(blob.decode("utf-8"))


class CacheService:
    """Thread-safe two-tier cache: fast L1 in-memory LRU backed by durable L2 SQLite."""

    def __init__(
        self,
        db_path: Optional[Path] = None,
        l1_max_entries: int = 512,
        l1_max_bytes: int = 33_554_432,
        l2_max_bytes: int = 268_435_456,
    ) -> None:
        self.db_path = (db_path or Path("data/cache/nexora_cache.db")).resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.l1_max_entries = max(16, int(l1_max_entries))
        self.l1_max_bytes = max(65_536, int(l1_max_bytes))
        self.l2_max_bytes = max(262_144, int(l2_max_bytes))

        self._lock = threading.RLock()
        # key: (namespace, cache_key) -> (value, size_bytes, expires_at)
        self._l1: OrderedDict[tuple[str, str], tuple[Any, int, Optional[float]]] = OrderedDict()
        self._l1_bytes: int = 0

        self._metrics: dict[str, int] = defaultdict(int)
        self._ns_metrics: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
        self._versions: dict[str, int] = {}

        self._init_db()
        self._load_versions()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False, timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA synchronous = NORMAL;")
        return conn

    def _init_db(self) -> None:
        conn = self._connect()
        try:
            conn.executescript(_INIT_SQL)
            conn.commit()
        finally:
            conn.close()

    def _load_versions(self) -> None:
        conn = self._connect()
        try:
            rows = conn.execute("SELECT namespace, version FROM cache_versions;").fetchall()
            for row in rows:
                self._versions[str(row["namespace"])] = int(row["version"])
        finally:
            conn.close()

    @staticmethod
    def _ns_str(namespace: CacheNamespace | str) -> str:
        return namespace.value if isinstance(namespace, CacheNamespace) else str(namespace)

    def get_namespace_version(self, namespace: CacheNamespace | str) -> int:
        ns = self._ns_str(namespace)
        with self._lock:
            return self._versions.get(ns, 1)

    def bump_namespace_version(self, namespace: CacheNamespace | str) -> int:
        """Increment logical namespace version for O(1) cache invalidation."""
        ns = self._ns_str(namespace)
        now = time.time()
        with self._lock:
            next_ver = self._versions.get(ns, 1) + 1
            self._versions[ns] = next_ver
            # Also drop stale L1 entries for that namespace immediately
            keys_to_remove = [k for k in self._l1 if k[0] == ns]
            for k in keys_to_remove:
                _, sz, _ = self._l1.pop(k)
                self._l1_bytes = max(0, self._l1_bytes - sz)
            self._metrics["invalidations"] += 1
            self._ns_metrics[ns]["invalidations"] += 1
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO cache_versions (namespace, version, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(namespace) DO UPDATE SET version = excluded.version, updated_at = excluded.updated_at;
                    """,
                    (ns, next_ver, now),
                )
                conn.commit()
            finally:
                conn.close()
            return next_ver

    def _l1_put(self, ns: str, key: str, value: Any, size_bytes: int, expires_at: Optional[float]) -> None:
        composite = (ns, key)
        if composite in self._l1:
            _, old_sz, _ = self._l1.pop(composite)
            self._l1_bytes = max(0, self._l1_bytes - old_sz)

        # Skip caching single huge items in L1 if they exceed half of L1 budget (still persisted in L2)
        if size_bytes > self.l1_max_bytes // 2:
            return

        while self._l1 and (len(self._l1) >= self.l1_max_entries or self._l1_bytes + size_bytes > self.l1_max_bytes):
            _, (_, evicted_sz, _) = self._l1.popitem(last=False)
            self._l1_bytes = max(0, self._l1_bytes - evicted_sz)
            self._metrics["evictions"] += 1

        self._l1[composite] = (value, size_bytes, expires_at)
        self._l1_bytes += size_bytes

    def get(self, namespace: CacheNamespace | str, cache_key: str, default: Any = None) -> Any:
        """Retrieve a value from L1 or L2 cache, returning `default` on miss or expiry."""
        ns = self._ns_str(namespace)
        now = time.time()
        composite = (ns, cache_key)

        with self._lock:
            entry = self._l1.get(composite)
            if entry is not None:
                val, sz, expires_at = entry
                if expires_at is not None and expires_at <= now:
                    self._l1.pop(composite, None)
                    self._l1_bytes = max(0, self._l1_bytes - sz)
                else:
                    self._l1.move_to_end(composite)
                    self._metrics["l1_hits"] += 1
                    self._ns_metrics[ns]["l1_hits"] += 1
                    return val

            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT value_blob, value_type, size_bytes, expires_at FROM cache_entries WHERE namespace = ? AND cache_key = ?;",
                    (ns, cache_key),
                ).fetchone()
                if row is None:
                    self._metrics["misses"] += 1
                    self._ns_metrics[ns]["misses"] += 1
                    return default

                expires_at = row["expires_at"]
                if expires_at is not None and float(expires_at) <= now:
                    conn.execute(
                        "DELETE FROM cache_entries WHERE namespace = ? AND cache_key = ?;",
                        (ns, cache_key),
                    )
                    conn.commit()
                    self._metrics["misses"] += 1
                    self._ns_metrics[ns]["misses"] += 1
                    return default

                val = _deserialize_value(row["value_blob"], row["value_type"])
                size_bytes = int(row["size_bytes"])
                conn.execute(
                    "UPDATE cache_entries SET last_accessed_at = ?, hit_count = hit_count + 1 WHERE namespace = ? AND cache_key = ?;",
                    (now, ns, cache_key),
                )
                conn.commit()

                self._l1_put(ns, cache_key, val, size_bytes, expires_at)
                self._metrics["l2_hits"] += 1
                self._ns_metrics[ns]["l2_hits"] += 1
                return val
            except Exception as exc:
                logger.debug("Cache get error for (%s, %s): %s", ns, cache_key, exc)
                self._metrics["misses"] += 1
                self._ns_metrics[ns]["misses"] += 1
                return default
            finally:
                conn.close()

    def set(
        self,
        namespace: CacheNamespace | str,
        cache_key: str,
        value: Any,
        ttl_seconds: Optional[float] = None,
        meta: Optional[dict[str, Any]] = None,
        scrub: bool = True,
    ) -> None:
        """Persist a value into both L1 and L2 cache."""
        return self.set_and_return(namespace, cache_key, value, ttl_seconds=ttl_seconds, meta=meta, scrub=scrub)

    def set_and_return(
        self,
        namespace: CacheNamespace | str,
        cache_key: str,
        value: Any,
        ttl_seconds: Optional[float] = None,
        meta: Optional[dict[str, Any]] = None,
        scrub: bool = True,
    ) -> Any:
        """Persist a value into L1/L2 cache and return the stored (scrubbed) value."""
        ns = self._ns_str(namespace)
        now = time.time()
        expires_at = (now + float(ttl_seconds)) if ttl_seconds and ttl_seconds > 0 else None
        blob, value_type, size_bytes = _serialize_value(value, scrub=scrub)
        sha = hashlib.sha256(blob).hexdigest()
        meta_json = json.dumps(meta, ensure_ascii=False) if meta else None

        safe_l1_val = _deserialize_value(blob, value_type) if scrub and value_type == "json" else value

        with self._lock:
            self._l1_put(ns, cache_key, safe_l1_val, size_bytes, expires_at)
            self._metrics["sets"] += 1
            self._ns_metrics[ns]["sets"] += 1

            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO cache_entries (
                        namespace, cache_key, value_blob, value_type, content_sha256,
                        size_bytes, created_at, expires_at, last_accessed_at, hit_count, meta_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
                    ON CONFLICT(namespace, cache_key) DO UPDATE SET
                        value_blob = excluded.value_blob,
                        value_type = excluded.value_type,
                        content_sha256 = excluded.content_sha256,
                        size_bytes = excluded.size_bytes,
                        created_at = excluded.created_at,
                        expires_at = excluded.expires_at,
                        last_accessed_at = excluded.last_accessed_at,
                        meta_json = excluded.meta_json;
                    """,
                    (ns, cache_key, blob, value_type, sha, size_bytes, now, expires_at, now, meta_json),
                )
                conn.commit()
                self._enforce_l2_budget_locked(conn)
            finally:
                conn.close()
        return safe_l1_val

    def _enforce_l2_budget_locked(self, conn: sqlite3.Connection) -> int:
        row = conn.execute("SELECT COALESCE(SUM(size_bytes), 0) AS total FROM cache_entries;").fetchone()
        total = int(row["total"]) if row else 0
        if total <= self.l2_max_bytes:
            return 0

        target = int(self.l2_max_bytes * 0.85)
        evicted = 0
        rows = conn.execute(
            "SELECT namespace, cache_key, size_bytes FROM cache_entries ORDER BY last_accessed_at ASC;"
        ).fetchall()
        to_delete: list[tuple[str, str]] = []
        for r in rows:
            if total <= target:
                break
            to_delete.append((str(r["namespace"]), str(r["cache_key"])))
            total -= int(r["size_bytes"])
            evicted += 1
        if to_delete:
            conn.executemany("DELETE FROM cache_entries WHERE namespace = ? AND cache_key = ?;", to_delete)
            conn.commit()
            for ns_k in to_delete:
                popped = self._l1.pop(ns_k, None)
                if popped is not None:
                    self._l1_bytes = max(0, self._l1_bytes - popped[1])
            self._metrics["evictions"] += evicted
        return evicted

    def delete(self, namespace: CacheNamespace | str, cache_key: str) -> bool:
        ns = self._ns_str(namespace)
        with self._lock:
            popped = self._l1.pop((ns, cache_key), None)
            if popped is not None:
                self._l1_bytes = max(0, self._l1_bytes - popped[1])
            conn = self._connect()
            try:
                cur = conn.execute(
                    "DELETE FROM cache_entries WHERE namespace = ? AND cache_key = ?;",
                    (ns, cache_key),
                )
                conn.commit()
                if cur.rowcount > 0:
                    self._metrics["invalidations"] += 1
                    self._ns_metrics[ns]["invalidations"] += 1
                    return True
                return False
            finally:
                conn.close()

    def clear_namespace(self, namespace: Optional[CacheNamespace | str] = None) -> int:
        """Clear a single namespace or the entire cache."""
        with self._lock:
            conn = self._connect()
            try:
                if namespace is None:
                    cur = conn.execute("DELETE FROM cache_entries;")
                    conn.commit()
                    self._l1.clear()
                    self._l1_bytes = 0
                    self._metrics["invalidations"] += cur.rowcount
                    return int(cur.rowcount)

                ns = self._ns_str(namespace)
                cur = conn.execute("DELETE FROM cache_entries WHERE namespace = ?;", (ns,))
                conn.commit()
                for k in [key for key in self._l1 if key[0] == ns]:
                    _, sz, _ = self._l1.pop(k)
                    self._l1_bytes = max(0, self._l1_bytes - sz)
                self._metrics["invalidations"] += cur.rowcount
                self._ns_metrics[ns]["invalidations"] += cur.rowcount
                return int(cur.rowcount)
            finally:
                conn.close()

    def prune_expired(self) -> tuple[int, int]:
        """Remove expired entries and enforce L2 storage budget."""
        now = time.time()
        with self._lock:
            expired_keys = [k for k, (_, _, exp) in self._l1.items() if exp is not None and exp <= now]
            for k in expired_keys:
                _, sz, _ = self._l1.pop(k)
                self._l1_bytes = max(0, self._l1_bytes - sz)

            conn = self._connect()
            try:
                cur = conn.execute(
                    "DELETE FROM cache_entries WHERE expires_at IS NOT NULL AND expires_at <= ?;",
                    (now,),
                )
                conn.commit()
                evicted = self._enforce_l2_budget_locked(conn)
                return int(cur.rowcount), evicted
            finally:
                conn.close()

    def get_or_compute(
        self,
        namespace: CacheNamespace | str,
        cache_key: str,
        compute_fn: Callable[[], Any],
        ttl_seconds: Optional[float] = None,
        meta: Optional[dict[str, Any]] = None,
        scrub: bool = True,
    ) -> tuple[Any, bool]:
        """Return `(value, cache_hit)` synchronously, computing and caching on miss."""
        sentinel = object()
        cached = self.get(namespace, cache_key, default=sentinel)
        if cached is not sentinel:
            return cached, True
        value = compute_fn()
        stored = self.set_and_return(namespace, cache_key, value, ttl_seconds=ttl_seconds, meta=meta, scrub=scrub)
        return stored, False

    async def aget_or_compute(
        self,
        namespace: CacheNamespace | str,
        cache_key: str,
        compute_fn: Callable[[], Awaitable[Any] | Any],
        ttl_seconds: Optional[float] = None,
        meta: Optional[dict[str, Any]] = None,
        scrub: bool = True,
    ) -> tuple[Any, bool]:
        """Async variant returning `(value, cache_hit)`."""
        sentinel = object()
        cached = self.get(namespace, cache_key, default=sentinel)
        if cached is not sentinel:
            return cached, True
        result = compute_fn()
        if asyncio.iscoroutine(result) or hasattr(result, "__await__"):
            result = await result
        stored = self.set_and_return(namespace, cache_key, result, ttl_seconds=ttl_seconds, meta=meta, scrub=scrub)
        return stored, False

    def get_file_cached(
        self,
        file_path: Path,
        extra_key: Any = None,
        compute_fn: Optional[Callable[[], Any]] = None,
        ttl_seconds: Optional[float] = 86_400.0,
    ) -> tuple[Any, bool]:
        """Cache file-derived data keyed automatically by canonical path, mtime_ns, and size."""
        resolved = file_path.resolve()
        stat = resolved.stat()
        key = make_cache_key("file", str(resolved), stat.st_mtime_ns, stat.st_size, extra_key)
        if compute_fn is None:
            sentinel = object()
            hit = self.get(CacheNamespace.FILE_CONTENT, key, default=sentinel)
            return (None, False) if hit is sentinel else (hit, True)
        return self.get_or_compute(
            CacheNamespace.FILE_CONTENT,
            key,
            compute_fn,
            ttl_seconds=ttl_seconds,
            meta={"path": str(resolved), "size_bytes": stat.st_size},
        )

    def get_stats(self) -> CacheStatsResponse:
        """Return detailed L1/L2 hit, miss, and storage statistics."""
        with self._lock:
            conn = self._connect()
            try:
                agg = conn.execute(
                    "SELECT COUNT(*) AS cnt, COALESCE(SUM(size_bytes), 0) AS total FROM cache_entries;"
                ).fetchone()
                l2_entries = int(agg["cnt"]) if agg else 0
                l2_bytes = int(agg["total"]) if agg else 0

                ns_rows = conn.execute(
                    "SELECT namespace, COUNT(*) AS cnt, COALESCE(SUM(size_bytes), 0) AS total FROM cache_entries GROUP BY namespace;"
                ).fetchall()
                l2_by_ns = {str(r["namespace"]): (int(r["cnt"]), int(r["total"])) for r in ns_rows}
            finally:
                conn.close()

            l1_counts: dict[str, int] = defaultdict(int)
            for ns_name, _ in self._l1:
                l1_counts[ns_name] += 1

            all_ns = set(l2_by_ns.keys()) | set(self._ns_metrics.keys()) | set(l1_counts.keys())
            ns_stats: dict[str, CacheNamespaceStats] = {}
            for ns in sorted(all_ns):
                cnt, b = l2_by_ns.get(ns, (0, 0))
                m = self._ns_metrics.get(ns, {})
                ns_stats[ns] = CacheNamespaceStats(
                    namespace=ns,
                    entries=cnt,
                    total_bytes=b,
                    l1_entries=l1_counts.get(ns, 0),
                    l1_hits=m.get("l1_hits", 0),
                    l2_hits=m.get("l2_hits", 0),
                    misses=m.get("misses", 0),
                    sets=m.get("sets", 0),
                    invalidations=m.get("invalidations", 0),
                )

            total_hits = self._metrics["l1_hits"] + self._metrics["l2_hits"]
            total_reqs = total_hits + self._metrics["misses"]
            hit_rate = round((total_hits / total_reqs) if total_reqs > 0 else 0.0, 4)

            return CacheStatsResponse(
                db_path=str(self.db_path),
                l1_entries=len(self._l1),
                l1_bytes=self._l1_bytes,
                l1_max_entries=self.l1_max_entries,
                l1_max_bytes=self.l1_max_bytes,
                l2_entries=l2_entries,
                l2_bytes=l2_bytes,
                l2_max_bytes=self.l2_max_bytes,
                l1_hits=self._metrics["l1_hits"],
                l2_hits=self._metrics["l2_hits"],
                misses=self._metrics["misses"],
                sets=self._metrics["sets"],
                evictions=self._metrics["evictions"],
                invalidations=self._metrics["invalidations"],
                hit_rate=hit_rate,
                namespaces=ns_stats,
            )
