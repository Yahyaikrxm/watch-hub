import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  CalendarClock,
  ChevronDown,
  ChevronUp,
  Download,
  HardDrive,
  Radio,
  X,
} from "lucide-react";
import { api } from "../lib/api";
import type { DownloadTask } from "../lib/types";
import { useToast } from "../components/Toast";

const ACTIVE_STATUSES = new Set([
  "queued",
  "resolving",
  "downloading",
  "finalizing",
]);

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

function formatRelativeTime(epochSeconds: number): string {
  const diff = Math.round(epochSeconds - Date.now() / 1000);
  const abs = Math.abs(diff);
  const future = diff > 0;
  if (abs < 60) return future ? "in <1m" : "just now";
  const mins = Math.round(abs / 60);
  if (mins < 60) return future ? `in ${mins}m` : `${mins}m ago`;
  const hrs = Math.round(mins / 60);
  if (hrs < 48) return future ? `in ${hrs}h` : `${hrs}h ago`;
  const days = Math.round(hrs / 24);
  return future ? `in ${days}d` : `${days}d ago`;
}

function downloadStatusClass(status: DownloadTask["status"]): string {
  if (status === "completed") {
    return "bg-[var(--color-ready-dl)]/15 text-[var(--color-ready-dl)] border-[var(--color-ready-dl)]/35";
  }
  if (status === "failed") {
    return "bg-[var(--color-danger)]/15 text-[var(--color-danger)] border-[var(--color-danger)]/35";
  }
  if (status === "cancelled") {
    return "bg-white/[0.06] text-[var(--color-ink-tertiary)] border-white/10";
  }
  return "bg-[var(--color-accent)]/15 text-[var(--color-accent)] border-[var(--color-accent)]/35";
}

