"""Unit tests verifying dry-run, execute, and idempotency of scripts/migrate_legacy.py."""

from __future__ import annotations

import importlib.util
import json
import stat
import sys
from pathlib import Path

from watchhub.db.database import Database

_MIGRATE_PATH = Path(__file__).resolve().parents[2] / "scripts" / "migrate_legacy.py"
_SPEC = importlib.util.spec_from_file_location("migrate_legacy", _MIGRATE_PATH)
assert _SPEC is not None and _SPEC.loader is not None
_MIGRATE_MOD = importlib.util.module_from_spec(_SPEC)
sys.modules["migrate_legacy"] = _MIGRATE_MOD
_SPEC.loader.exec_module(_MIGRATE_MOD)
run_migration = _MIGRATE_MOD.run_migration


def _seed_legacy_tree(root: Path) -> dict[str, Path]:
    legacy_root = root / "legacy_home"
    docs = legacy_root / "Documents"
    tf_data = legacy_root / "torrent-fetcher" / "data"
    lb_data = legacy_root / "letterboxd-sync" / "data"
    wd_data = legacy_root / "web-dashboard" / "backend" / "data"
    wd_root = legacy_root / "web-dashboard"
    fp_root = legacy_root / "fast-play"
    for d in (docs, tf_data, lb_data, wd_data, wd_root, fp_root):
        d.mkdir(parents=True, exist_ok=True)

    (docs / "watchlist.json").write_text(
        json.dumps(
            {
                "movies": [
                    {
                        "title": "Sorcerer",
                        "year": "1977",
                        "imdb_id": "tt0076740",
                        "tmdb_id": 38985,
                        "source": "letterboxd_sync",
                    }
                ],
                "shows": [
                    {
                        "title": "Dead-End Job",
                        "year": "2026",
                        "imdb_id": "tt9999001",
                        "tmdb_id": 555001,
                        "source": "letterboxd_sync",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    (docs / "excluded_media.json").write_text(
        json.dumps({"titles": ["The Martian"], "imdb_ids": ["tt3793630"], "tmdb_ids": [64448]}),
        encoding="utf-8",
    )

    h_sorc = "fd4779c5fca4ade61339c0679fa04c4c54954841"
    h_ep = "a077a5290ff2a013a62d8263b41ce7a16e3640cd"
    (tf_data / "synced_history.json").write_text(
        json.dumps(
            {
                "synced_items": {
                    "movie_tt0076740": {
                        "title": "Sorcerer",
                        "year": "1977",
                        "imdb_id": "tt0076740",
                        "hash": h_sorc,
                        "name": "Sorcerer.1977.2160p.UHD.BluRay.DV.HDR",
                        "size_gb": 26.7,
                        "source_badge": "BluRay",
                        "manual_override": True,
                        "direct_url": "https://torbox:SECRET_PASS@webdav.torbox.app/Sorcerer.mkv",
                    },
                    "show_tt9999001": {
                        "title": "Dead-End Job",
                        "year": "2026",
                        "imdb_id": "tt9999001",
                        "episodes": {
                            "s1e1": {
                                "hash": h_ep,
                                "name": "Dead.End.Job.S01E01.1080p.WEB-DL",
                                "size_gb": 1.4,
                                "source_badge": "WEB-DL",
                                "manual_override": True,
                            }
                        },
                    },
                }
            }
        ),
        encoding="utf-8",
    )
    (tf_data / "config.json").write_text(
        json.dumps({"torbox_api_key": "tb_secret_123", "max_gb_per_hour": 22}),
        encoding="utf-8",
    )
    (lb_data / "config.json").write_text(
        json.dumps({"letterboxd_users": ["xeldevv", "alinaygo"], "tmdb_api_key": "tmdb_secret_456"}),
        encoding="utf-8",
    )
    (wd_root / "docker-compose.yml").write_text(
        "services:\n  web:\n    environment:\n      - JELLYFIN_API_KEY=jf_secret_789\n",
        encoding="utf-8",
    )
    (wd_data / "automation_config.json").write_text(
        json.dumps({"auto_downloader": {"enabled": True}, "janitor": {"unwatched_retention_days": 30}}),
        encoding="utf-8",
    )
    (fp_root / "config.json").write_text(
        json.dumps({"cache": {"default_cache_seconds": 30}, "auto_cache": {"enabled": True}}),
        encoding="utf-8",
    )

    movies_dir = root / "movies"
    shows_dir = root / "shows"
    sorc_dir = movies_dir / "Sorcerer (1977)"
    sorc_dir.mkdir(parents=True)
    (sorc_dir / "Sorcerer (1977) [BluRay].strm").write_text(
        "http://192.168.2.134:8899/stream/sorcerer_1977.mkv\n", encoding="utf-8"
    )
    (sorc_dir / "sorcerer_1977.cache").write_bytes(b"HEADBYTES" * 100)
    (sorc_dir / "sorcerer_1977.tail.cache").write_bytes(b"TAILBYTES" * 20)
    (sorc_dir / "sorcerer_1977.meta.json").write_text(
        json.dumps(
            {
                "total_size": 28684252228,
                "remote_url": "https://torbox:SECRET_PASS@webdav.torbox.app/Sorcerer.mkv",
            }
        ),
        encoding="utf-8",
    )
    (sorc_dir / ".fast_cache_stash.json").write_text("{}", encoding="utf-8")

    # Local downloaded movie (>30MB sparse file)
    dl_dir = movies_dir / "Inception (2010)"
    dl_dir.mkdir(parents=True)
    vid = dl_dir / "Inception (2010).mkv"
    with vid.open("wb") as f:
        f.truncate(35 * 1024 * 1024)

    # Duplicate TV show dirs (Dead-End Job + Dead-End Job (2026))
    dup_old = shows_dir / "Dead-End Job" / "Season 01"
    dup_new = shows_dir / "Dead-End Job (2026)" / "Season 01"
    dup_old.mkdir(parents=True)
    dup_new.mkdir(parents=True)
    (dup_old / "Dead-End Job - S01E01 [WEB-DL].strm.hidden").write_text(
        "http://192.168.2.134:8899/stream/old.mkv", encoding="utf-8"
    )
    (dup_new / "Dead-End Job - S01E02 [WEB-DL].strm").write_text(
        "http://192.168.2.134:8899/stream/old2.mkv", encoding="utf-8"
    )

    return {
        "legacy_root": legacy_root,
        "movies_dir": movies_dir,
        "shows_dir": shows_dir,
        "cache_dir": root / "watch-hub-cache",
        "data_dir": root / "watch-hub-data",
        "env_out": root / ".env",
        "h_sorc": Path(h_sorc),
    }


async def test_migration_dry_run_execute_and_idempotency(tmp_path: Path) -> None:
    paths = _seed_legacy_tree(tmp_path)

    # 1. Dry-run leaves target paths untouched
    dry = await run_migration(
        execute=False,
        enrich_tmdb=False,
        legacy_root=paths["legacy_root"],
        movies_dir=paths["movies_dir"],
        shows_dir=paths["shows_dir"],
        cache_dir=paths["cache_dir"],
        data_dir=paths["data_dir"],
        env_out=paths["env_out"],
        fast_play_host="192.168.2.30:8899",
        db_movies_prefix="/media/movies",
        db_shows_prefix="/media/shows",
    )
    assert dry.mode == "dry-run"
    assert not (paths["data_dir"] / "watchhub.db").exists()
    assert not paths["env_out"].exists()
    assert dry.manual_overrides_preserved == 2
    assert dry.local_videos_protected == 1

    # 2. Execute migration
    res = await run_migration(
        execute=True,
        enrich_tmdb=False,
        legacy_root=paths["legacy_root"],
        movies_dir=paths["movies_dir"],
        shows_dir=paths["shows_dir"],
        cache_dir=paths["cache_dir"],
        data_dir=paths["data_dir"],
        env_out=paths["env_out"],
        fast_play_host="192.168.2.30:8899",
        db_movies_prefix="/media/movies",
        db_shows_prefix="/media/shows",
    )
    assert res.env_written is True
    assert stat.S_IMODE(paths["env_out"].stat().st_mode) == 0o600
    env_text = paths["env_out"].read_text(encoding="utf-8")
    assert "TMDB_API_KEY=tmdb_secret_456" in env_text
    assert "TORBOX_API_KEY=tb_secret_123" in env_text
    assert "JELLYFIN_API_KEY=jf_secret_789" in env_text
    assert "FAST_PLAY_PUBLIC_HOST=192.168.2.30:8899" in env_text

    # Verify duplicate dir merged and scattered junk removed
    assert not (paths["shows_dir"] / "Dead-End Job").exists()
    hidden_ep = paths["shows_dir"] / "Dead-End Job (2026)" / "Season 01" / "Dead-End Job - S01E01 [WEB-DL].strm.hidden"
    assert hidden_ep.read_text(encoding="utf-8").strip() == "http://192.168.2.30:8899/stream/tv_555001_s01e01.mkv"

    sorc_strm = (paths["movies_dir"] / "Sorcerer (1977)" / "Sorcerer (1977) [BluRay].strm").read_text(encoding="utf-8").strip()
    assert sorc_strm == "http://192.168.2.30:8899/stream/movie_38985.mkv"
    assert not (paths["movies_dir"] / "Sorcerer (1977)" / "sorcerer_1977.cache").exists()
    assert not (paths["movies_dir"] / "Sorcerer (1977)" / "sorcerer_1977.meta.json").exists()
    assert not (paths["movies_dir"] / "Sorcerer (1977)" / ".fast_cache_stash.json").exists()

    # Head + tail cache moved into content-addressed hash dir
    h_sorc = str(paths["h_sorc"])
    assert (paths["cache_dir"] / h_sorc / "head.bin").read_bytes() == b"HEADBYTES" * 100
    assert (paths["cache_dir"] / h_sorc / "tail.bin").read_bytes() == b"TAILBYTES" * 20

    # Verify DB state & zero WebDAV secret leaks
    db = Database(paths["data_dir"] / "watchhub.db")
    await db.connect()
    try:
        u_sorc = await db.fetchone("SELECT * FROM media_units WHERE stream_key = 'movie_38985'")
        assert u_sorc is not None
        assert int(u_sorc["manual_override"]) == 1
        assert u_sorc["active_info_hash"] == h_sorc

        u_dl = await db.fetchone("SELECT * FROM media_units WHERE local_video_path LIKE '%Inception%'")
        assert u_dl is not None
        assert u_dl["downloaded_at"] is not None

        fp = await db.fetchone("SELECT * FROM fastplay_caches WHERE info_hash = ?", (h_sorc,))
        assert fp is not None
        assert fp["status"] == "ready"
        assert fp["remote_cdn_url"] is None

        all_rows = await db.fetchall("SELECT name FROM sqlite_master WHERE type='table'")
        assert all_rows
    finally:
        await db.close()

    db_blob = (paths["data_dir"] / "watchhub.db").read_bytes()
    assert b"SECRET_PASS" not in db_blob
    assert b"webdav.torbox.app" not in db_blob

    # 3. Re-running migration is idempotent (preserves timestamps and data)
    res2 = await run_migration(
        execute=True,
        enrich_tmdb=False,
        legacy_root=paths["legacy_root"],
        movies_dir=paths["movies_dir"],
        shows_dir=paths["shows_dir"],
        cache_dir=paths["cache_dir"],
        data_dir=paths["data_dir"],
        env_out=paths["env_out"],
        fast_play_host="192.168.2.30:8899",
        db_movies_prefix="/media/movies",
        db_shows_prefix="/media/shows",
    )
    assert res2.local_videos_protected == 0  # downloaded_at already set!
