"""Typed Pydantic domain and API schemas for Watch Hub."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class MediaItem(BaseModel):
    id: int
    media_type: Literal["movie", "tv"]
    tmdb_id: int
    imdb_id: str | None = None
    title: str
    original_title: str | None = None
    original_language: str | None = None
    year: int | None = None
    release_date: str | None = None
    runtime_minutes: int | None = None
    overview: str | None = None
    poster_path: str | None = None
    backdrop_path: str | None = None
    vote_average: float | None = None
    status: str | None = None
    num_seasons: int | None = None
    num_episodes: int | None = None
    streaming_available: bool = False
    streaming_checked_at: float | None = None
    in_watchlist: bool = False
    watchlist_source: Literal["letterboxd", "manual", "both"] | None = None
    letterboxd_users: list[str] = Field(default_factory=list)
    added_at: float
    updated_at: float


class MediaUnit(BaseModel):
    id: int
    media_item_id: int
    stream_key: str
    season: int = 0
    episode: int = 0
    episode_title: str | None = None
    air_date: str | None = None
    runtime_minutes: int | None = None
    active_info_hash: str | None = None
    active_file_id: int | None = None
    active_release_name: str | None = None
    active_size_bytes: int | None = None
    active_resolution: str | None = None
    active_hdr: str | None = None
    active_audio: str | None = None
    active_codec: str | None = None
    active_source_badge: str | None = None
    manual_override: bool = False
    strm_path: str | None = None
    strm_hidden: bool = False
    local_video_path: str | None = None
    local_video_size_bytes: int | None = None
    downloaded_at: float | None = None
    last_played_at: float | None = None
    watch_completed: bool = False
    updated_at: float


class FastPlayCacheRecord(BaseModel):
    info_hash: str
    file_id: int | None = None
    total_size: int = 0
    head_bytes: int = 0
    tail_bytes: int = 0
    tail_start_byte: int = 0
    content_type: str = "video/x-matroska"
    cdn_expires_at: float | None = None
    status: Literal["pending", "caching", "ready", "error"] = "pending"
    error_message: str | None = None
    cached_at: float | None = None
    last_accessed_at: float


class StreamCandidate(BaseModel):
    info_hash: str
    file_id: int | None = None
    release_name: str
    size_bytes: int = 0
    size_gb: float = 0.0
    score: float = 0.0
    is_cached: bool = False
    seeders: int = 0
    indexer: str = ""
    resolution: str = ""
    hdr: str | None = None
    codec: str | None = None
    audio: str | None = None
    source_badge: str | None = None
    languages: list[str] = Field(default_factory=list)
    is_primary: bool = False
    rejected_reason: str | None = None


class DownloadTask(BaseModel):
    id: str
    media_unit_id: int
    info_hash: str
    release_name: str
    quality_label: str | None = None
    dest_path: str
    temp_path: str
    status: Literal[
        "queued",
        "resolving",
        "downloading",
        "finalizing",
        "completed",
        "cancelled",
        "failed",
    ]
    progress_pct: float = 0.0
    downloaded_bytes: int = 0
    total_bytes: int = 0
    speed_bps: int = 0
    eta_seconds: int | None = None
    trigger_source: str | None = None
    error_message: str | None = None
    created_at: float
    updated_at: float
    finished_at: float | None = None


class ActiveStreamInfo(BaseModel):
    request_id: str
    stream_key: str
    media_unit_id: int
    title: str
    info_hash: str | None = None
    source: str
    bytes_sent: int = 0
    started_at: float


class FastPlayStatus(BaseModel):
    uptime_seconds: float
    total_requests: int
    cache_hits: int
    cdn_hits: int
    local_hits: int
    bytes_from_cache: int
    bytes_from_cdn: int
    bytes_from_local: int
    cache_used_bytes: int
    cache_used_gb: float
    cache_quota_gb: float
    cached_count: int
    active_streams: list[ActiveStreamInfo] = Field(default_factory=list)


class LogEntry(BaseModel):
    timestamp: float
    iso_time: str
    level: str
    subsystem: str
    message: str
    context: dict[str, Any] = Field(default_factory=dict)
