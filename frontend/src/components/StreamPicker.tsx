import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Download, RefreshCw, Sparkles } from "lucide-react";
import { api } from "../lib/api";
import type { MediaType, StreamCandidate } from "../lib/types";
import { useToast } from "./Toast";

interface StreamPickerProps {
  mediaType: MediaType;
  tmdbId: number;
  season?: number;
  episode?: number;
  activeInfoHash?: string | null;
  onPrimaryChanged?: () => void;
  onDownloadStarted?: () => void;
}

export function StreamPicker({
  mediaType,
  tmdbId,
  season = 0,
  episode = 0,
  activeInfoHash,
  onPrimaryChanged,
  onDownloadStarted,
}: StreamPickerProps) {
  const [includeRejected, setIncludeRejected] = useState(false);
  const [pendingSelectHash, setPendingSelectHash] = useState<string | null>(
    null,
  );
  const [pendingDownloadHash, setPendingDownloadHash] = useState<string | null>(
    null,
  );

  const queryClient = useQueryClient();
  const { showToast } = useToast();

  const effectiveSeason = mediaType === "movie" ? 0 : season;
  const effectiveEpisode = mediaType === "movie" ? 0 : episode;

  const streamsQuery = useQuery({
    queryKey: [
      "streams",
      mediaType,
      tmdbId,
      effectiveSeason,
      effectiveEpisode,
      includeRejected,
    ],
    queryFn: ({ signal }) =>
      api.getStreams(
        {
          mediaType,
          tmdbId,
          season: effectiveSeason,
          episode: effectiveEpisode,
          includeRejected,
        },
        signal,
      ),
  });

  const invalidateAfterMutation = () => {
    void queryClient.invalidateQueries({
      queryKey: ["media-details", mediaType, tmdbId],
    });
    if (mediaType === "tv") {
      void queryClient.invalidateQueries({
        queryKey: ["tv-season", tmdbId, effectiveSeason],
      });
    }
    void queryClient.invalidateQueries({
      queryKey: ["streams", mediaType, tmdbId, effectiveSeason, effectiveEpisode],
    });
    void queryClient.invalidateQueries({ queryKey: ["library"] });
    void queryClient.invalidateQueries({ queryKey: ["activity"] });
    void queryClient.invalidateQueries({ queryKey: ["activity-badge"] });
  };

  const selectMutation = useMutation({
    mutationFn: (candidate: StreamCandidate) =>
      api.selectStream({
        media_type: mediaType,
        tmdb_id: tmdbId,
        season: effectiveSeason,
        episode: effectiveEpisode,
        candidate,
      }),
    onMutate: (candidate) => {
      setPendingSelectHash(candidate.info_hash);
    },
    onSuccess: (_data, candidate) => {
      invalidateAfterMutation();
      showToast({
        title: "Primary stream updated",
        detail: candidate.release_name,
        tone: "success",
      });
      onPrimaryChanged?.();
    },
    onError: (err) => {
      showToast({
        title: "Could not switch primary stream",
        detail: err instanceof Error ? err.message : "Request failed",
        tone: "error",
      });
    },
    onSettled: () => {
      setPendingSelectHash(null);
    },
  });

  const downloadMutation = useMutation({
    mutationFn: (candidate: StreamCandidate) =>
      api.startDownload({
        media_type: mediaType,
        tmdb_id: tmdbId,
        season: effectiveSeason,
        episode: effectiveEpisode,
        candidate,
      }),
    onMutate: (candidate) => {
      setPendingDownloadHash(candidate.info_hash);
    },
    onSuccess: (_data, candidate) => {
      invalidateAfterMutation();
      showToast({
        title: "Download started",
        detail: candidate.release_name,
        tone: "success",
      });
      onDownloadStarted?.();
    },
    onError: (err) => {
      showToast({
        title: "Could not start download",
        detail: err instanceof Error ? err.message : "Request failed",
        tone: "error",
      });
    },
    onSettled: () => {
      setPendingDownloadHash(null);
    },
  });

  const candidates = streamsQuery.data?.items ?? [];

  return (
    <div className="rounded-2xl bg-[var(--color-surface-elevated)] border border-[var(--glass-border)] p-3.5 sm:p-4">
      <div className="flex flex-wrap items-center justify-between gap-2 pb-3 border-b border-white/[0.06]">
        <div className="flex items-center gap-2">
          <h3 className="text-[15px] font-semibold tracking-[-0.01em] text-[var(--color-ink)]">
            Available Streams
          </h3>
          {!streamsQuery.isLoading && (
            <span className="text-[12px] text-[var(--color-ink-tertiary)] tabular-nums">
              {candidates.length}
            </span>
          )}
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            role="switch"
            aria-checked={includeRejected}
            onClick={() => setIncludeRejected((prev) => !prev)}
            className={`interactive-press px-2.5 py-1 rounded-full text-[12px] font-medium border transition-colors ${
              includeRejected
                ? "bg-[var(--color-amber)]/15 border-[var(--color-amber)]/40 text-[var(--color-amber)]"
                : "bg-white/[0.04] border-[var(--glass-border)] text-[var(--color-ink-secondary)] hover-surface"
            }`}
          >
            Include rejected
          </button>

          <button
            type="button"
            onClick={() => void streamsQuery.refetch()}
            disabled={streamsQuery.isFetching}
            aria-label="Refresh streams"
            className="interactive-press w-8 h-8 rounded-full bg-white/[0.05] border border-[var(--glass-border)] flex items-center justify-center text-[var(--color-ink-secondary)] hover-surface hover-text disabled:opacity-50"
          >
            <RefreshCw
              className={`w-3.5 h-3.5 ${streamsQuery.isFetching ? "animate-spin" : ""}`}
            />
          </button>
        </div>
      </div>

      {streamsQuery.isLoading ? (
        <div className="pt-3 flex flex-col gap-2.5" aria-busy="true">
          {Array.from({ length: 3 }).map((_, idx) => (
            <div
              key={idx}
              className="h-24 rounded-xl skeleton-shimmer border border-white/[0.05]"
            />
          ))}
        </div>
      ) : streamsQuery.isError ? (
        <div className="pt-4 pb-2 text-center">
          <p className="text-[13px] text-[var(--color-danger)]">
            {streamsQuery.error instanceof Error
              ? streamsQuery.error.message
              : "Failed to query streams"}
          </p>
          <button
            type="button"
            onClick={() => void streamsQuery.refetch()}
            className="interactive-press mt-2.5 px-3.5 py-1.5 rounded-full bg-white/[0.08] text-[13px] font-medium text-[var(--color-ink)]"
          >
            Try Again
          </button>
        </div>
      ) : candidates.length === 0 ? (
        <p className="pt-4 pb-2 text-[13px] text-[var(--color-ink-secondary)] text-center">
          No matching streams found for this title. Try enabling “Include rejected”.
        </p>
      ) : (
        <ul className="pt-3 flex flex-col gap-2.5">
          {candidates.map((candidate) => {
            const isPrimary =
              candidate.is_primary ||
              (Boolean(activeInfoHash) &&
                candidate.info_hash.toLowerCase() ===
                  activeInfoHash?.toLowerCase());
            const isSelecting =
              selectMutation.isPending &&
              pendingSelectHash === candidate.info_hash;
            const isStartingDl =
              downloadMutation.isPending &&
              pendingDownloadHash === candidate.info_hash;

            return (
              <li
                key={`${candidate.info_hash}:${candidate.file_id ?? "0"}`}
                className={`rounded-xl p-3 border transition-colors ${
                  isPrimary
                    ? "bg-[var(--color-accent)]/[0.08] border-[var(--color-accent)]/40"
                    : "bg-[#121419] border-white/[0.07]"
                }`}
              >
                <div className="flex flex-col sm:flex-row sm:items-start justify-between gap-2.5">
                  <div className="min-w-0 flex-1">
                    <div className="flex items-start gap-2">
                      <p className="text-[13px] font-medium text-[var(--color-ink)] leading-snug break-words line-clamp-2 flex-1">
                        {candidate.release_name}
                      </p>
                      {isPrimary && (
                        <span className="shrink-0 inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-semibold bg-[var(--color-accent)]/20 text-[var(--color-accent)] border border-[var(--color-accent)]/35">
                          <Sparkles className="w-3 h-3" />
                          Primary
                        </span>
                      )}
                    </div>

                    <div className="mt-2 flex flex-wrap items-center gap-1.5 text-[11px] tabular-nums">
                      <span className="px-2 py-0.5 rounded-md bg-white/[0.07] text-[var(--color-ink)] font-semibold">
                        Score {candidate.score}
                      </span>

                      <span
                        className={`px-2 py-0.5 rounded-md font-medium border ${
                          candidate.is_cached
                            ? "bg-[var(--color-ready-fast)]/12 text-[var(--color-ready-fast)] border-[var(--color-ready-fast)]/30"
                            : "bg-white/[0.03] text-[var(--color-ink-tertiary)] border-white/[0.08]"
                        }`}
                      >
                        {candidate.is_cached ? "Cached" : "Uncached"}
                      </span>

                      <span className="px-2 py-0.5 rounded-md bg-white/[0.05] text-[var(--color-ink-secondary)]">
                        {candidate.seeders} seeds
                      </span>

                      <span className="px-2 py-0.5 rounded-md bg-white/[0.05] text-[var(--color-ink)] font-medium">
                        {candidate.resolution === "2160p"
                          ? "4K"
                          : candidate.resolution}
                      </span>

                      {candidate.hdr && (
                        <span className="px-2 py-0.5 rounded-md bg-[var(--color-amber)]/15 text-[var(--color-amber)] font-medium">
                          {candidate.hdr}
                        </span>
                      )}

                      {candidate.codec && (
                        <span className="px-2 py-0.5 rounded-md bg-white/[0.05] text-[var(--color-ink-secondary)]">
                          {candidate.codec}
                        </span>
                      )}

                      {candidate.audio && (
                        <span className="px-2 py-0.5 rounded-md bg-white/[0.05] text-[var(--color-ink-secondary)]">
                          {candidate.audio}
                        </span>
                      )}

                      <span className="px-2 py-0.5 rounded-md bg-white/[0.05] text-[var(--color-ink)]">
                        {candidate.size_gb.toFixed(2)} GB
                      </span>

                      <span className="px-2 py-0.5 rounded-md bg-white/[0.04] text-[var(--color-ink-tertiary)]">
                        {candidate.indexer}
                      </span>
                    </div>

                    {candidate.rejected_reason && (
                      <p className="mt-1.5 text-[11px] text-[var(--color-danger)]">
                        Filtered: {candidate.rejected_reason}
                      </p>
                    )}
                  </div>

                  <div className="flex items-center gap-2 shrink-0 pt-0.5">
                    <button
                      type="button"
                      disabled={isPrimary || isSelecting}
                      onClick={() => selectMutation.mutate(candidate)}
                      className={`interactive-press min-h-[36px] px-3 py-1.5 rounded-xl text-[12px] font-medium inline-flex items-center gap-1.5 border transition-colors ${
                        isPrimary
                          ? "bg-white/[0.04] border-white/[0.08] text-[var(--color-ink-tertiary)] cursor-default"
                          : "bg-white/[0.07] border-[var(--glass-highlight)] text-[var(--color-ink)] hover-surface"
                      }`}
                    >
                      <Check className="w-3.5 h-3.5" />
                      {isSelecting
                        ? "Saving…"
                        : isPrimary
                          ? "Selected"
                          : "Make Primary"}
                    </button>

                    <button
                      type="button"
                      disabled={isStartingDl}
                      onClick={() => downloadMutation.mutate(candidate)}
                      className="interactive-press min-h-[36px] px-3 py-1.5 rounded-xl text-[12px] font-medium inline-flex items-center gap-1.5 bg-[var(--color-accent)] text-white disabled:opacity-60"
                    >
                      <Download className="w-3.5 h-3.5" />
                      {isStartingDl ? "Starting…" : "Download"}
                    </button>
                  </div>
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
