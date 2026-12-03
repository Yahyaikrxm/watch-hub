import { useEffect, useState, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  CheckCircle2,
  Plus,
  RefreshCw,
  ShieldCheck,
  Terminal,
  X,
} from "lucide-react";
import { api } from "../lib/api";
import type { SettingsResponse } from "../lib/types";
import { useToast } from "../components/Toast";

type SettingsMap = SettingsResponse["settings"];

const SUBSYSTEMS = [
  "all",
  "core",
  "fastplay",
  "letterboxd",
  "fetcher",
  "automation",
  "datesync",
] as const;

const LOG_LEVELS = ["ALL", "INFO", "WARNING", "ERROR"] as const;

const INPUT_CLASS =
  "w-full h-10 px-3 rounded-xl bg-[var(--color-surface-elevated)] border border-[var(--glass-border)] text-[16px] sm:text-[14px] text-[var(--color-ink)] placeholder:text-[var(--color-ink-tertiary)] focus:border-[var(--color-accent)] focus:outline-none tabular-nums";

const LABEL_CLASS =
  "block text-[13px] font-medium text-[var(--color-ink-secondary)] mb-1.5";

interface ToggleRowProps {
  label: string;
  description?: string;
  checked: boolean;
  onChange: (next: boolean) => void;
}

function ToggleRow({ label, description, checked, onChange }: ToggleRowProps) {
  return (
    <div className="flex items-center justify-between gap-4 py-1.5">
      <div className="min-w-0">
        <p className="text-[14px] font-medium text-[var(--color-ink)]">
          {label}
        </p>
        {description && (
          <p className="mt-0.5 text-[12px] text-[var(--color-ink-tertiary)]">
            {description}
          </p>
        )}
      </div>
      <button
        type="button"
        role="switch"
        aria-checked={checked}
        aria-label={label}
        onClick={() => onChange(!checked)}
        className={`interactive-press shrink-0 w-12 h-7 rounded-full p-0.5 transition-colors border ${
          checked
            ? "bg-[var(--color-accent)] border-[var(--color-accent)]"
            : "bg-white/[0.08] border-white/[0.12]"
        }`}
      >
        <span
          className={`block w-5.5 h-5.5 rounded-full bg-white shadow transition-transform ${
            checked ? "translate-x-5" : "translate-x-0"
          }`}
        />
      </button>
    </div>
  );
}

interface SettingsCardProps {
  title: string;
  description?: string;
  footer?: ReactNode;
  children: ReactNode;
}

function SettingsCard({
  title,
  description,
  footer,
  children,
}: SettingsCardProps) {
  return (
    <section className="rounded-2xl bg-[var(--color-surface)] border border-[var(--glass-border)] p-4 sm:p-5 flex flex-col gap-4">
      <div>
        <h2 className="text-[16px] font-semibold tracking-[-0.015em] text-[var(--color-ink)]">
          {title}
        </h2>
        {description && (
          <p className="mt-0.5 text-[13px] text-[var(--color-ink-secondary)]">
            {description}
          </p>
        )}
      </div>
      <div className="flex flex-col gap-3.5">{children}</div>
      {footer && (
        <div className="pt-3 border-t border-white/[0.06] flex flex-wrap items-center gap-2">
          {footer}
        </div>
      )}
    </section>
  );
}

function levelBadgeClass(level: string): string {
  const upper = level.toUpperCase();
  if (upper === "ERROR" || upper === "CRITICAL") {
    return "text-[var(--color-danger)]";
  }
  if (upper === "WARNING") {
    return "text-[var(--color-accent)]";
  }
  return "text-[var(--color-ink-secondary)]";
}

