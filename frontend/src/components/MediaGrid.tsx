import { Film, RotateCcw } from "lucide-react";
import type { MediaSummary } from "../lib/types";
import { MediaCard } from "./MediaCard";

interface MediaGridProps {
  items: MediaSummary[];
  isLoading: boolean;
  emptyTitle: string;
  emptyDescription: string;
  onSelect: (item: MediaSummary) => void;
  onResetFilters?: () => void;
}

export function MediaGrid({
  items,
  isLoading,
  emptyTitle,
  emptyDescription,
  onSelect,
  onResetFilters,
}: MediaGridProps) {
  if (isLoading) {
    return (
      <div
        aria-busy="true"
        aria-label="Loading media"
        className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 xl:grid-cols-6 gap-3.5 sm:gap-4"
      >
        {Array.from({ length: 12 }).map((_, idx) => (
          <div key={idx} className="flex flex-col gap-2">
            <div className="w-full aspect-[2/3] rounded-[14px] skeleton-shimmer border border-[var(--card-border)]" />
            <div className="h-3.5 w-4/5 rounded-md skeleton-shimmer" />
            <div className="h-3 w-1/2 rounded-md skeleton-shimmer" />
          </div>
        ))}
      </div>
    );
  }

  if (items.length === 0) {
    return (
      <div className="py-16 px-4 text-center max-w-md mx-auto">
        <div className="w-12 h-12 rounded-2xl bg-[var(--color-surface)] border border-[var(--card-border)] flex items-center justify-center mx-auto mb-4 text-[var(--color-ink-secondary)]">
          <Film className="w-5 h-5" />
        </div>
        <h2 className="text-[17px] font-semibold tracking-[-0.015em] text-[var(--color-ink)]">
          {emptyTitle}
        </h2>
        <p className="mt-1.5 text-[14px] text-[var(--color-ink-secondary)]">
          {emptyDescription}
        </p>
        {onResetFilters && (
          <button
            type="button"
            onClick={onResetFilters}
            className="interactive-press mt-5 inline-flex items-center gap-2 px-4 py-2 rounded-full bg-white/[0.08] hover-surface border border-[var(--glass-border)] text-[14px] font-medium text-[var(--color-ink)]"
          >
            <RotateCcw className="w-4 h-4" />
            Reset filters
          </button>
        )}
      </div>
    );
  }

  return (
    <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 xl:grid-cols-6 gap-3.5 sm:gap-4">
      {items.map((item) => (
        <MediaCard
          key={`${item.media_type}:${item.tmdb_id}`}
          item={item}
          onSelect={onSelect}
        />
      ))}
    </div>
  );
}
