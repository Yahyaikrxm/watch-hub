import { useEffect, useMemo, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ArrowUpDown, Search, X } from "lucide-react";
import { api } from "../lib/api";
import type { LibraryFilter, LibrarySort, MediaSummary } from "../lib/types";
import { MediaGrid } from "../components/MediaGrid";

interface LibraryViewProps {
  onSelectMedia: (item: MediaSummary) => void;
}

const FILTER_OPTIONS: Array<{ id: LibraryFilter; label: string }> = [
  { id: "all", label: "All" },
  { id: "movies", label: "Movies" },
  { id: "tv", label: "TV" },
  { id: "watchlist", label: "Watchlist" },
  { id: "downloaded", label: "Downloaded" },
  { id: "fast_cached", label: "Fast-Cached" },
];

const SORT_OPTIONS: Array<{ id: LibrarySort; label: string }> = [
  { id: "title", label: "A–Z" },
  { id: "added", label: "Recently Added" },
  { id: "year", label: "Release Year" },
  { id: "rating", label: "Rating" },
];

function applyClientFilter(
  items: MediaSummary[],
  filter: LibraryFilter,
): MediaSummary[] {
  switch (filter) {
    case "movies":
      return items.filter((item) => item.media_type === "movie");
    case "tv":
      return items.filter((item) => item.media_type === "tv");
    case "watchlist":
      return items.filter((item) => item.in_watchlist);
    case "downloaded":
      return items.filter((item) => item.has_local_video);
    case "fast_cached":
      return items.filter((item) => item.has_fast_cache);
    case "all":
    default:
      return items;
  }
}