export function SettingsView() {
  const queryClient = useQueryClient();
  const { showToast } = useToast();

  const settingsQuery = useQuery({
    queryKey: ["settings"],
    queryFn: ({ signal }) => api.getSettings(signal),
  });

  const [draft, setDraft] = useState<SettingsMap | null>(null);
  const [newUserInput, setNewUserInput] = useState("");
  const [logSubsystem, setLogSubsystem] = useState<string>("all");
  const [logLevel, setLogLevel] = useState<string>("ALL");

  useEffect(() => {
    if (settingsQuery.data?.settings) {
      setDraft(structuredClone(settingsQuery.data.settings));
    }
  }, [settingsQuery.data]);

  const logsQuery = useQuery({
    queryKey: ["logs", logSubsystem, logLevel],
    queryFn: ({ signal }) =>
      api.getLogs(
        {
          subsystem: logSubsystem,
          limit: 150,
          level: logLevel === "ALL" ? undefined : logLevel,
        },
        signal,
      ),
    refetchInterval: 5000,
  });

  const saveMutation = useMutation({
    mutationFn: ({
      section,
      updates,
    }: {
      section: keyof SettingsMap;
      updates: Record<string, unknown>;
    }) => api.patchSettings(section, updates),
    onSuccess: (_res, vars) => {
      void queryClient.invalidateQueries({ queryKey: ["settings"] });
      showToast({
        title: `Saved ${vars.section} settings`,
        tone: "success",
      });
    },
    onError: (err) => {
      showToast({
        title: "Could not save settings",
        detail: err instanceof Error ? err.message : "Request failed",
        tone: "error",
      });
    },
  });

  const triggerMutation = useMutation({
    mutationFn: (target: string) => api.triggerSync(target),
    onSuccess: (_res, target) => {
      void queryClient.invalidateQueries({ queryKey: ["library"] });
      void queryClient.invalidateQueries({ queryKey: ["activity"] });
      void queryClient.invalidateQueries({ queryKey: ["activity-badge"] });
      void queryClient.invalidateQueries({ queryKey: ["logs"] });
      showToast({
        title: `Triggered ${target}`,
        tone: "success",
      });
    },
    onError: (err) => {
      showToast({
        title: "Sync action failed",
        detail: err instanceof Error ? err.message : "Request failed",
        tone: "error",
      });
    },
  });

  const handleAddUser = () => {
    const cleaned = newUserInput.trim().replace(/^@/, "");
    if (!cleaned || !draft) return;
    if (draft.letterboxd.users.includes(cleaned)) {
      setNewUserInput("");
      return;
    }
    setDraft({
      ...draft,
      letterboxd: {
        ...draft.letterboxd,
        users: [...draft.letterboxd.users, cleaned],
      },
    });
    setNewUserInput("");
  };

  const handleRemoveUser = (username: string) => {
    if (!draft) return;
    setDraft({
      ...draft,
      letterboxd: {
        ...draft.letterboxd,
        users: draft.letterboxd.users.filter((u) => u !== username),
      },
    });
  };

  const secrets = settingsQuery.data?.secrets;
  const publicHost = settingsQuery.data?.fast_play_public_host;
  const logEntries = logsQuery.data?.entries ?? [];

  return (
    <div className="max-w-4xl w-full mx-auto px-4 sm:px-6 pt-[max(1rem,env(safe-area-inset-top,0px))] md:pt-5 pb-28 md:pb-14 flex flex-col gap-5 min-w-0">
      <div className="flex flex-wrap items-baseline justify-between gap-2 pb-3 border-b border-white/[0.07]">
        <h1 className="text-[22px] sm:text-[24px] font-semibold tracking-[-0.025em] text-[var(--color-ink)]">
          Settings
        </h1>
        {publicHost && (
          <span className="text-[12px] text-[var(--color-ink-tertiary)] tabular-nums">
            Fast-Play: {publicHost}
          </span>
        )}
      </div>

      {settingsQuery.isLoading || !draft ? (
        <div className="flex flex-col gap-4" aria-busy="true">
          {Array.from({ length: 4 }).map((_, i) => (
            <div
              key={i}
              className="h-44 rounded-2xl skeleton-shimmer border border-white/[0.06]"
            />
          ))}
        </div>
      ) : settingsQuery.isError ? (
        <div className="rounded-2xl bg-[var(--color-surface)] border border-[var(--glass-border)] p-6 text-center">
          <p className="text-[14px] text-[var(--color-danger)]">
            {settingsQuery.error instanceof Error
              ? settingsQuery.error.message
              : "Could not load settings."}
          </p>
          <button
            type="button"
            onClick={() => void settingsQuery.refetch()}
            className="interactive-press mt-3 px-4 py-2 rounded-full bg-[var(--color-accent)] text-[13px] font-semibold text-[#0b0b0d]"
          >
            Retry
          </button>
        </div>
      ) : (
        <>
          {/* Letterboxd Sync */}
          <SettingsCard
            title="Letterboxd Sync"
            description="Followed watchlists, sync cadence, and digital release filtering."
            footer={
              <>
                <button
                  type="button"
                  disabled={saveMutation.isPending}
                  onClick={() =>
                    saveMutation.mutate({
                      section: "letterboxd",
                      updates: draft.letterboxd,
                    })
                  }
                  className="interactive-press min-h-[38px] px-4 py-1.5 rounded-xl bg-[var(--color-accent)] text-[13px] font-semibold text-[#0b0b0d] disabled:opacity-50"
                >
                  Save
                </button>
                <button
                  type="button"
                  disabled={triggerMutation.isPending}
                  onClick={() => triggerMutation.mutate("letterboxd")}
                  className="interactive-press min-h-[38px] px-3.5 py-1.5 rounded-xl bg-white/[0.06] border border-[var(--glass-border)] text-[13px] font-medium text-[var(--color-ink)] hover-surface disabled:opacity-50"
                >
                  Sync Now
                </button>
                <button
                  type="button"
                  disabled={triggerMutation.isPending}
                  onClick={() => triggerMutation.mutate("fetcher")}
                  className="interactive-press min-h-[38px] px-3.5 py-1.5 rounded-xl bg-white/[0.06] border border-[var(--glass-border)] text-[13px] font-medium text-[var(--color-ink)] hover-surface disabled:opacity-50"
                >
                  Fetch Streams
                </button>
              </>
            }
          >
            <div>
              <span className={LABEL_CLASS}>Tracked Usernames</span>
              <div className="flex flex-wrap items-center gap-1.5 mb-2">
                {draft.letterboxd.users.map((user) => (
                  <span
                    key={user}
                    className="inline-flex items-center gap-1.5 pl-3 pr-1.5 py-1 rounded-full bg-[var(--color-surface-elevated)] border border-[var(--glass-border)] text-[13px] text-[var(--color-ink)]"
                  >
                    {user}
                    <button
                      type="button"
                      onClick={() => handleRemoveUser(user)}
                      aria-label={`Remove ${user}`}
                      className="interactive-press w-5 h-5 rounded-full flex items-center justify-center text-[var(--color-ink-secondary)] hover-surface hover-text"
                    >
                      <X className="w-3.5 h-3.5" />
                    </button>
                  </span>
                ))}
              </div>
              <div className="flex items-center gap-2">
                <input
                  type="text"
                  value={newUserInput}
                  onChange={(e) => setNewUserInput(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") {
                      e.preventDefault();
                      handleAddUser();
                    }
                  }}
                  placeholder="Add Letterboxd username…"
                  aria-label="Add Letterboxd username"
                  className={INPUT_CLASS}
                />
                <button
                  type="button"
                  onClick={handleAddUser}
                  aria-label="Add username"
                  className="interactive-press shrink-0 h-10 px-3.5 rounded-xl bg-white/[0.06] border border-[var(--glass-border)] text-[13px] font-medium inline-flex items-center gap-1 text-[var(--color-ink)] hover-surface"
                >
                  <Plus className="w-4 h-4" />
                  Add
                </button>
              </div>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div>
                <label htmlFor="lb-interval" className={LABEL_CLASS}>
                  Sync Interval (minutes)
                </label>
                <input
                  id="lb-interval"
                  type="number"
                  min={5}
                  max={1440}
                  value={draft.letterboxd.sync_interval_minutes}
                  onChange={(e) =>
                    setDraft({
                      ...draft,
                      letterboxd: {
                        ...draft.letterboxd,
                        sync_interval_minutes: Math.max(
                          5,
                          Number(e.target.value) || 60,
                        ),
                      },
                    })
                  }
                  className={INPUT_CLASS}
                />
              </div>

              <div>
                <label htmlFor="lb-region" className={LABEL_CLASS}>
                  Streaming Region
                </label>
                <select
                  id="lb-region"
                  value={draft.letterboxd.provider_region}
                  onChange={(e) =>
                    setDraft({
                      ...draft,
                      letterboxd: {
                        ...draft.letterboxd,
                        provider_region: e.target.value,
                      },
                    })
                  }
                  className={INPUT_CLASS}
                >
                  {["US", "GB", "CA", "AU", "DE", "FR", "NL"].map((reg) => (
                    <option key={reg} value={reg} className="bg-[#0B0B0D]">
                      {reg}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            <ToggleRow
              label="Two-way watchlist cleanup"
              description="Remove unwatched .strm proxies when removed from every followed list (keeps downloaded videos)."
              checked={draft.letterboxd.two_way_cleanup}
              onChange={(next) =>
                setDraft({
                  ...draft,
                  letterboxd: { ...draft.letterboxd, two_way_cleanup: next },
                })
              }
            />

            <ToggleRow
              label="Digital release gate"
              description="Skip movies still unreleased on digital/home platforms."
              checked={draft.letterboxd.digital_release_gate}
              onChange={(next) =>
                setDraft({
                  ...draft,
                  letterboxd: {
                    ...draft.letterboxd,
                    digital_release_gate: next,
                  },
                })
              }
            />
          </SettingsCard>

          {/* Stream Quality & Scorer */}
          <SettingsCard
            title="Stream Quality & Scorer"
            description="Balanced 4K HDR/DV scoring limits and cache preference."
            footer={
              <button
                type="button"
                disabled={saveMutation.isPending}
                onClick={() =>
                  saveMutation.mutate({
                    section: "scorer",
                    updates: draft.scorer,
                  })
                }
                className="interactive-press min-h-[38px] px-4 py-1.5 rounded-xl bg-[var(--color-accent)] text-[13px] font-semibold text-[#0b0b0d] disabled:opacity-50"
              >
                Save
              </button>
            }
          >
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div>
                <label htmlFor="scorer-profile" className={LABEL_CLASS}>
                  Scoring Profile
                </label>
                <select
                  id="scorer-profile"
                  value={draft.scorer.profile}
                  onChange={(e) =>
                    setDraft({
                      ...draft,
                      scorer: { ...draft.scorer, profile: e.target.value },
                    })
                  }
                  className={INPUT_CLASS}
                >
                  <option value="balanced_4k_hdr" className="bg-[#0B0B0D]">
                    Balanced 4K HDR / DV
                  </option>
                  <option value="max_quality" className="bg-[#0B0B0D]">
                    Max Quality (Remux Priority)
                  </option>
                  <option value="compact_1080p" className="bg-[#0B0B0D]">
                    Compact 1080p
                  </option>
                </select>
              </div>

              <div>
                <label htmlFor="scorer-gb-hr" className={LABEL_CLASS}>
                  Max GB per Hour
                </label>
                <input
                  id="scorer-gb-hr"
                  type="number"
                  min={2}
                  max={100}
                  step={1}
                  value={draft.scorer.max_gb_per_hour}
                  onChange={(e) =>
                    setDraft({
                      ...draft,
                      scorer: {
                        ...draft.scorer,
                        max_gb_per_hour: Math.max(
                          1,
                          Number(e.target.value) || 25,
                        ),
                      },
                    })
                  }
                  className={INPUT_CLASS}
                />
              </div>
            </div>

            <ToggleRow
              label="Require cached streams"
              description="Filter automatic picks to instant-cached TorBox releases."
              checked={draft.scorer.only_cached}
              onChange={(next) =>
                setDraft({
                  ...draft,
                  scorer: { ...draft.scorer, only_cached: next },
                })
              }
            />

            <ToggleRow
              label="Prefer original language"
              description="Reject non-original dubbed releases when matching foreign cinema."
              checked={draft.scorer.prefer_original_language}
              onChange={(next) =>
                setDraft({
                  ...draft,
                  scorer: { ...draft.scorer, prefer_original_language: next },
                })
              }
            />
          </SettingsCard>

          {/* Fast-Play Cache */}
          <SettingsCard
            title="Fast-Play Head & Tail Cache"
            description="Content-addressed buffers on external storage with automatic LRU eviction."
            footer={
              <button
                type="button"
                disabled={saveMutation.isPending}
                onClick={() =>
                  saveMutation.mutate({
                    section: "fastplay",
                    updates: draft.fastplay,
                  })
                }
                className="interactive-press min-h-[38px] px-4 py-1.5 rounded-xl bg-[var(--color-accent)] text-[13px] font-semibold text-[#0b0b0d] disabled:opacity-50"
              >
                Save
              </button>
            }
          >
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
              <div>
                <label htmlFor="fp-head-sec" className={LABEL_CLASS}>
                  Head (sec)
                </label>
                <input
                  id="fp-head-sec"
                  type="number"
                  min={10}
                  max={120}
                  value={draft.fastplay.head_seconds}
                  onChange={(e) =>
                    setDraft({
                      ...draft,
                      fastplay: {
                        ...draft.fastplay,
                        head_seconds: Math.max(
                          5,
                          Number(e.target.value) || 30,
                        ),
                      },
                    })
                  }
                  className={INPUT_CLASS}
                />
              </div>

              <div>
                <label htmlFor="fp-min-mb" className={LABEL_CLASS}>
                  Min Head (MB)
                </label>
                <input
                  id="fp-min-mb"
                  type="number"
                  min={10}
                  max={250}
                  value={draft.fastplay.min_head_mb}
                  onChange={(e) =>
                    setDraft({
                      ...draft,
                      fastplay: {
                        ...draft.fastplay,
                        min_head_mb: Math.max(5, Number(e.target.value) || 50),
                      },
                    })
                  }
                  className={INPUT_CLASS}
                />
              </div>

              <div>
                <label htmlFor="fp-max-mb" className={LABEL_CLASS}>
                  Max Head (MB)
                </label>
                <input
                  id="fp-max-mb"
                  type="number"
                  min={50}
                  max={1024}
                  value={draft.fastplay.max_head_mb}
                  onChange={(e) =>
                    setDraft({
                      ...draft,
                      fastplay: {
                        ...draft.fastplay,
                        max_head_mb: Math.max(
                          25,
                          Number(e.target.value) || 250,
                        ),
                      },
                    })
                  }
                  className={INPUT_CLASS}
                />
              </div>

              <div>
                <label htmlFor="fp-quota-gb" className={LABEL_CLASS}>
                  LRU Quota (GB)
                </label>
                <input
                  id="fp-quota-gb"
                  type="number"
                  min={5}
                  max={2000}
                  value={draft.fastplay.lru_quota_gb}
                  onChange={(e) =>
                    setDraft({
                      ...draft,
                      fastplay: {
                        ...draft.fastplay,
                        lru_quota_gb: Math.max(
                          5,
                          Number(e.target.value) || 80,
                        ),
                      },
                    })
                  }
                  className={INPUT_CLASS}
                />
              </div>
            </div>

            <ToggleRow
              label="Background auto-cache prefetcher"
              description="Pre-warm head and tail ranges for newly synced .strm streams."
              checked={draft.fastplay.auto_cache_enabled}
              onChange={(next) =>
                setDraft({
                  ...draft,
                  fastplay: { ...draft.fastplay, auto_cache_enabled: next },
                })
              }
            />
          </SettingsCard>

          {/* Automation & Janitor */}
          <SettingsCard
            title="Automation & Janitor"
            description="Playback-triggered local caching, airing queue delays, and SQLite-tracked cleanup."
            footer={
              <>
                <button
                  type="button"
                  disabled={saveMutation.isPending}
                  onClick={() => {
                    saveMutation.mutate({
                      section: "automation",
                      updates: draft.automation,
                    });
                    saveMutation.mutate({
                      section: "janitor",
                      updates: draft.janitor,
                    });
                  }}
                  className="interactive-press min-h-[38px] px-4 py-1.5 rounded-xl bg-[var(--color-accent)] text-[13px] font-semibold text-[#0b0b0d] disabled:opacity-50"
                >
                  Save Rules
                </button>
                <button
                  type="button"
                  disabled={triggerMutation.isPending}
                  onClick={() => triggerMutation.mutate("airing")}
                  className="interactive-press min-h-[38px] px-3.5 py-1.5 rounded-xl bg-white/[0.06] border border-[var(--glass-border)] text-[13px] font-medium text-[var(--color-ink)] hover-surface disabled:opacity-50"
                >
                  Check Airing
                </button>
                <button
                  type="button"
                  disabled={triggerMutation.isPending}
                  onClick={() => triggerMutation.mutate("janitor")}
                  className="interactive-press min-h-[38px] px-3.5 py-1.5 rounded-xl bg-white/[0.06] border border-[var(--glass-border)] text-[13px] font-medium text-[var(--color-ink)] hover-surface disabled:opacity-50"
                >
                  Run Janitor Now
                </button>
              </>
            }
          >
            <ToggleRow
              label="Enable playback automation"
              checked={draft.automation.enabled}
              onChange={(next) =>
                setDraft({
                  ...draft,
                  automation: { ...draft.automation, enabled: next },
                })
              }
            />
            <ToggleRow
              label="Auto-download currently playing movie or episode"
              checked={draft.automation.download_current_episode}
              onChange={(next) =>
                setDraft({
                  ...draft,
                  automation: {
                    ...draft.automation,
                    download_current_episode: next,
                  },
                })
              }
            />
            <ToggleRow
              label="Prefetch next TV episode during playback"
              checked={draft.automation.download_next_episode}
              onChange={(next) =>
                setDraft({
                  ...draft,
                  automation: {
                    ...draft.automation,
                    download_next_episode: next,
                  },
                })
              }
            />

            <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 pt-1">
              <div>
                <label htmlFor="auto-air-delay" className={LABEL_CLASS}>
                  Airing Delay (hours)
                </label>
                <input
                  id="auto-air-delay"
                  type="number"
                  min={0}
                  max={72}
                  value={draft.automation.airing_delay_hours}
                  onChange={(e) =>
                    setDraft({
                      ...draft,
                      automation: {
                        ...draft.automation,
                        airing_delay_hours: Math.max(
                          0,
                          Number(e.target.value) || 0,
                        ),
                      },
                    })
                  }
                  className={INPUT_CLASS}
                />
              </div>

              <div>
                <label htmlFor="janitor-unwatched" className={LABEL_CLASS}>
                  Unwatched Retention (days)
                </label>
                <input
                  id="janitor-unwatched"
                  type="number"
                  min={1}
                  max={365}
                  value={draft.janitor.unwatched_retention_days}
                  onChange={(e) =>
                    setDraft({
                      ...draft,
                      janitor: {
                        ...draft.janitor,
                        unwatched_retention_days: Math.max(
                          1,
                          Number(e.target.value) || 30,
                        ),
                      },
                    })
                  }
                  className={INPUT_CLASS}
                />
              </div>

              <div>
                <label htmlFor="janitor-watched" className={LABEL_CLASS}>
                  Watched Retention (days)
                </label>
                <input
                  id="janitor-watched"
                  type="number"
                  min={1}
                  max={365}
                  value={draft.janitor.completed_retention_days}
                  onChange={(e) =>
                    setDraft({
                      ...draft,
                      janitor: {
                        ...draft.janitor,
                        completed_retention_days: Math.max(
                          1,
                          Number(e.target.value) || 7,
                        ),
                      },
                    })
                  }
                  className={INPUT_CLASS}
                />
              </div>
            </div>

            <ToggleRow
              label="Enable SQLite Janitor cleanup"
              description="Removes expired local video files based on download and watch timestamps."
              checked={draft.janitor.enabled}
              onChange={(next) =>
                setDraft({
                  ...draft,
                  janitor: { ...draft.janitor, enabled: next },
                })
              }
            />
          </SettingsCard>

          {/* Jellyfin Date Sync & Keys */}
          <SettingsCard
            title="Jellyfin Sort Sync & Environment"
            description="Maintains A–Z Infuse ordering and verifies configured API keys from .env."
            footer={
              <>
                <button
                  type="button"
                  disabled={saveMutation.isPending}
                  onClick={() =>
                    saveMutation.mutate({
                      section: "datesync",
                      updates: draft.datesync,
                    })
                  }
                  className="interactive-press min-h-[38px] px-4 py-1.5 rounded-xl bg-[var(--color-accent)] text-[13px] font-semibold text-[#0b0b0d] disabled:opacity-50"
                >
                  Save
                </button>
                <button
                  type="button"
                  disabled={triggerMutation.isPending}
                  onClick={() => triggerMutation.mutate("datesync")}
                  className="interactive-press min-h-[38px] px-3.5 py-1.5 rounded-xl bg-white/[0.06] border border-[var(--glass-border)] text-[13px] font-medium text-[var(--color-ink)] hover-surface disabled:opacity-50"
                >
                  Sync Dates Now
                </button>
              </>
            }
          >
            <ToggleRow
              label="Automatic A→Z Infuse date sync"
              checked={draft.datesync.enabled}
              onChange={(next) =>
                setDraft({
                  ...draft,
                  datesync: { ...draft.datesync, enabled: next },
                })
              }
            />

            <div className="flex flex-wrap items-center gap-2 pt-1">
              <span className="inline-flex items-center gap-1.5 text-[12px] text-[var(--color-ink-secondary)] mr-1">
                <ShieldCheck className="w-4 h-4 text-[var(--color-accent)]" />
                Keys:
              </span>
              {[
                { label: "TMDB", ok: Boolean(secrets?.tmdb_configured) },
                { label: "TorBox", ok: Boolean(secrets?.torbox_configured) },
                { label: "Jellyfin", ok: Boolean(secrets?.jellyfin_configured) },
              ].map((entry) => (
                <span
                  key={entry.label}
                  className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-[12px] font-medium border ${
                    entry.ok
                      ? "bg-[var(--color-surface-elevated)] text-[var(--color-ink)] border-white/[0.1]"
                      : "bg-[var(--color-danger)]/12 text-[var(--color-danger)] border-[var(--color-danger)]/35"
                  }`}
                >
                  <CheckCircle2
                    className={`w-3 h-3 ${
                      entry.ok ? "text-[var(--color-accent)]" : ""
                    }`}
                  />
                  {entry.label} {entry.ok ? "Configured" : "Missing"}
                </span>
              ))}
            </div>
          </SettingsCard>

          {/* Live System Logs */}
          <SettingsCard
            title="Live System Logs"
            description="Rotating structured logs across Core, Fast-Play, Letterboxd, Fetcher, Automation, and Date Sync."
          >
            <div className="flex flex-wrap items-center justify-between gap-2.5">
              <div
                role="group"
                aria-label="Filter logs by subsystem"
                className="flex flex-wrap items-center gap-1.5"
              >
                {SUBSYSTEMS.map((sub) => {
                  const active = logSubsystem === sub;
                  return (
                    <button
                      key={sub}
                      type="button"
                      onClick={() => setLogSubsystem(sub)}
                      aria-pressed={active}
                      className={`interactive-press px-3 py-1.5 rounded-full text-[12px] font-medium border capitalize transition-colors ${
                        active
                          ? "bg-[var(--color-accent)] border-[var(--color-accent)] text-[#0b0b0d] font-semibold"
                          : "bg-[var(--color-surface-elevated)] border-[var(--glass-border)] text-[var(--color-ink-secondary)] hover-surface hover-text"
                      }`}
                    >
                      {sub}
                    </button>
                  );
                })}
              </div>

              <div className="flex items-center gap-2">
                <select
                  aria-label="Filter logs by level"
                  value={logLevel}
                  onChange={(e) => setLogLevel(e.target.value)}
                  className="h-9 px-2.5 rounded-xl bg-[var(--color-surface-elevated)] border border-[var(--glass-border)] text-[16px] sm:text-[13px] text-[var(--color-ink)] focus:border-[var(--color-accent)] focus:outline-none"
                >
                  {LOG_LEVELS.map((lvl) => (
                    <option key={lvl} value={lvl} className="bg-[#0B0B0D]">
                      {lvl}
                    </option>
                  ))}
                </select>

                <button
                  type="button"
                  onClick={() => void logsQuery.refetch()}
                  aria-label="Refresh logs"
                  className="interactive-press w-9 h-9 rounded-xl bg-[var(--color-surface-elevated)] border border-[var(--glass-border)] flex items-center justify-center text-[var(--color-ink-secondary)] hover-surface hover-text"
                >
                  <RefreshCw
                    className={`w-4 h-4 ${logsQuery.isFetching ? "animate-spin" : ""}`}
                  />
                </button>
              </div>
            </div>

            <div className="rounded-xl bg-[#000000] border border-white/[0.07] p-3 max-h-80 overflow-y-auto overscroll-contain font-mono text-[12px] leading-relaxed">
              {logsQuery.isLoading ? (
                <div className="flex items-center gap-2 text-[var(--color-ink-tertiary)] py-4 justify-center">
                  <Terminal className="w-4 h-4" />
                  Loading logs…
                </div>
              ) : logEntries.length === 0 ? (
                <div className="text-[var(--color-ink-tertiary)] py-4 text-center">
                  No log entries matching this filter.
                </div>
              ) : (
                <div className="flex flex-col gap-1.5">
                  {logEntries.map((entry, idx) => (
                    <div
                      key={`${entry.timestamp}-${idx}`}
                      className="flex items-start gap-2 min-w-0 border-b border-white/[0.04] pb-1 last:border-b-0 last:pb-0"
                    >
                      <span className="shrink-0 text-[var(--color-ink-tertiary)] tabular-nums">
                        {entry.iso_time.slice(11, 19)}
                      </span>
                      <span
                        className={`shrink-0 w-14 font-semibold ${levelBadgeClass(entry.level)}`}
                      >
                        {entry.level}
                      </span>
                      <span className="shrink-0 px-1.5 rounded bg-white/[0.05] text-[var(--color-ink-secondary)]">
                        {entry.subsystem}
                      </span>
                      <span className="min-w-0 flex-1 text-[var(--color-ink)] break-words">
                        {entry.message}
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </SettingsCard>
        </>
      )}
    </div>
  );
}
