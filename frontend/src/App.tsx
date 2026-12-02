import { useCallback, useEffect, useState } from "react";
import { QueryClientProvider, useQuery } from "@tanstack/react-query";
import { AnimatePresence, MotionConfig } from "motion/react";
import { api } from "./lib/api";
import { queryClient } from "./lib/queryClient";
import type { MediaSummary, MediaType, TabId } from "./lib/types";
import { Navigation } from "./components/Navigation";
import { ToastProvider } from "./components/Toast";
import { MediaDetailSheet } from "./components/MediaDetailSheet";
import { LibraryView } from "./views/LibraryView";
import { ActivityView } from "./views/ActivityView";
import { SettingsView } from "./views/SettingsView";

function parseInitialTab(): TabId {
  const path = window.location.pathname.toLowerCase();
  if (path.startsWith("/activity")) return "activity";
  if (path.startsWith("/settings")) return "settings";
  return "library";
}

function parseInitialMediaRef(): {
  mediaType: MediaType;
  tmdbId: number;
} | null {
  const raw = new URLSearchParams(window.location.search).get("media");
  if (!raw) return null;
  const [mtype, idStr] = raw.split(":");
  const tmdbId = Number(idStr);
  if ((mtype === "movie" || mtype === "tv") && Number.isInteger(tmdbId) && tmdbId > 0) {
    return { mediaType: mtype, tmdbId };
  }
  return null;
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

  // Support deep link ?media=movie:27205 on initial page load
  useEffect(() => {
    const initialRef = parseInitialMediaRef();
    if (!initialRef) return;
    let active = true;
    void api
      .getMediaDetails(initialRef.mediaType, initialRef.tmdbId)
      .then((details) => {
        if (!active) return;
        setSelectedMedia({
          ...details,
          has_local_video: details.units.some((u) => u.has_local_video),
          has_fast_cache: details.units.some((u) => u.has_fast_cache),
          has_strm: details.units.some((u) => u.has_strm),
          storage_state:
            details.units[0]?.storage_state ?? "none",
        });
      })
      .catch(() => {
        // ignore invalid deep-link id
      });
    return () => {
      active = false;
    };
  }, []);

  const syncMediaQueryParam = useCallback((item: MediaSummary | null) => {
    const url = new URL(window.location.href);
    if (item) {
      url.searchParams.set("media", `${item.media_type}:${item.tmdb_id}`);
    } else {
      url.searchParams.delete("media");
    }
    window.history.replaceState(
      window.history.state,
      "",
      `${url.pathname}${url.search}`,
    );
  }, []);

  const handleSelectMedia = useCallback(
    (item: MediaSummary) => {
      setSelectedMedia(item);
      syncMediaQueryParam(item);
    },
    [syncMediaQueryParam],
  );

  const handleCloseMedia = useCallback(() => {
    setSelectedMedia(null);
    syncMediaQueryParam(null);
  }, [syncMediaQueryParam]);

  const handleSelectTab = (tab: TabId) => {
    setActiveTab(tab);
    const nextPath = tab === "library" ? "/" : `/${tab}`;
    const url = new URL(window.location.href);
    if (url.pathname !== nextPath) {
      window.history.pushState({ tab }, "", `${nextPath}${url.search}`);
    }
  };

  useEffect(() => {
    const onPopState = () => {
      setActiveTab(parseInitialTab());
    };
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, []);

  return (
    <div className="min-h-[100dvh] w-full min-w-0 flex flex-col bg-[var(--color-canvas)] text-[var(--color-ink)] overflow-x-clip">
      <Navigation
        activeTab={activeTab}
        onSelectTab={handleSelectTab}
        activeCount={activeCount}
      />

      <main className="flex-1 min-w-0 w-full md:pt-16">
        {activeTab === "library" && (
          <LibraryView onSelectMedia={handleSelectMedia} />
        )}
        {activeTab === "activity" && <ActivityView />}
        {activeTab === "settings" && <SettingsView />}
      </main>

      <AnimatePresence>
        {selectedMedia && (
          <MediaDetailSheet
            key={`${selectedMedia.media_type}:${selectedMedia.tmdb_id}`}
            media={selectedMedia}
            onClose={handleCloseMedia}
          />
        )}
      </AnimatePresence>
    </div>
  );
}

export function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <MotionConfig reducedMotion="user">
        <ToastProvider>
          <WatchShell />
        </ToastProvider>
      </MotionConfig>
    </QueryClientProvider>
  );
}

export default App;
