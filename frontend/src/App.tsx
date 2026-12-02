import { useEffect, useState } from "react";
import { QueryClientProvider, useQuery } from "@tanstack/react-query";
import { MotionConfig } from "motion/react";
import { X } from "lucide-react";
import { api } from "./lib/api";
import { queryClient } from "./lib/queryClient";
import type { MediaSummary, TabId } from "./lib/types";
import { Navigation } from "./components/Navigation";
import { LibraryView } from "./views/LibraryView";

function parseInitialTab(): TabId {
  const path = window.location.pathname.toLowerCase();
  if (path.startsWith("/activity")) return "activity";
  if (path.startsWith("/settings")) return "settings";
  return "library";
}

function WatchShell() {
  const [activeTab, setActiveTab] = useState<TabId>(parseInitialTab);
  const [selectedMedia, setSelectedMedia] = useState<MediaSummary | null>(null);

  const activityQuery = useQuery({
    queryKey: ["activity-badge"],
    queryFn: ({ signal }) => api.getActivity(signal),
    refetchInterval: (query) => {
      const data = query.state.data;
      const activeDls = (data?.downloads ?? []).filter((d) =>
        ["queued", "resolving", "downloading", "finalizing"].includes(d.status),
      );
      return activeDls.length > 0 ? 3000 : 15000;
    },
  });

  const activeDownloads = (activityQuery.data?.downloads ?? []).filter((d) =>
    ["queued", "resolving", "downloading", "finalizing"].includes(d.status),
  ).length;
  const activeStreams = activityQuery.data?.fastplay?.active_streams?.length ?? 0;
  const activeCount = activeDownloads + activeStreams;

  const handleSelectTab = (tab: TabId) => {
    setActiveTab(tab);
    const nextUrl = tab === "library" ? "/" : `/${tab}`;
    if (window.location.pathname !== nextUrl) {
      window.history.pushState({ tab }, "", nextUrl);
    }
  };

  useEffect(() => {
    const onPopState = () => {
      setActiveTab(parseInitialTab());
    };
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, []);

  useEffect(() => {
    if (!selectedMedia) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setSelectedMedia(null);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [selectedMedia]);

  return (
    <div className="min-h-[100dvh] w-full min-w-0 flex flex-col bg-[var(--color-canvas)] text-[var(--color-ink)] overflow-x-clip">
      <Navigation
        activeTab={activeTab}
        onSelectTab={handleSelectTab}
        activeCount={activeCount}
      />

      <main className="flex-1 min-w-0 w-full md:pt-16">
        {activeTab === "library" && (
          <LibraryView onSelectMedia={setSelectedMedia} />
        )}

        {activeTab === "activity" && (
          <section className="max-w-7xl mx-auto px-4 sm:px-6 pt-[max(1rem,env(safe-area-inset-top,0px))] md:pt-6 pb-28">
            <h1 className="text-[22px] sm:text-[24px] font-semibold tracking-[-0.025em]">
              Activity
            </h1>
            <p className="mt-2 text-[14px] text-[var(--color-ink-secondary)] tabular-nums">
              {activeDownloads} active downloads · {activeStreams} live Fast-Play streams
            </p>
          </section>
        )}

        {activeTab === "settings" && (
          <section className="max-w-7xl mx-auto px-4 sm:px-6 pt-[max(1rem,env(safe-area-inset-top,0px))] md:pt-6 pb-28">
            <h1 className="text-[22px] sm:text-[24px] font-semibold tracking-[-0.025em]">
              Settings
            </h1>
            <p className="mt-2 text-[14px] text-[var(--color-ink-secondary)]">
              Letterboxd sync, stream quality rules, Fast-Play quota, automation, and logs.
            </p>
          </section>
        )}
      </main>

      {selectedMedia && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label={selectedMedia.title}
          className="fixed inset-0 z-50 flex items-end md:items-center justify-center bg-[var(--scrim-bg)] backdrop-blur-sm p-0 md:p-6"
          onClick={() => setSelectedMedia(null)}
        >
          <div
            onClick={(e) => e.stopPropagation()}
            className="w-full md:max-w-xl rounded-t-3xl md:rounded-2xl bg-[var(--color-surface)] border border-[var(--glass-border)] p-5 pb-[max(1.25rem,env(safe-area-inset-bottom,0px))]"
          >
            <div className="flex items-start justify-between gap-3">
              <div className="min-w-0">
                <h2 className="text-[19px] font-semibold tracking-[-0.02em] truncate">
                  {selectedMedia.title}
                </h2>
                <p className="mt-0.5 text-[13px] text-[var(--color-ink-secondary)] tabular-nums">
                  {selectedMedia.year ?? "Unknown year"} ·{" "}
                  {selectedMedia.media_type === "tv" ? "TV Series" : "Movie"}
                </p>
              </div>
              <button
                type="button"
                onClick={() => setSelectedMedia(null)}
                aria-label="Close detail dialog"
                className="interactive-press w-9 h-9 rounded-full bg-white/[0.08] border border-[var(--glass-border)] flex items-center justify-center text-[var(--color-ink)]"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

export function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <MotionConfig reducedMotion="user">
        <WatchShell />
      </MotionConfig>
    </QueryClientProvider>
  );
}

export default App;
