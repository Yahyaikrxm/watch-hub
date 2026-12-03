import { Check, Film, Tv } from "lucide-react";
import type { MediaSummary } from "../lib/types";

interface MediaCardProps {
  item: MediaSummary;
  onSelect: (item: MediaSummary) => void;
}

export function MediaCard({ item, onSelect }: MediaCardProps) {
  const typeLabel = item.media_type === "tv" ? "TV series" : "Movie";
  const storageLabel = item.has_local_video ? "Downloaded" : null;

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
      className="poster-card interactive-press group text-left w-full min-w-0 flex flex-col gap-2 rounded-xl focus-visible:outline-offset-4"
    >
      <div className="poster-frame relative w-full aspect-[2/3] rounded-[10px] overflow-hidden bg-[var(--color-surface)]">
        {item.poster_path ? (
          <img
            src={`https://image.tmdb.org/t/p/w342${item.poster_path}`}
            alt=""
            loading="lazy"
            decoding="async"
            className="w-full h-full object-cover"
          />
        ) : (
          <div className="w-full h-full flex flex-col items-center justify-center gap-2 p-3 text-center text-[var(--color-ink-tertiary)] border border-[var(--card-border)] rounded-[10px]">
            {item.media_type === "tv" ? (
              <Tv className="w-6 h-6" />
            ) : (
              <Film className="w-6 h-6" />
            )}
            <span className="text-[12px] font-medium line-clamp-2 text-[var(--color-ink-secondary)]">
              {item.title}
            </span>
          </div>
        )}

        {item.has_local_video && (
          <span
            aria-hidden="true"
            className="absolute bottom-2 right-2 w-6 h-6 rounded-full bg-black/75 backdrop-blur-md flex items-center justify-center text-[var(--color-accent)] border border-white/10 pointer-events-none"
          >
            <Check className="w-3.5 h-3.5" strokeWidth={2.4} />
          </span>
        )}
      </div>

      <div className="px-0.5 min-w-0">
        <div className="text-[14px] font-medium text-[var(--color-ink)] truncate leading-snug">
          {item.title}
        </div>
        <div className="mt-0.5 flex items-center gap-1.5 text-[12px] text-[var(--color-ink-secondary)] tabular-nums truncate">
          {item.year && <span>{item.year}</span>}
          {item.year && item.media_type === "tv" && <span aria-hidden="true">·</span>}
          {item.media_type === "tv" && <span>Series</span>}
        </div>
      </div>
    </button>
  );
}