export function LibraryView({ onSelectMedia }: LibraryViewProps) {
  const [queryText, setQueryText] = useState("");
  const [debouncedQuery, setDebouncedQuery] = useState("");
  const [filter, setFilter] = useState<LibraryFilter>("all");
  const [sort, setSort] = useState<LibrarySort>("title");
  const searchInputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setDebouncedQuery(queryText.trim());
    }, 220);
    return () => window.clearTimeout(timer);
  }, [queryText]);

  // Instant zero-animation '/' shortcut to focus search
  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "/" || event.metaKey || event.ctrlKey || event.altKey) {
        return;
      }
      const target = event.target as HTMLElement | null;
      const tag = target?.tagName?.toLowerCase();
      if (
        tag === "input" ||
        tag === "textarea" ||
        tag === "select" ||
        target?.isContentEditable
      ) {
        return;
      }
      event.preventDefault();
      searchInputRef.current?.focus();
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, []);

  const isTmdbSearch = debouncedQuery.length >= 2;

  const libraryQuery = useQuery({
    queryKey: ["library", filter, sort, debouncedQuery],
    queryFn: ({ signal }) =>
      api.getLibrary({ filter, sort, q: debouncedQuery }, signal),
    enabled: !isTmdbSearch,
  });

  const searchQuery = useQuery({
    queryKey: ["tmdb-search", debouncedQuery],
    queryFn: ({ signal }) => api.searchTmdb(debouncedQuery, 1, signal),
    enabled: isTmdbSearch,
  });

  const displayedItems = useMemo(() => {
    if (isTmdbSearch) {
      const raw = searchQuery.data?.items ?? [];
      return applyClientFilter(raw, filter);
    }
    return libraryQuery.data?.items ?? [];
  }, [isTmdbSearch, searchQuery.data, libraryQuery.data, filter]);

  const activeQuery = isTmdbSearch ? searchQuery : libraryQuery;
  const isInitialLoading = activeQuery.isLoading;
  const isError = activeQuery.isError;

  const hasActiveFilter = filter !== "all" || queryText.trim().length > 0;

  const handleReset = () => {
    setFilter("all");
    setQueryText("");
    setDebouncedQuery("");
  };

  return (
    <div className="min-w-0 flex flex-col">
      {/* Sticky Translucent Spotlight Header */}
      <div className="sticky top-0 md:top-16 z-30 glass-chrome scroll-edge-mask pt-[max(0.75rem,env(safe-area-inset-top,0px))] md:pt-4 pb-5">
        <div className="max-w-7xl mx-auto px-4 sm:px-6 flex flex-col gap-3">
          <div className="flex items-center justify-between gap-3">
            <h1 className="text-[22px] sm:text-[24px] font-semibold tracking-[-0.025em] text-[var(--color-ink)]">
              Library
            </h1>
            {!isInitialLoading && !isError && (
              <span className="text-[13px] text-[var(--color-ink-secondary)] tabular-nums">
                {displayedItems.length}{" "}
                {displayedItems.length === 1 ? "title" : "titles"}
                {isTmdbSearch ? " · TMDB" : ""}
              </span>
            )}
          </div>

          <div className="flex flex-col sm:flex-row items-stretch sm:items-center gap-2.5 min-w-0">
            <div className="relative flex-1 min-w-0">
              <Search
                aria-hidden="true"
                className="w-4 h-4 text-[var(--color-ink-tertiary)] absolute left-3.5 top-1/2 -translate-y-1/2 pointer-events-none"
              />
              <input
                ref={searchInputRef}
                type="search"
                value={queryText}
                onChange={(e) => setQueryText(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Escape") {
                    if (queryText) {
                      setQueryText("");
                    } else {
                      searchInputRef.current?.blur();
                    }
                  }
                }}
                placeholder="Search library or TMDB…"
                aria-label="Search library or TMDB"
                enterKeyHint="search"
                autoComplete="off"
                autoCorrect="off"
                spellCheck={false}
                className="w-full h-10 pl-10 pr-10 rounded-xl bg-white/[0.06] border border-[var(--glass-border)] text-[16px] text-[var(--color-ink)] placeholder:text-[var(--color-ink-tertiary)] focus:border-[var(--color-accent)] focus:outline-none transition-colors"
              />
              {queryText ? (
                <button
                  type="button"
                  onClick={() => {
                    setQueryText("");
                    searchInputRef.current?.focus();
                  }}
                  aria-label="Clear search"
                  className="interactive-press absolute right-2 top-1/2 -translate-y-1/2 w-7 h-7 rounded-lg flex items-center justify-center text-[var(--color-ink-secondary)] hover-surface"
                >
                  <X className="w-4 h-4" />
                </button>
              ) : (
                <kbd
                  aria-hidden="true"
                  className="hidden sm:inline-flex items-center justify-center px-1.5 h-5 rounded border border-white/15 bg-white/[0.04] text-[11px] font-medium text-[var(--color-ink-tertiary)] absolute right-3 top-1/2 -translate-y-1/2 pointer-events-none"
                >
                  /
                </kbd>
              )}
            </div>

            {!isTmdbSearch && (
              <div className="relative shrink-0">
                <ArrowUpDown
                  aria-hidden="true"
                  className="w-3.5 h-3.5 text-[var(--color-ink-secondary)] absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none"
                />
                <select
                  value={sort}
                  onChange={(e) => setSort(e.target.value as LibrarySort)}
                  aria-label="Sort library"
                  className="w-full sm:w-auto h-10 pl-8 pr-8 rounded-xl bg-white/[0.06] border border-[var(--glass-border)] text-[16px] sm:text-[14px] text-[var(--color-ink)] focus:border-[var(--color-accent)] focus:outline-none appearance-none cursor-pointer"
                >
                  {SORT_OPTIONS.map((opt) => (
                    <option
                      key={opt.id}
                      value={opt.id}
                      className="bg-[#14161B] text-[#F5F5F7]"
                    >
                      {opt.label}
                    </option>
                  ))}
                </select>
              </div>
            )}
          </div>

          {/* Horizontally scrollable filter pills — zero overflow on narrow viewports */}
          <div
            role="group"
            aria-label="Filter library"
            className="min-w-0 flex items-center gap-1.5 overflow-x-auto no-scrollbar pb-0.5"
          >
            {FILTER_OPTIONS.map((opt) => {
              const active = filter === opt.id;
              return (
                <button
                  key={opt.id}
                  type="button"
                  onClick={() => setFilter(opt.id)}
                  aria-pressed={active}
                  className={`interactive-press shrink-0 px-3.5 py-1.5 rounded-full text-[13px] font-medium border transition-colors ${
                    active
                      ? "bg-[var(--color-accent)] border-[var(--color-accent)] text-white"
                      : "bg-white/[0.05] border-[var(--glass-border)] text-[var(--color-ink-secondary)] hover-surface hover-text"
                  }`}
                >
                  {opt.label}
                </button>
              );
            })}
          </div>
        </div>
      </div>

      {/* Main Grid Area */}
      <div className="max-w-7xl w-full mx-auto px-4 sm:px-6 pt-2 pb-28 md:pb-12 min-w-0">
        {isError ? (
          <div className="py-16 text-center max-w-md mx-auto">
            <h2 className="text-[17px] font-semibold text-[var(--color-ink)]">
              Could not load media
            </h2>
            <p className="mt-1.5 text-[14px] text-[var(--color-ink-secondary)]">
              {activeQuery.error instanceof Error
                ? activeQuery.error.message
                : "Backend server did not respond."}
            </p>
            <button
              type="button"
              onClick={() => void activeQuery.refetch()}
              className="interactive-press mt-4 px-4 py-2 rounded-full bg-[var(--color-accent)] text-[14px] font-medium text-white"
            >
              Retry
            </button>
          </div>
        ) : (
          <MediaGrid
            items={displayedItems}
            isLoading={isInitialLoading}
            onSelect={onSelectMedia}
            emptyTitle={
              isTmdbSearch
                ? "No matching TMDB titles"
                : hasActiveFilter
                  ? "No titles match this filter"
                  : "Your library is empty"
            }
            emptyDescription={
              isTmdbSearch
                ? "Try a different title or clear the active storage filter."
                : hasActiveFilter
                  ? "Adjust your filter or search query to view your library."
                  : "Search TMDB above or configure Letterboxd sync in Settings to add movies and shows."
            }
            onResetFilters={hasActiveFilter ? handleReset : undefined}
          />
        )}
      </div>
    </div>
  );
}
