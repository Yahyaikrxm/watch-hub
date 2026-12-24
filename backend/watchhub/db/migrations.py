"""SQLite schema migrations for Watch Hub."""

from __future__ import annotations

import time

from watchhub.db.database import Database

CURRENT_SCHEMA_VERSION = 2

SCHEMA_V1_SQL = """
CREATE TABLE IF NOT EXISTS schema_version (
    version INTEGER PRIMARY KEY,
    applied_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS media_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    media_type TEXT NOT NULL CHECK(media_type IN ('movie', 'tv')),
    tmdb_id INTEGER NOT NULL,
    imdb_id TEXT,
    title TEXT NOT NULL,
    original_title TEXT,
    original_language TEXT,
    year INTEGER,
    release_date TEXT,
    runtime_minutes INTEGER,
    overview TEXT,
    poster_path TEXT,
    backdrop_path TEXT,
    vote_average REAL,
    status TEXT,
    num_seasons INTEGER,
    num_episodes INTEGER,
    streaming_available INTEGER NOT NULL DEFAULT 0,
    streaming_checked_at REAL,
    in_watchlist INTEGER NOT NULL DEFAULT 0,
    watchlist_source TEXT CHECK(watchlist_source IN ('letterboxd', 'manual', 'both') OR watchlist_source IS NULL),
    letterboxd_users TEXT NOT NULL DEFAULT '[]',
    added_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    UNIQUE(media_type, tmdb_id)
);

CREATE INDEX IF NOT EXISTS idx_media_items_watchlist ON media_items(in_watchlist);
CREATE INDEX IF NOT EXISTS idx_media_items_imdb ON media_items(imdb_id);

CREATE TABLE IF NOT EXISTS media_units (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    media_item_id INTEGER NOT NULL REFERENCES media_items(id) ON DELETE CASCADE,
    stream_key TEXT NOT NULL UNIQUE,
    season INTEGER NOT NULL DEFAULT 0,
    episode INTEGER NOT NULL DEFAULT 0,
    episode_title TEXT,
    air_date TEXT,
    runtime_minutes INTEGER,
    active_info_hash TEXT,
    active_file_id INTEGER,
    active_release_name TEXT,
    active_size_bytes INTEGER,
    active_resolution TEXT,
    active_hdr TEXT,
    active_audio TEXT,
    active_codec TEXT,
    active_source_badge TEXT,
    manual_override INTEGER NOT NULL DEFAULT 0,
    strm_path TEXT,
    strm_hidden INTEGER NOT NULL DEFAULT 0,
    local_video_path TEXT,
    local_video_size_bytes INTEGER,
    downloaded_at REAL,
    last_played_at REAL,
    watch_completed INTEGER NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL,
    UNIQUE(media_item_id, season, episode)
);

CREATE INDEX IF NOT EXISTS idx_media_units_item ON media_units(media_item_id);
CREATE INDEX IF NOT EXISTS idx_media_units_hash ON media_units(active_info_hash);

CREATE TABLE IF NOT EXISTS fastplay_caches (
    cache_key TEXT PRIMARY KEY,
    info_hash TEXT NOT NULL,
    file_id INTEGER,
    total_size INTEGER NOT NULL DEFAULT 0,
    head_bytes INTEGER NOT NULL DEFAULT 0,
    tail_bytes INTEGER NOT NULL DEFAULT 0,
    tail_start_byte INTEGER NOT NULL DEFAULT 0,
    content_type TEXT NOT NULL DEFAULT 'video/x-matroska',
    remote_cdn_url TEXT,
    cdn_expires_at REAL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending', 'caching', 'ready', 'error')),
    error_message TEXT,
    cached_at REAL,
    last_accessed_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_fastplay_caches_info_hash ON fastplay_caches(info_hash);
CREATE INDEX IF NOT EXISTS idx_fastplay_caches_lru ON fastplay_caches(last_accessed_at);
CREATE INDEX IF NOT EXISTS idx_fastplay_caches_status ON fastplay_caches(status);

CREATE TABLE IF NOT EXISTS downloads (
    id TEXT PRIMARY KEY,
    media_unit_id INTEGER NOT NULL REFERENCES media_units(id) ON DELETE CASCADE,
    info_hash TEXT NOT NULL,
    release_name TEXT NOT NULL,
    quality_label TEXT,
    dest_path TEXT NOT NULL,
    temp_path TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('queued', 'resolving', 'downloading', 'finalizing', 'completed', 'cancelled', 'failed')),
    progress_pct REAL NOT NULL DEFAULT 0,
    downloaded_bytes INTEGER NOT NULL DEFAULT 0,
    total_bytes INTEGER NOT NULL DEFAULT 0,
    speed_bps INTEGER NOT NULL DEFAULT 0,
    eta_seconds INTEGER,
    trigger_source TEXT,
    error_message TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    finished_at REAL
);

CREATE INDEX IF NOT EXISTS idx_downloads_status ON downloads(status);
CREATE INDEX IF NOT EXISTS idx_downloads_unit ON downloads(media_unit_id);

CREATE TABLE IF NOT EXISTS exclusions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    media_type TEXT NOT NULL CHECK(media_type IN ('movie', 'tv', 'unknown')),
    tmdb_id INTEGER,
    imdb_id TEXT,
    normalized_title TEXT NOT NULL,
    year INTEGER,
    created_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_exclusions_tmdb ON exclusions(tmdb_id);
CREATE INDEX IF NOT EXISTS idx_exclusions_imdb ON exclusions(imdb_id);
CREATE INDEX IF NOT EXISTS idx_exclusions_title ON exclusions(normalized_title);

CREATE TABLE IF NOT EXISTS letterboxd_film_cache (
    slug TEXT PRIMARY KEY,
    tmdb_id INTEGER,
    imdb_id TEXT,
    media_type TEXT,
    title TEXT,
    year INTEGER,
    cached_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS airing_queue (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    media_unit_id INTEGER NOT NULL UNIQUE REFERENCES media_units(id) ON DELETE CASCADE,
    air_date TEXT NOT NULL,
    scheduled_fetch_at REAL NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('scheduled', 'fetched', 'skipped', 'failed')),
    updated_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_airing_queue_due ON airing_queue(status, scheduled_fetch_at);

CREATE TABLE IF NOT EXISTS activity_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    category TEXT NOT NULL,
    action TEXT NOT NULL,
    title TEXT NOT NULL,
    detail TEXT,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_activity_events_created ON activity_events(created_at);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at REAL NOT NULL
);
"""


