import { Bookmark, Film, Tv } from "lucide-react";
import type { MediaSummary } from "../lib/types";

interface MediaCardProps {
  item: MediaSummary;
  onSelect: (item: MediaSummary) => void;
}

function StorageBadge({ state }: { state: MediaSummary["storage_state"] }) {
  if (state === "downloaded") {
    return (
      <span className="px-1.5 py-0.5 rounded-md text-[10px] font-semibold tracking-[0.02em] bg-[#0B0C0E]/80 text-[var(--color-ready-dl)] border border-[var(--color-ready-dl)]/35">
        DL
      </span>
    );
  }
  if (state === "fast_cached") {
    return (
      <span className="px-1.5 py-0.5 rounded-md text-[10px] font-semibold tracking-[0.02em] bg-[#0B0C0E]/80 text-[var(--color-ready-fast)] border border-[var(--color-ready-fast)]/35">
        FAST
      </span>
    );
  }
  if (state === "strm") {
    return (
      <span className="px-1.5 py-0.5 rounded-md text-[10px] font-semibold tracking-[0.02em] bg-[#0B0C0E]/80 text-[var(--color-ink-secondary)] border border-white/15">
        STRM
      </span>
    );
  }
  return null;
}

export function MediaCard({ item, onSelect }: MediaCardProps) {
  const typeLabel = item.media_type === "tv" ? "TV series" : "Movie";
  const storageLabel =
    item.storage_state === "downloaded"
      ? "Downloaded"
      : item.storage_state === "fast_cached"
        ? "Fast-Cached"
        : item.storage_state === "strm"
          ? "Stream Proxy"
          : "Not on server";

  const fullAriaLabel = [
    item.title,
    item.year ? String(item.year) : null,
    typeLabel,
    storageLabel,
    item.in_watchlist ? "In Watchlist" : null,
  ]
    .filter(Boolean)
    .join(" — ");

  return (
    <button
      type="button"
      onClick={() => onSelect(item)}
      aria-label={fullAriaLabel}
      className="poster-card interactive-press group text-left w-full min-w-0 flex flex-col gap-2 rounded-2xl focus-visible:outline-offset-4"
    >
      <div className="poster-frame relative w-full aspect-[2/3] rounded-[14px] overflow-hidden bg-[var(--color-surface)] border border-[var(--card-border)]">
        {item.poster_path ? (
          <img
            src={`https://image.tmdb.org/t/p/w342${item.poster_path}`}
            alt=""
            loading="lazy"
            decoding="async"
            className="w-full h-full object-cover"
          />
        ) : (
          <div className="w-full h-full flex flex-col items-center justify-center gap-2 p-3 text-center text-[var(--color-ink-tertiary)]">
            {item.media_type === "tv" ? (
              <Tv className="w-7 h-7" />
            ) : (
              <Film className="w-7 h-7" />
            )}
            <span className="text-[12px] font-medium line-clamp-2 text-[var(--color-ink-secondary)]">
              {item.title}
            </span>
          </div>
        )}

        <div
          aria-hidden="true"
          className="absolute inset-x-0 top-0 p-2 flex items-start justify-between gap-1 bg-gradient-to-b from-black/55 via-black/15 to-transparent pointer-events-none"
        >
          <div>
            <StorageBadge state={item.storage_state} />
          </div>
          {item.in_watchlist && (
            <span className="w-6 h-6 rounded-full bg-[#0B0C0E]/75 border border-white/15 flex items-center justify-center">
              <Bookmark className="w-3 h-3 fill-[var(--color-accent)] text-[var(--color-accent)]" />
            </span>
          )}
        </div>
      </div>

      <div className="px-0.5 min-w-0">
        <div className="text-[14px] font-medium text-[var(--color-ink)] truncate leading-snug">
          {item.title}
        </div>
        <div className="mt-0.5 flex items-center gap-1.5 text-[12px] text-[var(--color-ink-secondary)] tabular-nums truncate">
          {item.year && <span>{item.year}</span>}
          {item.year && <span aria-hidden="true">·</span>}
          <span>{item.media_type === "tv" ? "TV" : "Movie"}</span>
          {item.active_resolution && (
            <>
              <span aria-hidden="true">·</span>
              <span className="text-[var(--color-ink-tertiary)]">
                {item.active_resolution === "2160p"
                  ? "4K"
                  : item.active_resolution}
              </span>
            </>
          )}
        </div>
      </div>
    </button>
  );
}
