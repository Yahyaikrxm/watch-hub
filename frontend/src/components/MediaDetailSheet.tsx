import { useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { motion, useDragControls, type PanInfo } from "motion/react";
import {
  Bookmark,
  Check,
  ChevronDown,
  ChevronUp,
  Download,
  ExternalLink,
  Film,
  Trash2,
  Tv,
  X,
} from "lucide-react";
import { api } from "../lib/api";
import { SPRING_DEFAULT, SPRING_SHEET_FLICK } from "../lib/motion";
import type {
  DownloadTask,
  MediaSummary,
  SeasonEpisode,
  SeasonMeta,
} from "../lib/types";
import { StreamPicker } from "./StreamPicker";
import { useToast } from "./Toast";

interface MediaDetailSheetProps {
  media: MediaSummary;
  onClose: () => void;
}

const ACTIVE_DL_STATUSES = new Set([
  "queued",
  "resolving",
  "downloading",
  "finalizing",
]);

function useIsDesktop(): boolean {
  const [isDesktop, setIsDesktop] = useState(() =>
    typeof window !== "undefined"
      ? window.matchMedia("(min-width: 768px)").matches
      : true,
  );

  useEffect(() => {
    const mq = window.matchMedia("(min-width: 768px)");
    const update = () => setIsDesktop(mq.matches);
    update();
    mq.addEventListener("change", update);
    return () => mq.removeEventListener("change", update);
  }, []);

  return isDesktop;
}

function formatBytes(bytes?: number | null): string {
  if (!bytes || bytes <= 0) return "0 B";
  const gb = bytes / (1024 * 1024 * 1024);
  if (gb >= 1) return `${gb.toFixed(2)} GB`;
  const mb = bytes / (1024 * 1024);
  return `${mb.toFixed(1)} MB`;
}

function formatSpeed(bps?: number | null): string {
  if (!bps || bps <= 0) return "0 MB/s";
  return `${(bps / (1024 * 1024)).toFixed(1)} MB/s`;
}

function formatEta(seconds?: number | null): string {
  if (seconds === null || seconds === undefined || seconds < 0) return "—";
  const mins = Math.floor(seconds / 60);
  const secs = Math.floor(seconds % 60);
  if (mins >= 60) {
    const hrs = Math.floor(mins / 60);
    return `${hrs}h ${mins % 60}m`;
  }
  return mins > 0 ? `${mins}m ${secs}s` : `${secs}s`;
}

export function MediaDetailSheet({ media, onClose }: MediaDetailSheetProps) {
  const isDesktop = useIsDesktop();
  const dragControls = useDragControls();
  const queryClient = useQueryClient();
  const { showToast } = useToast();

  const [selectedSeason, setSelectedSeason] = useState<number | null>(null);
  const [selectedEpisode, setSelectedEpisode] = useState<number | null>(null);
  const [streamsExpanded, setStreamsExpanded] = useState(false);
  const [confirmDeleteUnitId, setConfirmDeleteUnitId] = useState<number | null>(
    null,
  );
  const [overviewExpanded, setOverviewExpanded] = useState(false);
  const [isOverviewTruncated, setIsOverviewTruncated] = useState(false);
  const overviewRef = useRef<HTMLParagraphElement>(null);

  useEffect(() => {
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.body.style.overflow = prevOverflow;
    };
  }, []);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        onClose();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [onClose]);

  const detailsQuery = useQuery({
    queryKey: ["media-details", media.media_type, media.tmdb_id],
    queryFn: ({ signal }) =>
      api.getMediaDetails(media.media_type, media.tmdb_id, signal),
    refetchInterval: (query) => {
      const units = query.state.data?.units ?? [];
      const hasActive = units.some(
        (u) =>
          u.active_download &&
          ACTIVE_DL_STATUSES.has(u.active_download.status),
      );
      return hasActive ? 2500 : false;
    },
  });

  const details = detailsQuery.data;
  const displayOverview = details?.overview ?? media.overview;

  // Measure actual DOM truncation so "Read more" never appears unless text actually overflows
  useEffect(() => {
    const el = overviewRef.current;
    if (!el || overviewExpanded) return;
    const check = () => {
      setIsOverviewTruncated(el.scrollHeight > el.clientHeight + 2);
    };
    check();
    const ro = new ResizeObserver(check);
    ro.observe(el);
    return () => ro.disconnect();
  }, [displayOverview, overviewExpanded]);

  const seasons = useMemo<SeasonMeta[]>(() => {
    if (media.media_type !== "tv") return [];
    const fromDetails = details?.seasons ?? [];
    if (fromDetails.length > 0) {
      return [...fromDetails].sort((a, b) => a.season_number - b.season_number);
    }
    const unitSeasons = Array.from(
      new Set((details?.units ?? []).map((u) => u.season)),
    ).sort((a, b) => a - b);
    return unitSeasons.map((num) => ({
      season_number: num,
      name: num === 0 ? "Specials" : `Season ${num}`,
      episode_count: (details?.units ?? []).filter((u) => u.season === num)
        .length,
    }));
  }, [media.media_type, details]);

  useEffect(() => {
    if (media.media_type !== "tv") return;
    if (selectedSeason !== null) return;
    if (seasons.length === 0) return;
    const preferred =
      seasons.find((s) => s.season_number >= 1) ?? seasons[0];
    setSelectedSeason(preferred.season_number);
  }, [media.media_type, seasons, selectedSeason]);

  const activeSeasonNumber =
    media.media_type === "tv" && selectedSeason !== null ? selectedSeason : 0;

  const seasonQuery = useQuery({
    queryKey: ["tv-season", media.tmdb_id, activeSeasonNumber],
    queryFn: ({ signal }) =>
      api.getTvSeason(media.tmdb_id, activeSeasonNumber, signal),
    enabled: media.media_type === "tv" && selectedSeason !== null,
    refetchInterval: (query) => {
      const eps = query.state.data?.episodes ?? [];
      const hasActive = eps.some(
        (ep) =>
          ep.active_download &&
          ACTIVE_DL_STATUSES.has(ep.active_download.status),
      );
      return hasActive ? 2500 : false;
    },
  });

  const seasonEpisodes = useMemo<SeasonEpisode[]>(() => {
    if (media.media_type !== "tv") return [];
    const fromApi = seasonQuery.data?.episodes ?? [];
    if (fromApi.length > 0) return fromApi;
    if (!details || selectedSeason === null) return [];
    return details.units
      .filter((u) => u.season === selectedSeason)
      .map((u) => ({
        season: u.season,
        episode: u.episode,
        episode_title: u.episode_title,
        air_date: u.air_date,
        runtime_minutes: u.runtime_minutes,
        media_unit_id: u.id,
        stream_key: u.stream_key,
        has_local_video: u.has_local_video,
        has_fast_cache: u.has_fast_cache,
        has_strm: u.has_strm,
        storage_state: u.storage_state,
        active_info_hash: u.active_info_hash,
        active_release_name: u.active_release_name,
        active_resolution: u.active_resolution,
        active_hdr: u.active_hdr,
        active_audio: u.active_audio,
        active_source_badge: u.active_source_badge,
        manual_override: Boolean(u.manual_override),
        active_download: u.active_download ?? null,
        infuse_url: u.infuse_url ?? null,
      }));
  }, [media.media_type, seasonQuery.data, details, selectedSeason]);

  useEffect(() => {
    if (media.media_type !== "tv") return;
    if (seasonEpisodes.length === 0) {
      setSelectedEpisode(null);
      return;
    }
    const stillExists = seasonEpisodes.some(
      (ep) => ep.episode === selectedEpisode,
    );
    if (!stillExists) {
      setSelectedEpisode(seasonEpisodes[0].episode);
    }
  }, [media.media_type, seasonEpisodes, selectedEpisode]);

  const activeMovieUnit =
    media.media_type === "movie" ? details?.units?.[0] ?? null : null;

  const activeTvEpisode = useMemo(() => {
    if (media.media_type !== "tv" || selectedEpisode === null) return null;
    return (
      seasonEpisodes.find((ep) => ep.episode === selectedEpisode) ??
      seasonEpisodes[0] ??
      null
    );
  }, [media.media_type, seasonEpisodes, selectedEpisode]);

  const currentUnitId =
    media.media_type === "movie"
      ? activeMovieUnit?.id ?? null
      : activeTvEpisode?.media_unit_id ?? null;

  useEffect(() => {
    setConfirmDeleteUnitId(null);
  }, [currentUnitId, activeSeasonNumber, selectedEpisode]);

  const currentDownload: DownloadTask | null =
    media.media_type === "movie"
      ? activeMovieUnit?.active_download ?? null
      : activeTvEpisode?.active_download ?? null;

  const isCurrentlyDownloading =
    currentDownload !== null &&
    ACTIVE_DL_STATUSES.has(currentDownload.status);

  const currentInfoHash =
    media.media_type === "movie"
      ? activeMovieUnit?.active_info_hash
      : activeTvEpisode?.active_info_hash;

  const currentResolution =
    media.media_type === "movie"
      ? activeMovieUnit?.active_resolution
      : activeTvEpisode?.active_resolution;

  const currentHdr =
    media.media_type === "movie"
      ? activeMovieUnit?.active_hdr
      : activeTvEpisode?.active_hdr;

  const currentAudio =
    media.media_type === "movie"
      ? activeMovieUnit?.active_audio
      : activeTvEpisode?.active_audio;

  const currentInfuseUrl =
    media.media_type === "movie"
      ? activeMovieUnit?.infuse_url
      : activeTvEpisode?.infuse_url;

  const currentHasLocalVideo =
    media.media_type === "movie"
      ? Boolean(activeMovieUnit?.has_local_video)
      : Boolean(activeTvEpisode?.has_local_video);

  const invalidateAll = () => {
    void queryClient.invalidateQueries({
      queryKey: ["media-details", media.media_type, media.tmdb_id],
    });
    if (media.media_type === "tv" && selectedSeason !== null) {
      void queryClient.invalidateQueries({
        queryKey: ["tv-season", media.tmdb_id, selectedSeason],
      });
    }
    void queryClient.invalidateQueries({ queryKey: ["library"] });
    void queryClient.invalidateQueries({ queryKey: ["activity"] });
    void queryClient.invalidateQueries({ queryKey: ["activity-badge"] });
  };

  const addWatchlistMutation = useMutation({
    mutationFn: () => api.addToWatchlist(media.media_type, media.tmdb_id),
    onSuccess: () => {
      invalidateAll();
      showToast({
        title: "Added to Watchlist",
        detail: media.title,
        tone: "success",
      });
    },
    onError: (err) => {
      showToast({
        title: "Could not add to Watchlist",
        detail: err instanceof Error ? err.message : "Request failed",
        tone: "error",
      });
    },
  });

  const removeWatchlistMutation = useMutation({
    mutationFn: () => api.removeFromWatchlist(media.media_type, media.tmdb_id),
    onSuccess: (res) => {
      invalidateAll();
      showToast({
        title: "Removed from Watchlist",
        detail:
          res.preserved_local_videos > 0
            ? `Preserved ${res.preserved_local_videos} local video(s) on disk.`
            : media.title,
        tone: "info",
      });
    },
    onError: (err) => {
      showToast({
        title: "Could not remove from Watchlist",
        detail: err instanceof Error ? err.message : "Request failed",
        tone: "error",
      });
    },
  });

  const startDownloadMutation = useMutation({
    mutationFn: () =>
      api.startDownload({
        media_type: media.media_type,
        tmdb_id: media.tmdb_id,
        season: media.media_type === "tv" ? activeSeasonNumber : 0,
        episode:
          media.media_type === "tv" ? (activeTvEpisode?.episode ?? 1) : 0,
      }),
    onSuccess: () => {
      invalidateAll();
      showToast({
        title: "Download started",
        detail:
          media.media_type === "tv" && activeTvEpisode
            ? `${media.title} S${String(activeSeasonNumber).padStart(2, "0")}E${String(activeTvEpisode.episode).padStart(2, "0")}`
            : media.title,
        tone: "success",
      });
    },
    onError: (err) => {
      showToast({
        title: "Could not start download",
        detail: err instanceof Error ? err.message : "Request failed",
        tone: "error",
      });
    },
  });

  const cancelDownloadMutation = useMutation({
    mutationFn: (downloadId: string) => api.cancelDownload(downloadId),
    onSuccess: () => {
      invalidateAll();
      showToast({
        title: "Download cancelled",
        tone: "info",
      });
    },
    onError: (err) => {
      showToast({
        title: "Could not cancel download",
        detail: err instanceof Error ? err.message : "Request failed",
        tone: "error",
      });
    },
  });

  const deleteLocalMutation = useMutation({
    mutationFn: (unitId: number) => api.deleteLocalVideo(unitId),
    onSuccess: () => {
      setConfirmDeleteUnitId(null);
      invalidateAll();
      showToast({
        title: "Local video deleted",
        detail: "Watchlist membership and stream proxy preserved.",
        tone: "info",
      });
    },
    onError: (err) => {
      showToast({
        title: "Could not delete local video",
        detail: err instanceof Error ? err.message : "Request failed",
        tone: "error",
      });
    },
  });

  const handleSheetDragEnd = (
    _event: MouseEvent | TouchEvent | PointerEvent,
    info: PanInfo,
  ) => {
    const projected = info.offset.y + info.velocity.y * 0.2;
    if (projected > 140 || info.velocity.y > 600) {
      onClose();
    }
  };

  const displayTitle = details?.title ?? media.title;
  const displayYear = details?.year ?? media.year;
  const displayRuntime = details?.runtime_minutes ?? media.runtime_minutes;
  const displayRating = details?.vote_average ?? media.vote_average;
  const displayBackdrop = details?.backdrop_path ?? media.backdrop_path;
  const displayPoster = details?.poster_path ?? media.poster_path;
  const inWatchlist = details?.in_watchlist ?? media.in_watchlist;

  const targetSeason = media.media_type === "tv" ? activeSeasonNumber : 0;
  const targetEpisode =
    media.media_type === "tv" ? (activeTvEpisode?.episode ?? 1) : 0;

  const specSummary = [
    currentResolution === "2160p" ? "4K" : currentResolution,
    currentHdr,
    currentAudio,
  ]
    .filter(Boolean)
    .join(" · ");

  return (
    <motion.div
      role="dialog"
      aria-modal="true"
      aria-label={displayTitle}
      initial={{ opacity: 0 }}
      animate={{ opacity: 1 }}
      exit={{ opacity: 0 }}
      transition={{ duration: 0.18 }}
      onClick={onClose}
      className="fixed inset-0 z-50 flex items-end md:items-stretch md:justify-end bg-[var(--scrim-bg)] p-0 md:p-6"
    >
      <motion.div
        onClick={(e) => e.stopPropagation()}
        initial={isDesktop ? { x: 40, opacity: 0 } : { y: "100%" }}
        animate={isDesktop ? { x: 0, opacity: 1 } : { y: 0 }}
        exit={isDesktop ? { x: 32, opacity: 0 } : { y: "100%" }}
        transition={
          isDesktop
            ? SPRING_DEFAULT
            : {
                y: SPRING_DEFAULT,
                default: SPRING_SHEET_FLICK,
              }
        }
        drag={isDesktop ? false : "y"}
        dragControls={dragControls}
        dragListener={false}
        dragConstraints={{ top: 0, bottom: 0 }}
        dragElastic={{ top: 0.08, bottom: 0.45 }}
        onDragEnd={isDesktop ? undefined : handleSheetDragEnd}
        className="w-full md:w-[560px] md:max-w-full max-h-[92dvh] md:max-h-full flex flex-col rounded-t-3xl md:rounded-2xl bg-[var(--color-surface)] border border-[var(--glass-border)] shadow-2xl overflow-hidden"
      >
        {/* Mobile Drag Handle */}
        {!isDesktop && (
          <div
            onPointerDown={(e) => dragControls.start(e)}
            className="shrink-0 pt-2.5 pb-1.5 flex justify-center cursor-grab active:cursor-grabbing touch-none bg-[var(--color-surface)]"
          >
            <div className="w-10 h-1 rounded-full bg-white/25" />
          </div>
        )}

        {/* Scrollable Sheet Body */}
        <div className="flex-1 min-h-0 overflow-y-auto overscroll-contain pb-[max(1.5rem,env(safe-area-inset-bottom,0px))]">
          {/* Theatrical Backdrop Hero */}
          <div className="relative overflow-hidden bg-[#070709]">
            {displayBackdrop && (
              <img
                src={`https://image.tmdb.org/t/p/w1280${displayBackdrop}`}
                alt=""
                className="absolute inset-0 w-full h-full object-cover opacity-55"
              />
            )}
            <div
              aria-hidden="true"
              className="absolute inset-0 bg-gradient-to-b from-black/15 via-[var(--color-surface)]/70 to-[var(--color-surface)]"
            />

            <button
              type="button"
              onClick={onClose}
              aria-label="Close detail dialog"
              className="interactive-press absolute top-3.5 right-3.5 z-20 w-8 h-8 rounded-full bg-black/65 border border-white/15 flex items-center justify-center text-[var(--color-ink)] hover-surface"
            >
              <X className="w-4 h-4" />
            </button>

            <div className="relative z-10 px-5 sm:px-6 pt-10 pb-4 flex items-end gap-4">
              <div className="w-20 sm:w-24 aspect-[2/3] shrink-0 rounded-lg overflow-hidden bg-[var(--color-surface-elevated)] border border-white/15 shadow-2xl">
                {displayPoster ? (
                  <img
                    src={`https://image.tmdb.org/t/p/w342${displayPoster}`}
                    alt=""
                    className="w-full h-full object-cover"
                  />
                ) : (
                  <div className="w-full h-full flex items-center justify-center text-[var(--color-ink-tertiary)]">
                    {media.media_type === "tv" ? (
                      <Tv className="w-6 h-6" />
                    ) : (
                      <Film className="w-6 h-6" />
                    )}
                  </div>
                )}
              </div>

              <div className="min-w-0 flex-1 pr-6">
                <h2 className="text-[22px] sm:text-[24px] font-semibold tracking-[-0.025em] text-[var(--color-ink)] leading-tight truncate">
                  {displayTitle}
                </h2>

                <div className="mt-1.5 flex flex-wrap items-center gap-x-2.5 gap-y-1 text-[13px] text-[var(--color-ink-secondary)] tabular-nums truncate">
                  {displayYear && <span>{displayYear}</span>}
                  {displayRuntime ? <span>{displayRuntime} min</span> : null}
                  {displayRating ? (
                    <span>★ {Number(displayRating).toFixed(1)}</span>
                  ) : null}
                  {specSummary && <span>{specSummary}</span>}
                </div>
              </div>
            </div>
          </div>

          <div className="px-5 sm:px-6 pt-2 flex flex-col gap-5">
            {/* Overview (Expand toggle rendered strictly if DOM text overflows 3 lines) */}
            {displayOverview && (
              <div>
                <p
                  ref={overviewRef}
                  className={`text-[14px] text-[var(--color-ink-secondary)] leading-relaxed ${
                    overviewExpanded ? "" : "line-clamp-3"
                  }`}
                >
                  {displayOverview}
                </p>
                {(isOverviewTruncated || overviewExpanded) && (
                  <button
                    type="button"
                    onClick={() => setOverviewExpanded((p) => !p)}
                    className="mt-1 text-[12px] font-medium text-[var(--color-accent)] hover:underline"
                  >
                    {overviewExpanded ? "Show less" : "Read more"}
                  </button>
                )}
              </div>
            )}

            {/* Primary & Orthogonal Actions */}
            <div className="flex flex-wrap items-center gap-2">
              {currentInfuseUrl ? (
                <a
                  href={currentInfuseUrl}
                  rel="noopener noreferrer"
                  className="interactive-press h-10 px-4 rounded-xl text-[14px] font-semibold inline-flex items-center gap-1.5 bg-[var(--color-accent)] text-[#0b0b0d]"
                >
                  <ExternalLink className="w-4 h-4" />
                  Play in Infuse
                </a>
              ) : null}

              {isCurrentlyDownloading && currentDownload ? (
                <button
                  type="button"
                  disabled={cancelDownloadMutation.isPending}
                  onClick={() =>
                    cancelDownloadMutation.mutate(currentDownload.id)
                  }
                  className="interactive-press h-10 px-4 rounded-xl text-[13px] font-medium inline-flex items-center gap-1.5 bg-[var(--color-danger)]/15 border border-[var(--color-danger)]/35 text-[var(--color-danger)] disabled:opacity-50"
                >
                  <X className="w-4 h-4" />
                  {cancelDownloadMutation.isPending
                    ? "Cancelling…"
                    : "Cancel Download"}
                </button>
              ) : !currentHasLocalVideo ? (
                <button
                  type="button"
                  disabled={
                    startDownloadMutation.isPending ||
                    (media.media_type === "tv" && !activeTvEpisode)
                  }
                  onClick={() => startDownloadMutation.mutate()}
                  className={`interactive-press h-10 px-4 rounded-xl text-[13px] font-medium inline-flex items-center gap-1.5 disabled:opacity-50 ${
                    !currentInfuseUrl
                      ? "bg-[var(--color-accent)] text-[#0b0b0d] font-semibold"
                      : "bg-white/[0.06] border border-[var(--glass-border)] text-[var(--color-ink)] hover-surface"
                  }`}
                >
                  <Download className="w-4 h-4" />
                  {startDownloadMutation.isPending
                    ? "Starting…"
                    : "Download"}
                </button>
              ) : null}

              {inWatchlist ? (
                <button
                  type="button"
                  disabled={removeWatchlistMutation.isPending}
                  onClick={() => removeWatchlistMutation.mutate()}
                  className="interactive-press h-10 px-3.5 rounded-xl text-[13px] font-medium inline-flex items-center gap-1.5 bg-white/[0.06] border border-[var(--glass-border)] text-[var(--color-ink)] hover-surface disabled:opacity-50"
                >
                  <Bookmark className="w-4 h-4 fill-[var(--color-accent)] text-[var(--color-accent)]" />
                  {removeWatchlistMutation.isPending
                    ? "Removing…"
                    : "In Watchlist"}
                </button>
              ) : (
                <button
                  type="button"
                  disabled={addWatchlistMutation.isPending}
                  onClick={() => addWatchlistMutation.mutate()}
                  className="interactive-press h-10 px-3.5 rounded-xl text-[13px] font-medium inline-flex items-center gap-1.5 bg-white/[0.06] border border-[var(--glass-border)] text-[var(--color-ink)] hover-surface disabled:opacity-50"
                >
                  <Bookmark className="w-4 h-4" />
                  {addWatchlistMutation.isPending
                    ? "Adding…"
                    : "Add to Watchlist"}
                </button>
              )}

              {currentHasLocalVideo &&
                currentUnitId &&
                (confirmDeleteUnitId === currentUnitId ? (
                  <div className="inline-flex items-center gap-1.5">
                    <button
                      type="button"
                      disabled={deleteLocalMutation.isPending}
                      onClick={() =>
                        deleteLocalMutation.mutate(currentUnitId)
                      }
                      className="interactive-press h-10 px-3.5 rounded-xl text-[13px] font-medium inline-flex items-center gap-1.5 bg-[var(--color-danger)] text-white disabled:opacity-50"
                    >
                      <Trash2 className="w-4 h-4" />
                      {deleteLocalMutation.isPending
                        ? "Deleting…"
                        : "Confirm Delete"}
                    </button>
                    <button
                      type="button"
                      onClick={() => setConfirmDeleteUnitId(null)}
                      className="interactive-press h-10 px-3 rounded-xl text-[13px] font-medium bg-white/[0.06] text-[var(--color-ink-secondary)]"
                    >
                      Keep
                    </button>
                  </div>
                ) : (
                  <button
                    type="button"
                    onClick={() => setConfirmDeleteUnitId(currentUnitId)}
                    aria-label="Delete local video"
                    className="interactive-press h-10 px-3.5 rounded-xl text-[13px] font-medium inline-flex items-center gap-1.5 bg-white/[0.05] border border-[var(--glass-border)] text-[var(--color-ink-secondary)] hover:text-[var(--color-danger)]"
                  >
                    <Trash2 className="w-4 h-4" />
                    Downloaded
                  </button>
                ))}
            </div>

            {/* Active Download Progress Bar */}
            {isCurrentlyDownloading && currentDownload && (
              <div className="rounded-xl bg-[var(--color-surface-elevated)] border border-white/[0.07] p-3">
                <div className="flex items-center justify-between gap-2 text-[12px] tabular-nums">
                  <span className="font-medium text-[var(--color-ink)] capitalize truncate">
                    {currentDownload.status}…{" "}
                    {Math.round(currentDownload.progress_pct)}%
                  </span>
                  <span className="text-[var(--color-ink-secondary)] shrink-0">
                    {formatSpeed(currentDownload.speed_bps)} · ETA{" "}
                    {formatEta(currentDownload.eta_seconds)}
                  </span>
                </div>
                <div className="mt-2 h-1.5 w-full rounded-full bg-white/[0.08] overflow-hidden">
                  <div
                    className="h-full rounded-full bg-[var(--color-accent)] transition-[width] duration-300"
                    style={{
                      width: `${Math.min(100, Math.max(2, currentDownload.progress_pct))}%`,
                    }}
                  />
                </div>
                <div className="mt-1.5 text-[11px] text-[var(--color-ink-tertiary)] tabular-nums">
                  {formatBytes(currentDownload.downloaded_bytes)} /{" "}
                  {formatBytes(currentDownload.total_bytes)}
                </div>
              </div>
            )}

            {/* TV Show Seasons (0 = Specials through N) & Episode Picker */}
            {media.media_type === "tv" && (
              <section aria-label="Seasons and episodes" className="flex flex-col gap-3">
                {seasons.length > 0 && (
                  <div
                    role="tablist"
                    aria-label="Seasons"
                    className="flex items-center gap-5 overflow-x-auto no-scrollbar border-b border-white/[0.07]"
                  >
                    {seasons.map((s) => {
                      const active = selectedSeason === s.season_number;
                      const label =
                        s.season_number === 0
                          ? "Specials"
                          : `Season ${s.season_number}`;
                      return (
                        <button
                          key={s.season_number}
                          type="button"
                          role="tab"
                          aria-selected={active}
                          onClick={() => {
                            setSelectedSeason(s.season_number);
                            setSelectedEpisode(null);
                          }}
                          className={`relative interactive-press shrink-0 pb-2.5 text-[13px] font-medium transition-colors ${
                            active
                              ? "text-[var(--color-ink)]"
                              : "text-[var(--color-ink-secondary)] hover-text"
                          }`}
                        >
                          {label}
                          {active && (
                            <span
                              aria-hidden="true"
                              className="absolute inset-x-0 bottom-0 h-[2px] rounded-full bg-[var(--color-accent)]"
                            />
                          )}
                        </button>
                      );
                    })}
                  </div>
                )}

                {seasonQuery.isLoading ? (
                  <div className="h-28 rounded-xl skeleton-shimmer" />
                ) : seasonEpisodes.length === 0 ? (
                  <p className="text-[13px] text-[var(--color-ink-secondary)]">
                    No episode metadata available for this season yet.
                  </p>
                ) : (
                  <div className="max-h-52 overflow-y-auto overscroll-contain rounded-xl bg-[var(--color-surface-elevated)] border border-white/[0.06] divide-y divide-white/[0.05]">
                    {seasonEpisodes.map((ep) => {
                      const isSelected = activeTvEpisode?.episode === ep.episode;
                      const code = `S${String(ep.season).padStart(2, "0")}E${String(ep.episode).padStart(2, "0")}`;
                      const epDownloading =
                        ep.active_download &&
                        ACTIVE_DL_STATUSES.has(ep.active_download.status);

                      return (
                        <button
                          key={ep.stream_key}
                          type="button"
                          onClick={() => setSelectedEpisode(ep.episode)}
                          className={`w-full text-left px-3.5 py-2.5 flex items-center justify-between gap-3 transition-colors ${
                            isSelected
                              ? "bg-[var(--color-accent)]/12"
                              : "hover-surface"
                          }`}
                        >
                          <div className="min-w-0 flex-1">
                            <div className="flex items-center gap-2.5 min-w-0">
                              <span
                                className={`text-[12px] font-semibold tabular-nums shrink-0 ${
                                  isSelected
                                    ? "text-[var(--color-accent)]"
                                    : "text-[var(--color-ink-tertiary)]"
                                }`}
                              >
                                {code}
                              </span>
                              <span className="text-[13px] font-medium text-[var(--color-ink)] truncate">
                                {ep.episode_title || `Episode ${ep.episode}`}
                              </span>
                            </div>
                            {epDownloading && ep.active_download && (
                              <div className="mt-0.5 text-[11px] text-[var(--color-accent)] tabular-nums">
                                Downloading {Math.round(ep.active_download.progress_pct)}%
                              </div>
                            )}
                          </div>

                          <div className="shrink-0">
                            {ep.has_local_video ? (
                              <Check className="w-4 h-4 text-[var(--color-accent)]" />
                            ) : (
                              <span className="text-[12px] text-[var(--color-ink-tertiary)]">
                                {isSelected ? "Selected" : ""}
                              </span>
                            )}
                          </div>
                        </button>
                      );
                    })}
                  </div>
                )}
              </section>
            )}

            {/* Streams Disclosure Header */}
            <div className="pt-2 border-t border-white/[0.07] flex items-center justify-between gap-2">
              <span className="text-[13px] font-medium text-[var(--color-ink-secondary)]">
                {media.media_type === "tv" && activeTvEpisode
                  ? `Episode S${String(activeSeasonNumber).padStart(2, "0")}E${String(activeTvEpisode.episode).padStart(2, "0")} streams`
                  : "Streams"}
              </span>
              <button
                type="button"
                aria-expanded={streamsExpanded}
                onClick={() => setStreamsExpanded((prev) => !prev)}
                className="interactive-press px-3 py-1.5 rounded-lg text-[13px] font-medium inline-flex items-center gap-1.5 bg-white/[0.06] border border-[var(--glass-border)] text-[var(--color-ink)] hover-surface"
              >
                More Streams
                {streamsExpanded ? (
                  <ChevronUp className="w-4 h-4" />
                ) : (
                  <ChevronDown className="w-4 h-4" />
                )}
              </button>
            </div>

            {streamsExpanded && (
              <StreamPicker
                mediaType={media.media_type}
                tmdbId={media.tmdb_id}
                season={targetSeason}
                episode={targetEpisode}
                activeInfoHash={currentInfoHash}
                onPrimaryChanged={invalidateAll}
                onDownloadStarted={invalidateAll}
              />
            )}
          </div>
        </div>
      </motion.div>
    </motion.div>
  );
}
