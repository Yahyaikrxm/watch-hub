import type {
  ActivityResponse,
  DownloadTask,
  LibraryFilter,
  LibrarySort,
  LogEntry,
  MediaDetailsResponse,
  MediaSummary,
  MediaType,
  SeasonEpisode,
  SettingsResponse,
  StreamCandidate,
} from "./types";

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function requestJson<T>(
  url: string,
  init: RequestInit = {},
): Promise<T> {
  const resp = await fetch(url, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init.headers ?? {}),
    },
  });
  if (!resp.ok) {
    let detail = `Request failed with HTTP ${resp.status}`;
    try {
      const payload = (await resp.json()) as { detail?: string };
      if (payload?.detail) detail = payload.detail;
    } catch {
      // keep HTTP message
    }
    throw new ApiError(resp.status, detail);
  }
  return (await resp.json()) as T;
}

export const api = {
  getLibrary(
    params: {
      filter?: LibraryFilter;
      sort?: LibrarySort;
      q?: string;
    },
    signal?: AbortSignal,
  ) {
    const qs = new URLSearchParams();
    if (params.filter) qs.set("filter", params.filter);
    if (params.sort) qs.set("sort", params.sort);
    if (params.q) qs.set("q", params.q);
    return requestJson<{ items: MediaSummary[]; total: number }>(
      `/api/library?${qs.toString()}`,
      { signal },
    );
  },

  searchTmdb(q: string, page = 1, signal?: AbortSignal) {
    const qs = new URLSearchParams({ q, page: String(page) });
    return requestJson<{ items: MediaSummary[]; total: number }>(
      `/api/search?${qs.toString()}`,
      { signal },
    );
  },

  getTrending(signal?: AbortSignal) {
    return requestJson<{ items: MediaSummary[]; total: number }>(
      "/api/trending",
      { signal },
    );
  },

  getMediaDetails(
    mediaType: MediaType,
    tmdbId: number,
    signal?: AbortSignal,
  ) {
    return requestJson<MediaDetailsResponse>(
      `/api/media/${mediaType}/${tmdbId}`,
      { signal },
    );
  },

  getTvSeason(
    tmdbId: number,
    seasonNumber: number,
    signal?: AbortSignal,
  ) {
    return requestJson<{
      tmdb_id: number;
      season_number: number;
      episodes: SeasonEpisode[];
    }>(`/api/media/tv/${tmdbId}/season/${seasonNumber}`, { signal });
  },

  getStreams(
    params: {
      mediaType: MediaType;
      tmdbId: number;
      season?: number;
      episode?: number;
      includeRejected?: boolean;
    },
    signal?: AbortSignal,
  ) {
    const qs = new URLSearchParams({
      media_type: params.mediaType,
      tmdb_id: String(params.tmdbId),
      season: String(params.season ?? 0),
      episode: String(params.episode ?? 0),
      include_rejected: String(Boolean(params.includeRejected)),
    });
    return requestJson<{ items: StreamCandidate[]; total: number }>(
      `/api/streams?${qs.toString()}`,
      { signal },
    );
  },

  selectStream(payload: {
    media_type: MediaType;
    tmdb_id: number;
    season?: number;
    episode?: number;
    candidate: StreamCandidate;
  }) {
    return requestJson<{ ok: boolean }>("/api/streams/select", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  addToWatchlist(mediaType: MediaType, tmdbId: number) {
    return requestJson<{ ok: boolean; in_watchlist: boolean }>(
      "/api/watchlist/add",
      {
        method: "POST",
        body: JSON.stringify({ media_type: mediaType, tmdb_id: tmdbId }),
      },
    );
  },

  removeFromWatchlist(mediaType: MediaType, tmdbId: number) {
    return requestJson<{
      ok: boolean;
      in_watchlist: boolean;
      preserved_local_videos: number;
    }>("/api/watchlist/remove", {
      method: "POST",
      body: JSON.stringify({ media_type: mediaType, tmdb_id: tmdbId }),
    });
  },

  startDownload(payload: {
    media_unit_id?: number;
    media_type?: MediaType;
    tmdb_id?: number;
    season?: number;
    episode?: number;
    candidate?: StreamCandidate;
  }) {
    return requestJson<{ ok: boolean; download: DownloadTask }>(
      "/api/downloads/start",
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
    );
  },

  cancelDownload(downloadId: string) {
    return requestJson<{ ok: boolean; download: DownloadTask }>(
      `/api/downloads/${encodeURIComponent(downloadId)}/cancel`,
      { method: "POST" },
    );
  },

  deleteLocalVideo(mediaUnitId: number) {
    return requestJson<{ ok: boolean; deleted: boolean }>(
      `/api/media/local-video/${mediaUnitId}`,
      { method: "DELETE" },
    );
  },

  getActivity(signal?: AbortSignal) {
    return requestJson<ActivityResponse>("/api/activity", { signal });
  },

  getSettings(signal?: AbortSignal) {
    return requestJson<SettingsResponse>("/api/settings", { signal });
  },

  patchSettings(section: string, updates: Record<string, unknown>) {
    return requestJson<{ ok: boolean; section: string }>(
      `/api/settings/${encodeURIComponent(section)}`,
      {
        method: "PATCH",
        body: JSON.stringify(updates),
      },
    );
  },

  triggerSync(target: string) {
    return requestJson<{ ok: boolean; target: string; result: unknown }>(
      `/api/sync/trigger/${encodeURIComponent(target)}`,
      { method: "POST" },
    );
  },

  getLogs(
    params: { subsystem?: string; limit?: number; level?: string },
    signal?: AbortSignal,
  ) {
    const qs = new URLSearchParams();
    if (params.subsystem) qs.set("subsystem", params.subsystem);
    if (params.limit) qs.set("limit", String(params.limit));
    if (params.level) qs.set("level", params.level);
    return requestJson<{
      subsystem: string;
      entries: LogEntry[];
      total: number;
    }>(`/api/logs?${qs.toString()}`, { signal });
  },
};
