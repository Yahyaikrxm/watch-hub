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
  { id: "tv", label: "Shows" },
  { id: "watchlist", label: "Watchlist" },
  { id: "downloaded", label: "Downloaded" },
];

const SORT_OPTIONS: Array<{ id: LibrarySort; label: string }> = [
  { id: "title", label: "Title A–Z" },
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

  // Instant '/' keyboard shortcut to focus search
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
      {/* Clean non-blurring obsidian header */}
      <div className="w-full pt-[max(1rem,env(safe-area-inset-top,0px))] md:pt-4 pb-4">
        <div className="max-w-7xl mx-auto px-4 sm:px-6 flex flex-col gap-3.5">
          <div className="flex flex-col sm:flex-row items-stretch sm:items-center justify-between gap-3 min-w-0">
            <div className="flex items-baseline justify-between gap-3">
              <h1 className="text-[22px] sm:text-[24px] font-semibold tracking-[-0.025em] text-[var(--color-ink)]">
                Library
              </h1>
              {!isInitialLoading && !isError && (
                <span className="sm:hidden text-[12px] text-[var(--color-ink-tertiary)] tabular-nums">
                  {displayedItems.length}{" "}
                  {displayedItems.length === 1 ? "title" : "titles"}
                  {isTmdbSearch ? " · TMDB" : ""}
                </span>
              )}
            </div>

            <div className="flex items-center gap-2 flex-1 sm:max-w-md min-w-0">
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
                  className="w-full h-10 pl-10 pr-9 rounded-full bg-[var(--color-surface-elevated)] border border-[var(--glass-border)] text-[16px] sm:text-[14px] text-[var(--color-ink)] placeholder:text-[var(--color-ink-tertiary)] focus:border-[var(--color-accent)] focus:outline-none transition-colors"
                />
                {queryText ? (
                  <button
                    type="button"
                    onClick={() => {
                      setQueryText("");
                      searchInputRef.current?.focus();
                    }}
                    aria-label="Clear search"
                    className="interactive-press absolute right-2 top-1/2 -translate-y-1/2 w-7 h-7 rounded-full flex items-center justify-center text-[var(--color-ink-secondary)] hover-surface"
                  >
                    <X className="w-4 h-4" />
                  </button>
                ) : (
                  <kbd
                    aria-hidden="true"
                    className="hidden sm:inline-flex items-center justify-center px-1.5 h-5 rounded border border-white/10 bg-white/[0.03] text-[11px] font-medium text-[var(--color-ink-tertiary)] absolute right-3.5 top-1/2 -translate-y-1/2 pointer-events-none"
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
                    className="h-10 pl-8 pr-6 rounded-full bg-[var(--color-surface-elevated)] border border-[var(--glass-border)] text-[16px] sm:text-[13px] text-[var(--color-ink)] focus:border-[var(--color-accent)] focus:outline-none appearance-none cursor-pointer"
                  >
                    {SORT_OPTIONS.map((opt) => (
                      <option
                        key={opt.id}
                        value={opt.id}
                        className="bg-[#0B0B0D] text-[#F5F5F7]"
                      >
                        {opt.label}
                      </option>
                    ))}
                  </select>
                </div>
              )}
            </div>
          </div>

          {/* Quiet Typographic Scope Strip */}
          <div className="flex items-center justify-between gap-4 border-b border-white/[0.07]">
            <div
              role="group"
              aria-label="Filter library"
              className="min-w-0 flex items-center gap-5 sm:gap-6 overflow-x-auto no-scrollbar"
            >
              {FILTER_OPTIONS.map((opt) => {
                const active = filter === opt.id;
                return (
                  <button
                    key={opt.id}
                    type="button"
                    onClick={() => setFilter(opt.id)}
                    aria-pressed={active}
                    className={`relative interactive-press shrink-0 pb-2.5 text-[14px] font-medium transition-colors ${
                      active
                        ? "text-[var(--color-ink)]"
                        : "text-[var(--color-ink-secondary)] hover-text"
                    }`}
                  >
                    {opt.label}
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

            {!isInitialLoading && !isError && (
              <span className="hidden sm:inline shrink-0 pb-2.5 text-[12px] text-[var(--color-ink-tertiary)] tabular-nums">
                {displayedItems.length}{" "}
                {displayedItems.length === 1 ? "title" : "titles"}
                {isTmdbSearch ? " · TMDB" : ""}
              </span>
            )}
          </div>
        </div>
      </div>

      {/* Main Poster Grid */}
      <div className="max-w-7xl w-full mx-auto px-4 sm:px-6 pt-2 pb-28 md:pb-14 min-w-0">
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
              className="interactive-press mt-4 px-5 py-2 rounded-full bg-[var(--color-accent)] text-[14px] font-semibold text-[#0b0b0d]"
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
                ? "Try a different title or clear the active filter."
                : hasActiveFilter
                  ? "Adjust your filter or search query to view your library."
                  : "Search TMDB above or configure Letterboxd sync in Settings."
            }
            onResetFilters={hasActiveFilter ? handleReset : undefined}
          />
        )}
      </div>
    </div>
  );
}
