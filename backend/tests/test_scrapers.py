"""Tests for release parser, relevance verification, and parallel StreamScraper."""

from __future__ import annotations

import httpx

from watchhub.core.services.scrapers import (
    StreamScraper,
    is_relevant_release,
    parse_release,
)

HASH_1 = "1" * 40
HASH_2 = "2" * 40
HASH_3 = "3" * 40


def test_parse_release_resolution_audio_and_cam_ts_safety() -> None:
    # 1080p.4K.Remaster MUST classify as 1080p, never 2160p/4K
    p1 = parse_release(
        "The.Godfather.1972.1080p.4K.Remaster.BluRay.DTS-HD.MA.5.1.x264.mkv"
    )
    assert p1.resolution == "1080p"
    assert p1.source_badge == "BluRay"
    assert p1.audio == "DTS-HD MA"
    assert p1.codec == "AVC"
    assert p1.is_cam_or_ts is False

    # TrueHD / DTS-HD / 10bits / Saints / Nights must NEVER trigger 720p or CAM/TS
    p2 = parse_release(
        "A.Guide.to.Recognizing.Your.Saints.2006.BluRay.TrueHD.Atmos.10bits.HEVC.mkv"
    )
    assert p2.resolution == ""
    assert p2.audio == "TrueHD Atmos"
    assert p2.codec == "HEVC"
    assert p2.is_cam_or_ts is False

    # Actual TeleSync & CAM are caught cleanly
    p_ts = parse_release("New.Movie.2026.HDTS.XviD.avi")
    assert p_ts.is_cam_or_ts is True
    p_ts2 = parse_release("New.Movie.2026.TS.1080p.mp4")
    assert p_ts2.is_cam_or_ts is True

    # MPEG-TS container (.ts) is NOT flagged as TeleSync
    p_container = parse_release("Show.2024.S01E01.1080p.HDTV.ts")
    assert p_container.container == ".ts"
    assert p_container.is_cam_or_ts is False

    # HDR/DV/IMAX, flags, seeders, indexer
    p_hdr = parse_release(
        "Dune.Part.Two.2024.2160p.IMAX.WEB-DL.DDP5.1.Atmos.DV.HDR10+.H265",
        description="👤 184 💾 24.5 GB ⚙️ TorrentGalaxy 🇷🇺 🇮🇹",
    )
    assert p_hdr.resolution == "2160p"
    assert p_hdr.hdr == "DV + HDR10+"
    assert p_hdr.is_imax is True
    assert p_hdr.audio == "DDP Atmos"
    assert p_hdr.seeders == 184
    assert p_hdr.size_gb == 24.5
    assert "TorrentGalaxy" in p_hdr.indexer
    assert set(p_hdr.languages) == {"RUS", "ITA"}


def test_is_relevant_release_movies_years_and_tv_season_zero() -> None:
    # Unrelated movie rejected
    rel_other = parse_release("Avatar.2009.2160p.BluRay.HEVC.mkv")
    ok, reason = is_relevant_release(
        rel_other, media_type="movie", title="Inception", year=2010
    )
    assert (ok, reason) == (False, "title_mismatch")

    # Wrong year rejected
    rel_wrong_yr = parse_release("Dune.1984.2160p.BluRay.HEVC.mkv")
    ok, reason = is_relevant_release(
        rel_wrong_yr, media_type="movie", title="Dune", year=2021
    )
    assert (ok, reason) == (False, "year_mismatch")

    # Movies with years in title work cleanly!
    rel_1917 = parse_release("1917.2019.2160p.UHD.BluRay.HEVC.mkv")
    assert is_relevant_release(rel_1917, media_type="movie", title="1917", year=2019) == (
        True,
        None,
    )
    rel_2049 = parse_release("Blade.Runner.2049.2017.2160p.UHD.BluRay.mkv")
    assert is_relevant_release(
        rel_2049, media_type="movie", title="Blade Runner 2049", year=2017
    ) == (True, None)

    # TV Season 0 Specials vs Season 1
    rel_s0 = parse_release("Andor.S00E01.Special.Look.1080p.WEB-DL.mkv")
    assert is_relevant_release(
        rel_s0, media_type="tv", title="Andor", season=0, episode=1
    ) == (True, None)

    rel_s1 = parse_release("Andor.S01E01.1080p.WEB-DL.mkv")
    assert is_relevant_release(
        rel_s1, media_type="tv", title="Andor", season=0, episode=1
    ) == (False, "episode_mismatch")

    rel_s1_pack = parse_release("Andor.Season.1.Complete.1080p.WEB-DL.mkv")
    assert is_relevant_release(
        rel_s1_pack, media_type="tv", title="Andor", season=0, episode=1
    ) == (False, "specials_mismatch")
    assert is_relevant_release(
        rel_s1_pack, media_type="tv", title="Andor", season=1, episode=4
    ) == (True, None)


async def test_stream_scraper_parallel_torrentio_comet_and_dedup() -> None:
    secret_key = "torbox_secret_never_leak_999"

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "torrentio.strem.fun" in url:
            return httpx.Response(503, text="Torrentio temporary error")
        if "comet.elfhosted.com" in url:
            return httpx.Response(
                200,
                json={
                    "streams": [
                        {
                            "infoHash": HASH_1,
                            "title": "Inception.2010.2160p.WEB-DL.DV.H265-FLUX",
                            "description": "👤 90 💾 22.10 GB ⚙️ Galaxy",
                            "behaviorHints": {
                                "filename": "Inception.2010.2160p.WEB-DL.DV.H265-FLUX.mkv",
                                "videoSize": 23729694310,
                            },
                        },
                        # Duplicate release across another tracker with different hash + lower seeders
                        {
                            "infoHash": HASH_2,
                            "title": "Inception.2010.2160p.WEB-DL.DV.H265-FLUX",
                            "description": "👤 15 💾 22.15 GB ⚙️ TPB",
                            "behaviorHints": {
                                "filename": "Inception.2010.2160p.WEB-DL.DV.H265-FLUX.mkv",
                                "videoSize": 23783381401,
                            },
                        },
                        # Hash via bingeGroup
                        {
                            "title": "Inception.2010.1080p.BluRay.DTS.x264-GROUP",
                            "description": "👤 45 💾 14.00 GB ⚙️ 1337x",
                            "behaviorHints": {
                                "bingeGroup": f"comet|{HASH_3}|2160",
                                "filename": "Inception.2010.1080p.BluRay.DTS.x264-GROUP.mkv",
                            },
                        },
                    ]
                },
            )
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        scraper = StreamScraper(client)
        cands = await scraper.fetch_candidates(
            "tt1375666",
            media_type="movie",
            title="Inception",
            year=2010,
            torbox_api_key=secret_key,
        )

    assert len(cands) == 2
    hashes = {c.info_hash for c in cands}
    assert HASH_1 in hashes
    assert HASH_3 in hashes
    assert HASH_2 not in hashes  # Duplicate release collapsed keeping higher seeders
    for c in cands:
        assert secret_key not in str(c)
