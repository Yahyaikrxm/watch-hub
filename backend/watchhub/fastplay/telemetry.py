"""Thread-safe telemetry tracking for Fast-Play active streams and cache efficiency."""

from __future__ import annotations

import threading
import time
import uuid
from dataclasses import asdict, dataclass
from typing import Any


@dataclass
class ActiveStreamRecord:
    request_id: str
    stream_key: str
    media_unit_id: int
    title: str
    info_hash: str | None
    source: str
    bytes_sent: int
    started_at: float
    cache_key: str | None = None


class FastPlayTelemetry:
    """Tracks live active streams, hit counts, and incremental byte throughput."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.started_at = time.time()
        self._total_requests = 0
        self._cache_hits = 0
        self._cdn_hits = 0
        self._local_hits = 0
        self._bytes_from_cache = 0
        self._bytes_from_cdn = 0
        self._bytes_from_local = 0
        self._active_streams: dict[str, ActiveStreamRecord] = {}

    def register_stream(
        self,
        *,
        stream_key: str,
        media_unit_id: int,
        title: str,
        info_hash: str | None,
        source: str,
        cache_key: str | None = None,
    ) -> str:
        """Register an active GET stream and return its request_id."""
        request_id = uuid.uuid4().hex[:12]
        now = time.time()
        with self._lock:
            self._total_requests += 1
            if source == "LOCAL_DISK":
                self._local_hits += 1
            elif source in {"HEAD_CACHE", "TAIL_CACHE"}:
                self._cache_hits += 1
            elif source == "HYBRID":
                self._cache_hits += 1
                self._cdn_hits += 1
            elif source == "TORBOX_CDN":
                self._cdn_hits += 1

            self._active_streams[request_id] = ActiveStreamRecord(
                request_id=request_id,
                stream_key=stream_key,
                media_unit_id=media_unit_id,
                title=title,
                info_hash=info_hash,
                source=source,
                bytes_sent=0,
                started_at=now,
                cache_key=cache_key,
            )
        return request_id

    def add_bytes(self, request_id: str, segment_kind: str, n_bytes: int) -> None:
        """Increment byte counters immediately as each chunk streams."""
        if n_bytes <= 0:
            return
        with self._lock:
            if segment_kind in {"head", "tail"}:
                self._bytes_from_cache += n_bytes
            elif segment_kind == "cdn":
                self._bytes_from_cdn += n_bytes
            elif segment_kind == "local":
                self._bytes_from_local += n_bytes

            rec = self._active_streams.get(request_id)
            if rec is not None:
                rec.bytes_sent += n_bytes

    def unregister_stream(self, request_id: str) -> None:
        """Remove a finished or aborted stream from active_streams."""
        with self._lock:
            self._active_streams.pop(request_id, None)

    def active_info_hashes(self) -> set[str]:
        """Return cache_keys and info_hashes currently being streamed (protected from LRU eviction)."""
        with self._lock:
            keys: set[str] = set()
            for rec in self._active_streams.values():
                if rec.cache_key:
                    keys.add(rec.cache_key)
                if rec.info_hash:
                    keys.add(rec.info_hash)
            return keys

    def has_active_streams(self) -> bool:
        with self._lock:
            return bool(self._active_streams)

    def snapshot(self, cache_stats: dict[str, Any]) -> dict[str, Any]:
        """Return a thread-safe snapshot of all telemetry and cache disk stats."""
        with self._lock:
            active = [asdict(rec) for rec in self._active_streams.values()]
            used_bytes = int(cache_stats.get("used_bytes", 0))
            quota_gb = float(cache_stats.get("quota_gb", 80.0))
            return {
                "uptime_seconds": round(max(0.0, time.time() - self.started_at), 2),
                "total_requests": self._total_requests,
                "cache_hits": self._cache_hits,
                "cdn_hits": self._cdn_hits,
                "local_hits": self._local_hits,
                "bytes_from_cache": self._bytes_from_cache,
                "bytes_from_cdn": self._bytes_from_cdn,
                "bytes_from_local": self._bytes_from_local,
                "cache_used_bytes": used_bytes,
                "cache_used_gb": round(used_bytes / (1024**3), 3),
                "cache_quota_gb": quota_gb,
                "cached_count": int(cache_stats.get("cached_count", 0)),
                "active_streams": active,
            }