MIGRATION_V2_FASTPLAY_CACHE_KEY_SQL = """
CREATE TABLE fastplay_caches_v2 (
    cache_key TEXT PRIMARY KEY,
    info_hash TEXT NOT NULL,
    file_id INTEGER,
    total_size INTEGER NOT NULL DEFAULT 0,
    head_bytes INTEGER NOT NULL DEFAULT 0,
    tail_bytes INTEGER NOT NULL DEFAULT 0,
    tail_start_byte INTEGER NOT NULL DEFAULT 0,
    content_type TEXT NOT NULL DEFAULT 'video/x-matroska',
    remote_cdn_url TEXT,
    cdn_expires_at REAL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending', 'caching', 'ready', 'error')),
    error_message TEXT,
    cached_at REAL,
    last_accessed_at REAL NOT NULL
);

INSERT INTO fastplay_caches_v2 (
    cache_key, info_hash, file_id, total_size, head_bytes, tail_bytes,
    tail_start_byte, content_type, remote_cdn_url, cdn_expires_at,
    status, error_message, cached_at, last_accessed_at
)
SELECT
    LOWER(fc.info_hash), LOWER(fc.info_hash), fc.file_id, fc.total_size,
    fc.head_bytes, fc.tail_bytes, fc.tail_start_byte, fc.content_type,
    fc.remote_cdn_url, fc.cdn_expires_at, fc.status, fc.error_message,
    fc.cached_at, fc.last_accessed_at
FROM fastplay_caches fc
WHERE NOT EXISTS (
    SELECT 1
    FROM media_units u
    JOIN media_items i ON i.id = u.media_item_id
    WHERE i.media_type = 'tv'
      AND LOWER(u.active_info_hash) = LOWER(fc.info_hash)
);

DROP TABLE fastplay_caches;
ALTER TABLE fastplay_caches_v2 RENAME TO fastplay_caches;
CREATE INDEX IF NOT EXISTS idx_fastplay_caches_info_hash ON fastplay_caches(info_hash);
CREATE INDEX IF NOT EXISTS idx_fastplay_caches_lru ON fastplay_caches(last_accessed_at);
CREATE INDEX IF NOT EXISTS idx_fastplay_caches_status ON fastplay_caches(status);
"""


async def run_migrations(db: Database) -> int:
    """Apply database schema idempotently and return current schema version."""
    await db.executescript(SCHEMA_V1_SQL)

    cols = await db.fetchall("PRAGMA table_info(fastplay_caches)")
    col_names = {str(c["name"]) for c in cols}
    if "cache_key" not in col_names:
        await db.executescript(MIGRATION_V2_FASTPLAY_CACHE_KEY_SQL)

    row = await db.fetchone("SELECT MAX(version) AS v FROM schema_version")
    current = int(row["v"]) if row is not None and row["v"] is not None else 0
    if current < CURRENT_SCHEMA_VERSION:
        await db.execute(
            "INSERT OR IGNORE INTO schema_version (version, applied_at) VALUES (?, ?)",
            (CURRENT_SCHEMA_VERSION, time.time()),
        )
    return CURRENT_SCHEMA_VERSION