export function ActivityView() {
  const [showRecentAiring, setShowRecentAiring] = useState(false);
  const queryClient = useQueryClient();
  const { showToast } = useToast();

  const activityQuery = useQuery({
    queryKey: ["activity"],
    queryFn: ({ signal }) => api.getActivity(signal),
    refetchInterval: (query) => {
      const dls = query.state.data?.downloads ?? [];
      const hasActive = dls.some((d) => ACTIVE_STATUSES.has(d.status));
      return hasActive ? 2500 : 10000;
    },
  });

  const cancelMutation = useMutation({
    mutationFn: (downloadId: string) => api.cancelDownload(downloadId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["activity"] });
      void queryClient.invalidateQueries({ queryKey: ["activity-badge"] });
      void queryClient.invalidateQueries({ queryKey: ["library"] });
      showToast({ title: "Download cancelled", tone: "info" });
    },
    onError: (err) => {
      showToast({
        title: "Could not cancel download",
        detail: err instanceof Error ? err.message : "Request failed",
        tone: "error",
      });
    },
  });

  const data = activityQuery.data;
  const downloads = data?.downloads ?? [];
  const activeDownloads = downloads.filter((d) =>
    ACTIVE_STATUSES.has(d.status),
  );
  const historyDownloads = downloads
    .filter((d) => !ACTIVE_STATUSES.has(d.status))
    .slice(0, 12);

  const fp = data?.fastplay;
  const usedGb = Number(fp?.cache_used_gb ?? 0);
  const quotaGb = Math.max(1, Number(fp?.cache_quota_gb ?? 80));
  const quotaPct = Math.min(100, (usedGb / quotaGb) * 100);
  const activeStreams = fp?.active_streams ?? [];
  const upcomingAiring = data?.airing?.upcoming ?? [];
  const recentAiring = data?.airing?.recent ?? [];
  const events = data?.events ?? [];

  return (
    <div className="max-w-5xl w-full mx-auto px-4 sm:px-6 pt-[max(1rem,env(safe-area-inset-top,0px))] md:pt-6 pb-28 md:pb-12 flex flex-col gap-6 min-w-0">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h1 className="text-[22px] sm:text-[24px] font-semibold tracking-[-0.025em] text-[var(--color-ink)]">
          Activity
        </h1>
        {!activityQuery.isLoading && (
          <span className="text-[13px] text-[var(--color-ink-secondary)] tabular-nums">
            {activeDownloads.length} downloading · {activeStreams.length} live{" "}
            {activeStreams.length === 1 ? "stream" : "streams"}
          </span>
        )}
      </div>

      {activityQuery.isLoading ? (
        <div className="flex flex-col gap-4" aria-busy="true">
          {Array.from({ length: 3 }).map((_, i) => (
            <div
              key={i}
              className="h-36 rounded-2xl skeleton-shimmer border border-white/[0.06]"
            />
          ))}
        </div>
      ) : activityQuery.isError ? (
        <div className="rounded-2xl bg-[var(--color-surface)] border border-[var(--glass-border)] p-6 text-center">
          <p className="text-[14px] text-[var(--color-danger)]">
            {activityQuery.error instanceof Error
              ? activityQuery.error.message
              : "Could not load activity feed."}
          </p>
          <button
            type="button"
            onClick={() => void activityQuery.refetch()}
            className="interactive-press mt-3 px-4 py-2 rounded-full bg-[var(--color-accent)] text-[13px] font-medium text-white"
          >
            Retry
          </button>
        </div>
      ) : (
        <>
          {/* Downloads Section */}
          <section className="rounded-2xl bg-[var(--color-surface)] border border-[var(--glass-border)] p-4 sm:p-5 flex flex-col gap-3.5">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Download className="w-4 h-4 text-[var(--color-accent)]" />
                <h2 className="text-[16px] font-semibold tracking-[-0.015em]">
                  Downloads
                </h2>
              </div>
              <span className="text-[12px] text-[var(--color-ink-tertiary)] tabular-nums">
                {activeDownloads.length} active
              </span>
            </div>

            {downloads.length === 0 ? (
              <p className="text-[13px] text-[var(--color-ink-secondary)]">
                No downloads yet. Open any movie or episode and choose Download.
              </p>
            ) : (
              <div className="flex flex-col gap-2.5">
                {activeDownloads.map((dl) => (
                  <div
                    key={dl.id}
                    className="rounded-xl bg-[var(--color-surface-elevated)] border border-white/[0.08] p-3.5"
                  >
                    <div className="flex items-start justify-between gap-3">
                      <div className="min-w-0 flex-1">
                        <p className="text-[14px] font-medium text-[var(--color-ink)] truncate">
                          {dl.release_name}
                        </p>
                        <div className="mt-1 flex flex-wrap items-center gap-2 text-[12px] text-[var(--color-ink-secondary)] tabular-nums">
                          <span className="capitalize text-[var(--color-accent)] font-medium">
                            {dl.status}
                          </span>
                          <span>{Math.round(dl.progress_pct)}%</span>
                          <span>{formatSpeed(dl.speed_bps)}</span>
                          <span>
                            {formatBytes(dl.downloaded_bytes)} /{" "}
                            {formatBytes(dl.total_bytes)}
                          </span>
                        </div>
                      </div>
                      <button
                        type="button"
                        disabled={cancelMutation.isPending}
                        onClick={() => cancelMutation.mutate(dl.id)}
                        aria-label={`Cancel download ${dl.release_name}`}
                        className="interactive-press shrink-0 min-h-[34px] px-3 py-1 rounded-xl text-[12px] font-medium inline-flex items-center gap-1 bg-[var(--color-danger)]/15 border border-[var(--color-danger)]/35 text-[var(--color-danger)]"
                      >
                        <X className="w-3.5 h-3.5" />
                        Cancel
                      </button>
                    </div>
                    <div className="mt-2.5 h-1.5 w-full rounded-full bg-white/[0.08] overflow-hidden">
                      <div
                        className="h-full rounded-full bg-[var(--color-accent)] transition-[width] duration-300"
                        style={{
                          width: `${Math.min(100, Math.max(2, dl.progress_pct))}%`,
                        }}
                      />
                    </div>
                  </div>
                ))}

                {historyDownloads.map((dl) => (
                  <div
                    key={dl.id}
                    className="rounded-xl bg-[#111318] border border-white/[0.06] px-3.5 py-2.5 flex items-center justify-between gap-3"
                  >
                    <div className="min-w-0 flex-1">
                      <p className="text-[13px] font-medium text-[var(--color-ink)] truncate">
                        {dl.release_name}
                      </p>
                      <p className="mt-0.5 text-[11px] text-[var(--color-ink-tertiary)] tabular-nums truncate">
                        {formatBytes(dl.total_bytes)} ·{" "}
                        {formatRelativeTime(dl.finished_at ?? dl.updated_at)}
                        {dl.error_message ? ` · ${dl.error_message}` : ""}
                      </p>
                    </div>
                    <span
                      className={`shrink-0 px-2.5 py-0.5 rounded-full text-[11px] font-semibold capitalize border ${downloadStatusClass(dl.status)}`}
                    >
                      {dl.status}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </section>

          {/* Fast-Play Proxy & Live Streams Section */}
          <section className="rounded-2xl bg-[var(--color-surface)] border border-[var(--glass-border)] p-4 sm:p-5 flex flex-col gap-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Radio className="w-4 h-4 text-[var(--color-ready-fast)]" />
                <h2 className="text-[16px] font-semibold tracking-[-0.015em]">
                  Fast-Play Proxy
                </h2>
              </div>
              <span
                className={`px-2.5 py-0.5 rounded-full text-[11px] font-semibold border ${
                  fp?.online
                    ? "bg-[var(--color-ready-dl)]/15 text-[var(--color-ready-dl)] border-[var(--color-ready-dl)]/35"
                    : "bg-[var(--color-danger)]/15 text-[var(--color-danger)] border-[var(--color-danger)]/35"
                }`}
              >
                {fp?.online ? "Online" : "Offline"}
              </span>
            </div>

            <div className="rounded-xl bg-[var(--color-surface-elevated)] border border-white/[0.07] p-3.5">
              <div className="flex flex-wrap items-center justify-between gap-2 text-[13px] tabular-nums">
                <span className="inline-flex items-center gap-1.5 text-[var(--color-ink)] font-medium">
                  <HardDrive className="w-3.5 h-3.5 text-[var(--color-ready-fast)]" />
                  Cache Storage
                </span>
                <span className="text-[var(--color-ink-secondary)]">
                  {usedGb.toFixed(2)} GB / {quotaGb.toFixed(0)} GB ·{" "}
                  {fp?.cached_count ?? 0} cached
                </span>
              </div>
              <div className="mt-2 h-1.5 w-full rounded-full bg-white/[0.08] overflow-hidden">
                <div
                  className="h-full rounded-full bg-[var(--color-ready-fast)] transition-[width] duration-300"
                  style={{ width: `${Math.max(1, quotaPct)}%` }}
                />
              </div>
              <div className="mt-2.5 grid grid-cols-3 gap-2 text-[12px] text-[var(--color-ink-secondary)] tabular-nums">
                <div>
                  Cache hits:{" "}
                  <span className="text-[var(--color-ink)] font-medium">
                    {fp?.cache_hits ?? 0}
                  </span>
                </div>
                <div>
                  Local hits:{" "}
                  <span className="text-[var(--color-ink)] font-medium">
                    {fp?.local_hits ?? 0}
                  </span>
                </div>
                <div>
                  CDN hits:{" "}
                  <span className="text-[var(--color-ink)] font-medium">
                    {fp?.cdn_hits ?? 0}
                  </span>
                </div>
              </div>
            </div>

            {activeStreams.length === 0 ? (
              <p className="text-[13px] text-[var(--color-ink-secondary)]">
                No active playback streams right now.
              </p>
            ) : (
              <div className="flex flex-col gap-2">
                {activeStreams.map((stream) => (
                  <div
                    key={stream.request_id}
                    className="rounded-xl bg-[#111318] border border-white/[0.08] px-3.5 py-2.5 flex items-center justify-between gap-3"
                  >
                    <div className="min-w-0">
                      <p className="text-[13px] font-medium text-[var(--color-ink)] truncate">
                        {stream.title}
                      </p>
                      <p className="mt-0.5 text-[11px] text-[var(--color-ink-tertiary)] tabular-nums">
                        {formatBytes(stream.bytes_sent)} served ·{" "}
                        {formatRelativeTime(stream.started_at)}
                      </p>
                    </div>
                    <span className="shrink-0 px-2.5 py-0.5 rounded-full text-[11px] font-semibold bg-[var(--color-ready-fast)]/15 text-[var(--color-ready-fast)] border border-[var(--color-ready-fast)]/35">
                      {stream.source}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </section>

          {/* Upcoming TV Airing Queue */}
          <section className="rounded-2xl bg-[var(--color-surface)] border border-[var(--glass-border)] p-4 sm:p-5 flex flex-col gap-3">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <CalendarClock className="w-4 h-4 text-[var(--color-amber)]" />
                <h2 className="text-[16px] font-semibold tracking-[-0.015em]">
                  Upcoming Airing Queue
                </h2>
              </div>
              <span className="text-[12px] text-[var(--color-ink-tertiary)] tabular-nums">
                {upcomingAiring.length} scheduled
              </span>
            </div>

            {upcomingAiring.length === 0 ? (
              <p className="text-[13px] text-[var(--color-ink-secondary)]">
                No upcoming TV episodes scheduled for auto-fetch.
              </p>
            ) : (
              <ul className="divide-y divide-white/[0.06] rounded-xl bg-[#111318] border border-white/[0.06]">
                {upcomingAiring.map((item) => {
                  const code = `S${String(item.season).padStart(2, "0")}E${String(item.episode).padStart(2, "0")}`;
                  return (
                    <li
                      key={item.id}
                      className="px-3.5 py-2.5 flex items-center justify-between gap-3"
                    >
                      <div className="min-w-0">
                        <p className="text-[13px] font-medium text-[var(--color-ink)] truncate">
                          {item.title}{" "}
                          <span className="text-[var(--color-accent)] tabular-nums">
                            {code}
                          </span>
                        </p>
                        <p className="mt-0.5 text-[11px] text-[var(--color-ink-tertiary)] truncate">
                          {item.episode_title || "Upcoming episode"} · Airs{" "}
                          <span className="tabular-nums">{item.air_date}</span>
                        </p>
                      </div>
                      <span className="shrink-0 text-[11px] text-[var(--color-ink-secondary)] tabular-nums">
                        Fetch {formatRelativeTime(item.scheduled_fetch_at)}
                      </span>
                    </li>
                  );
                })}
              </ul>
            )}

            {recentAiring.length > 0 && (
              <div>
                <button
                  type="button"
                  aria-expanded={showRecentAiring}
                  onClick={() => setShowRecentAiring((p) => !p)}
                  className="interactive-press inline-flex items-center gap-1.5 text-[12px] font-medium text-[var(--color-ink-secondary)] hover-text"
                >
                  Recent fetches ({recentAiring.length})
                  {showRecentAiring ? (
                    <ChevronUp className="w-3.5 h-3.5" />
                  ) : (
                    <ChevronDown className="w-3.5 h-3.5" />
                  )}
                </button>
                {showRecentAiring && (
                  <ul className="mt-2 divide-y divide-white/[0.06] rounded-xl bg-[#111318] border border-white/[0.06]">
                    {recentAiring.map((item) => {
                      const code = `S${String(item.season).padStart(2, "0")}E${String(item.episode).padStart(2, "0")}`;
                      return (
                        <li
                          key={item.id}
                          className="px-3.5 py-2 flex items-center justify-between gap-3 text-[12px]"
                        >
                          <span className="truncate text-[var(--color-ink)]">
                            {item.title}{" "}
                            <span className="text-[var(--color-ink-secondary)] tabular-nums">
                              {code}
                            </span>
                          </span>
                          <span className="shrink-0 capitalize text-[var(--color-ink-tertiary)]">
                            {item.status}
                          </span>
                        </li>
                      );
                    })}
                  </ul>
                )}
              </div>
            )}
          </section>

          {/* Recent Automation & Sync Events */}
          <section className="rounded-2xl bg-[var(--color-surface)] border border-[var(--glass-border)] p-4 sm:p-5 flex flex-col gap-3">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Activity className="w-4 h-4 text-[var(--color-ink-secondary)]" />
                <h2 className="text-[16px] font-semibold tracking-[-0.015em]">
                  Recent Events
                </h2>
              </div>
              <span className="text-[12px] text-[var(--color-ink-tertiary)] tabular-nums">
                {events.length}
              </span>
            </div>

            {events.length === 0 ? (
              <p className="text-[13px] text-[var(--color-ink-secondary)]">
                No recent automation or sync events recorded.
              </p>
            ) : (
              <ul className="divide-y divide-white/[0.06] rounded-xl bg-[#111318] border border-white/[0.06]">
                {events.slice(0, 20).map((ev) => (
                  <li
                    key={ev.id}
                    className="px-3.5 py-2.5 flex items-start justify-between gap-3"
                  >
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-2">
                        <span className="px-2 py-0.5 rounded bg-white/[0.06] text-[10px] font-semibold uppercase tracking-[0.04em] text-[var(--color-ink-secondary)]">
                          {ev.category}
                        </span>
                        <span className="text-[13px] font-medium text-[var(--color-ink)] truncate">
                          {ev.title}
                        </span>
                      </div>
                      {ev.detail && (
                        <p className="mt-1 text-[12px] text-[var(--color-ink-secondary)] break-words">
                          {ev.detail}
                        </p>
                      )}
                    </div>
                    <span className="shrink-0 text-[11px] text-[var(--color-ink-tertiary)] tabular-nums">
                      {formatRelativeTime(ev.created_at)}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </section>
        </>
      )}
    </div>
  );
}
