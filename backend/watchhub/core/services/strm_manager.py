"""Clean .strm writer/hider/restorer keeping media folders free of cache clutter."""

from __future__ import annotations

import os
import re
from pathlib import Path

import httpx

from watchhub.core.services.date_sync import (
    compute_title_timestamp,
    stamp_path_deterministic,
)

_ILLEGAL_FS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_MULTI_SPACE_RE = re.compile(r"\s+")


def sanitize_fs_name(name: str) -> str:
    """Sanitize a movie/show/episode title into a safe single path component."""
    cleaned = _ILLEGAL_FS_RE.sub(" ", str(name or ""))
    cleaned = _MULTI_SPACE_RE.sub(" ", cleaned).strip(" .")
    if not cleaned or cleaned in {".", ".."}:
        return "Media"
    return cleaned


class StrmManager:
    """Manages .strm files in MOVIES_DIR and SHOWS_DIR pointing to Fast-Play."""

    def __init__(
        self,
        movies_dir: Path,
        shows_dir: Path,
        fast_play_public_host: str,
    ) -> None:
        self.movies_dir = Path(movies_dir)
        self.shows_dir = Path(shows_dir)
        self.fast_play_public_host = fast_play_public_host.strip().rstrip("/")

    def build_stream_url(self, stream_key: str) -> str:
        host = self.fast_play_public_host
        if host.startswith(("http://", "https://")):
            return f"{host}/stream/{stream_key}.mkv"
        return f"http://{host}/stream/{stream_key}.mkv"

    def _is_within_media_roots(self, path: Path) -> bool:
        try:
            resolved = path.resolve(strict=False)
            return any(
                resolved.is_relative_to(root.resolve(strict=False))
                for root in (self.movies_dir, self.shows_dir)
            )
        except OSError:
            return False

    def movie_folder(self, title: str, year: int | None) -> Path:
        safe_title = sanitize_fs_name(title)
        folder_name = f"{safe_title} ({int(year)})" if year else safe_title
        return self.movies_dir / folder_name

    def show_season_folder(self, title: str, year: int | None, season: int) -> Path:
        safe_title = sanitize_fs_name(title)
        show_folder = f"{safe_title} ({int(year)})" if year else safe_title
        return self.shows_dir / show_folder / f"Season {int(season):02d}"

    def strm_file_path(
        self,
        media_type: str,
        title: str,
        year: int | None,
        *,
        season: int = 0,
        episode: int = 0,
        source_badge: str | None = None,
    ) -> Path:
        safe_title = sanitize_fs_name(title)
        badge = f" [{sanitize_fs_name(source_badge)}]" if source_badge else ""
        if media_type == "movie":
            folder = self.movie_folder(title, year)
            base = f"{safe_title} ({int(year)})" if year else safe_title
            return folder / f"{base}{badge}.strm"
        if media_type == "tv":
            folder = self.show_season_folder(title, year, season)
            return folder / f"{safe_title} - S{int(season):02d}E{int(episode):02d}{badge}.strm"
        raise ValueError(f"Unsupported media_type: {media_type!r}")

    def video_file_path(
        self,
        media_type: str,
        title: str,
        year: int | None,
        *,
        season: int = 0,
        episode: int = 0,
        extension: str = ".mkv",
    ) -> Path:
        safe_title = sanitize_fs_name(title)
        ext = extension if extension.startswith(".") else f".{extension}"
        ext = ext.lower() if ext else ".mkv"
        if media_type == "movie":
            folder = self.movie_folder(title, year)
            base = f"{safe_title} ({int(year)})" if year else safe_title
            return folder / f"{base}{ext}"
        if media_type == "tv":
            folder = self.show_season_folder(title, year, season)
            base = f"{safe_title} ({int(year)})" if year else safe_title
            return folder / f"{base} - S{int(season):02d}E{int(episode):02d}{ext}"
        raise ValueError(f"Unsupported media_type: {media_type!r}")

    def write_strm(
        self,
        media_type: str,
        title: str,
        year: int | None,
        stream_key: str,
        *,
        season: int = 0,
        episode: int = 0,
        source_badge: str | None = None,
        previous_strm_path: Path | str | None = None,
    ) -> Path:
        """Atomically write a clean .strm file and remove stale previous path if renamed."""
        target = self.strm_file_path(
            media_type,
            title,
            year,
            season=season,
            episode=episode,
            source_badge=source_badge,
        )
        target.parent.mkdir(parents=True, exist_ok=True)

        if previous_strm_path:
            prev = Path(previous_strm_path)
            if (
                self._is_within_media_roots(prev)
                and prev.resolve(strict=False) != target.resolve(strict=False)
            ):
                prev.unlink(missing_ok=True)
                prev.with_name(f"{prev.name}.hidden").unlink(missing_ok=True)

        tmp = target.with_name(f"{target.name}.tmp")
        url_line = f"{self.build_stream_url(stream_key)}\n"
        tmp.write_text(url_line, encoding="utf-8")
        stamp_path_deterministic(
            tmp,
            title,
            media_type=media_type,
            season=season,
            episode=episode,
        )
        os.replace(tmp, target)
        base_ts = compute_title_timestamp(title)
        try:
            os.utime(target.parent, (base_ts, base_ts))
            if media_type == "tv" and target.parent.parent != self.shows_dir:
                os.utime(target.parent.parent, (base_ts, base_ts))
        except OSError:
            pass
        return target

    def hide_strm(self, strm_path: Path | str | None) -> Path | None:
        """Rename .strm -> .strm.hidden when a local downloaded video exists."""
        if not strm_path:
            return None
        path = Path(strm_path)
        if not self._is_within_media_roots(path):
            return None
        if path.name.endswith(".hidden"):
            return path if path.is_file() else None
        hidden = path.with_name(f"{path.name}.hidden")
        if path.is_file():
            os.replace(path, hidden)
            return hidden
        return hidden if hidden.is_file() else None

    def restore_strm(
        self, strm_path: Path | str | None, stream_key: str
    ) -> Path | None:
        """Restore .strm.hidden -> .strm, or recreate it with fresh Fast-Play URL."""
        if not strm_path:
            return None
        raw = Path(strm_path)
        if not self._is_within_media_roots(raw):
            return None

        if raw.name.endswith(".hidden"):
            active = raw.with_name(raw.name[: -len(".hidden")])
            hidden = raw
        else:
            active = raw
            hidden = raw.with_name(f"{raw.name}.hidden")

        active.parent.mkdir(parents=True, exist_ok=True)
        if hidden.is_file():
            os.replace(hidden, active)
        if not active.is_file():
            tmp = active.with_name(f"{active.name}.tmp")
            tmp.write_text(f"{self.build_stream_url(stream_key)}\n", encoding="utf-8")
            folder_title = (
                active.parent.parent.name
                if active.parent.name.lower().startswith("season ")
                else active.parent.name
            )
            stamp_path_deterministic(tmp, folder_title)
            os.replace(tmp, active)
        return active

    def remove_strm(self, strm_path: Path | str | None) -> None:
        """Delete .strm and .strm.hidden and prune empty folders inside media roots."""
        if not strm_path:
            return
        raw = Path(strm_path)
        if not self._is_within_media_roots(raw):
            return
        if raw.name.endswith(".hidden"):
            active = raw.with_name(raw.name[: -len(".hidden")])
            hidden = raw
        else:
            active = raw
            hidden = raw.with_name(f"{raw.name}.hidden")

        active.unlink(missing_ok=True)
        hidden.unlink(missing_ok=True)
        self._prune_empty_dirs(active.parent)

    def _prune_empty_dirs(self, start_dir: Path) -> None:
        roots = {self.movies_dir.resolve(strict=False), self.shows_dir.resolve(strict=False)}
        curr = start_dir
        while True:
            try:
                resolved = curr.resolve(strict=False)
            except OSError:
                break
            if resolved in roots or not any(resolved.is_relative_to(r) for r in roots):
                break
            try:
                curr.rmdir()
            except OSError:
                break
            curr = curr.parent


async def notify_fastplay_invalidate(
    http_client: httpx.AsyncClient,
    fast_play_internal_url: str,
    stream_key: str,
) -> bool:
    """Ask Watch Fast-Play (:8899) to immediately drop cached lookup and pre-buffer."""
    base = fast_play_internal_url.strip().rstrip("/")
    if not base or not stream_key:
        return False
    try:
        resp = await http_client.post(
            f"{base}/internal/invalidate/{stream_key}",
            timeout=3.0,
        )
        return resp.status_code == 200
    except Exception:
        return False
