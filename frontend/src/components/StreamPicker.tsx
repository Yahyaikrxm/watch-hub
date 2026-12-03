import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Download, RefreshCw } from "lucide-react";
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
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <h3 className="text-[14px] font-semibold text-[var(--color-ink)]">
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
                ? "bg-[var(--color-accent)]/15 border-[var(--color-accent)]/40 text-[var(--color-accent)]"
                : "bg-white/[0.04] border-[var(--glass-border)] text-[var(--color-ink-secondary)] hover-surface"
            }`}
          >
            Include filtered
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
        <div className="flex flex-col gap-2" aria-busy="true">
          {Array.from({ length: 3 }).map((_, idx) => (
            <div key={idx} className="h-20 rounded-xl skeleton-shimmer" />
          ))}
        </div>
      ) : streamsQuery.isError ? (
        <div className="py-4 text-center">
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
        <p className="py-4 text-[13px] text-[var(--color-ink-secondary)] text-center">
          No matching streams found. Try enabling “Include filtered”.
        </p>
      ) : (
        <ul className="flex flex-col gap-2.5">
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

            const specs = [
              `Score ${candidate.score}`,
              candidate.is_cached ? "Cached" : "Uncached",
              `${candidate.seeders} seeds`,
              candidate.resolution === "2160p" ? "4K" : candidate.resolution,
              candidate.hdr,
              candidate.audio,
              `${candidate.size_gb.toFixed(2)} GB`,
            ]
              .filter(Boolean)
              .join(" · ");

            return (
              <li
                key={`${candidate.info_hash}:${candidate.file_id ?? "0"}`}
                className={`rounded-xl px-3.5 py-3 border transition-colors ${
                  isPrimary
                    ? "bg-[var(--color-accent)]/[0.06] border-[var(--color-accent)]/45"
                    : "bg-[var(--color-surface-elevated)] border-white/[0.06]"
                }`}
              >
                <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2.5">
                  <div className="min-w-0 flex-1">
                    <p
                      title={candidate.release_name}
                      className="text-[13px] font-medium text-[var(--color-ink)] truncate"
                    >
                      {candidate.release_name}
                    </p>
                    <p className="mt-1 text-[12px] text-[var(--color-ink-secondary)] tabular-nums truncate">
                      {specs}
                    </p>
                    {candidate.rejected_reason && (
                      <p className="mt-1 text-[11px] text-[var(--color-ink-tertiary)] truncate">
                        {candidate.rejected_reason.replace(/_/g, " ")}
                      </p>
                    )}
                  </div>

                  <div className="flex items-center gap-2 shrink-0">
                    <button
                      type="button"
                      disabled={isPrimary || isSelecting}
                      onClick={() => selectMutation.mutate(candidate)}
                      className={`interactive-press h-8 px-3 rounded-lg text-[12px] font-semibold inline-flex items-center gap-1 transition-colors ${
                        isPrimary
                          ? "bg-[var(--color-accent)]/15 text-[var(--color-accent)] cursor-default"
                          : "bg-white/[0.07] text-[var(--color-ink)] hover-surface"
                      }`}
                    >
                      {isPrimary && <Check className="w-3.5 h-3.5" />}
                      {isSelecting
                        ? "Saving…"
                        : isPrimary
                          ? "Primary"
                          : "Make Primary"}
                    </button>

                    <button
                      type="button"
                      disabled={isStartingDl}
                      aria-label={`Download ${candidate.release_name}`}
                      onClick={() => downloadMutation.mutate(candidate)}
                      className="interactive-press w-8 h-8 rounded-lg inline-flex items-center justify-center bg-white/[0.07] text-[var(--color-ink)] hover-surface disabled:opacity-50"
                    >
                      <Download className="w-3.5 h-3.5" />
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
