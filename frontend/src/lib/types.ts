export type TabId = "library" | "activity" | "settings";

export type MediaType = "movie" | "tv";

export type StorageState = "downloaded" | "fast_cached" | "strm" | "none";

export type LibraryFilter =
  | "all"
  | "movies"
  | "tv"
  | "watchlist"
  | "downloaded"
  | "fast_cached";

export type LibrarySort = "title" | "added" | "year" | "rating";

export interface MediaSummary {
  id?: number;
  media_type: MediaType;
  tmdb_id: number;
  imdb_id?: string | null;
  title: string;
  original_title?: string | null;
  original_language?: string | null;
  year?: number | null;
  release_date?: string | null;
  runtime_minutes?: number | null;
  poster_path?: string | null;
  backdrop_path?: string | null;
  vote_average?: number | null;
  overview?: string | null;
  status?: string | null;
  num_seasons?: number | null;
  num_episodes?: number | null;
  streaming_available?: boolean;
  in_watchlist: boolean;
  watchlist_source?: "letterboxd" | "manual" | "both" | null;
  letterboxd_users: string[];
  has_local_video: boolean;
  has_fast_cache: boolean;
  has_strm: boolean;
  storage_state: StorageState;
  active_resolution?: string | null;
  active_hdr?: string | null;
  active_audio?: string | null;
  added_at?: number;
}

export interface DownloadTask {
  id: string;
  media_unit_id: number;
  info_hash: string;
  release_name: string;
  quality_label?: string | null;
  dest_path: string;
  temp_path: string;
  status:
    | "queued"
    | "resolving"
    | "downloading"
    | "finalizing"
    | "completed"
    | "cancelled"
    | "failed";
  progress_pct: number;
  downloaded_bytes: number;
  total_bytes: number;
  speed_bps: number;
  eta_seconds?: number | null;
  trigger_source?: string | null;
  error_message?: string | null;
  created_at: number;
  updated_at: number;
  finished_at?: number | null;
}

export interface MediaUnitDetail {
  id: number;
  media_item_id: number;
  stream_key: string;
  season: number;
  episode: number;
  episode_title?: string | null;
  air_date?: string | null;
  runtime_minutes?: number | null;
  active_info_hash?: string | null;
  active_file_id?: number | null;
  active_release_name?: string | null;
  active_size_bytes?: number | null;
  active_resolution?: string | null;
  active_hdr?: string | null;
  active_audio?: string | null;
  active_codec?: string | null;
  active_source_badge?: string | null;
  manual_override: boolean | number;
  strm_path?: string | null;
  strm_hidden: boolean | number;
  local_video_path?: string | null;
  local_video_size_bytes?: number | null;
  downloaded_at?: number | null;
  last_played_at?: number | null;
  watch_completed: boolean | number;
  has_local_video: boolean;
  has_fast_cache: boolean;
  has_strm: boolean;
  storage_state: StorageState;
  cache_status?: string | null;
  active_download?: DownloadTask | null;
  infuse_url?: string | null;
}

export interface SeasonMeta {
  season_number: number;
  name: string;
  episode_count: number;
  air_date?: string | null;
  poster_path?: string | null;
}

export interface MediaDetailsResponse extends MediaSummary {
  seasons: SeasonMeta[];
  units: MediaUnitDetail[];
}

export interface SeasonEpisode {
  season: number;
  episode: number;
  episode_title?: string | null;
  air_date?: string | null;
  runtime_minutes?: number | null;
  overview?: string | null;
  still_path?: string | null;
  media_unit_id?: number | null;
  stream_key: string;
  has_local_video: boolean;
  has_fast_cache: boolean;
  has_strm: boolean;
  storage_state: StorageState;
  active_info_hash?: string | null;
  active_release_name?: string | null;
  active_resolution?: string | null;
  active_hdr?: string | null;
  active_audio?: string | null;
  active_source_badge?: string | null;
  manual_override: boolean;
  active_download?: DownloadTask | null;
  infuse_url?: string | null;
}

export interface StreamCandidate {
  info_hash: string;
  file_id?: number | null;
  release_name: string;
  size_bytes: number;
  size_gb: number;
  score: number;
  is_cached: boolean;
  seeders: number;
  indexer: string;
  resolution: string;
  hdr?: string | null;
  codec?: string | null;
  audio?: string | null;
  source_badge?: string | null;
  languages: string[];
  is_primary: boolean;
  rejected_reason?: string | null;
}

export interface ActiveStreamInfo {
  request_id: string;
  stream_key: string;
  media_unit_id: number;
  title: string;
  info_hash?: string | null;
  source: string;
  bytes_sent: number;
  started_at: number;
}

export interface AiringItem {
  id: number;
  media_unit_id: number;
  air_date: string;
  scheduled_fetch_at: number;
  status: string;
  season: number;
  episode: number;
  episode_title?: string | null;
  stream_key: string;
  tmdb_id: number;
  title: string;
  year?: number | null;
  poster_path?: string | null;
}

export interface ActivityEvent {
  id: number;
  category: string;
  action: string;
  title: string;
  detail?: string | null;
  metadata: Record<string, unknown>;
  created_at: number;
}

export interface ActivityResponse {
  downloads: DownloadTask[];
  fastplay: {
    online?: boolean;
    uptime_seconds?: number;
    total_requests?: number;
    cache_hits?: number;
    cdn_hits?: number;
    local_hits?: number;
    bytes_from_cache?: number;
    bytes_from_cdn?: number;
    bytes_from_local?: number;
    cache_used_bytes?: number;
    cache_used_gb?: number;
    cache_quota_gb?: number;
    cached_count?: number;
    active_streams: ActiveStreamInfo[];
  };
  airing: {
    upcoming: AiringItem[];
    recent: AiringItem[];
  };
  events: ActivityEvent[];
}

export interface SettingsResponse {
  settings: {
    letterboxd: {
      users: string[];
      sync_interval_minutes: number;
      two_way_cleanup: boolean;
      digital_release_gate: boolean;
      provider_region: string;
    };
    scorer: {
      profile: string;
      max_gb_per_hour: number;
      only_cached: boolean;
      prefer_original_language: boolean;
    };
    fastplay: {
      auto_cache_enabled: boolean;
      auto_cache_interval_seconds: number;
      head_seconds: number;
      safety_margin: number;
      min_head_mb: number;
      max_head_mb: number;
      tail_mb: number;
      lru_quota_gb: number;
    };
    automation: {
      enabled: boolean;
      download_current_episode: boolean;
      download_next_episode: boolean;
      schedule_airing_shows: boolean;
      airing_delay_hours: number;
    };
    janitor: {
      enabled: boolean;
      unwatched_retention_days: number;
      completed_retention_days: number;
    };
    datesync: {
      enabled: boolean;
      debounce_seconds: number;
    };
  };
  secrets: {
    tmdb_configured: boolean;
    torbox_configured: boolean;
    jellyfin_configured: boolean;
  };
  fast_play_public_host: string;
}

export interface LogEntry {
  timestamp: number;
  iso_time: string;
  level: string;
  subsystem: string;
  message: string;
  context: Record<string, unknown>;
}
