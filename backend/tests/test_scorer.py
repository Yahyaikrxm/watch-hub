"""Tests for the Balanced 4K HDR/DV stream scorer and regressions."""

from __future__ import annotations

from watchhub.core.services.scorer import pick_best_candidate, score_candidates
from watchhub.core.services.scrapers import RawStreamCandidate, parse_release

H1 = "a" * 40
H2 = "b" * 40
H3 = "c" * 40
H4 = "d" * 40
H5 = "e" * 40
H6 = "f" * 40


def _cand(info_hash: str, release: str, size_gb: float, seeders: int = 50) -> RawStreamCandidate:
    size_bytes = int(size_gb * (1024**3))
    parsed = parse_release(
        release,
        filename=release if release.endswith(".mkv") else f"{release}.mkv",
        size_bytes=size_bytes,
        description=f"👤 {seeders} ⚙️ MockTracker",
    )
    return RawStreamCandidate(
        info_hash=info_hash,
        file_id=0,
        parsed=parsed,
        source_addon="torrentio",
    )


def test_dts_not_penalized_and_4k_dv_beats_1080p_remux() -> None:
    cands = [
        _cand(H1, "Inception.2010.1080p.Remux.DTS-HD.MA.5.1.AVC.mkv", 34.0, seeders=120),
        _cand(H2, "Inception.2010.2160p.WEB-DL.DDP5.1.Atmos.DV.HEVC.mkv", 18.0, seeders=80),
        _cand(H3, "Inception.2010.2160p.WEB-DL.AAC.HEVC.mkv", 18.0, seeders=80),
    ]
    ranked = score_candidates(
        cands,
        cached_hashes={H1, H2, H3},
        media_type="movie",
        title="Inception",
        original_language="en",
        year=2010,
        runtime_minutes=148,
        active_info_hash=H2,
    )
    best = pick_best_candidate(ranked)
    assert best is not None
    assert best.info_hash == H2
    assert best.is_primary is True

    by_hash = {c.info_hash: c for c in ranked}
    # 1080p DTS-HD MA Remux must NOT be rejected and scores well (just below 4K DV)
    assert by_hash[H1].rejected_reason is None
    assert by_hash[H1].score > 250.0
    assert by_hash[H2].score > by_hash[H1].score
    # Same 4K release with Atmos beats AAC
    assert by_hash[H2].score > by_hash[H3].score


def test_real_tmdb_runtime_cap_allows_4k_remux_within_budget() -> None:
    # 148m * 25 GB/hr = 61.67 GB max cap (previously capped at 36.7 GB with runtime=None)
    cands = [
        _cand(H1, "Inception.2010.2160p.UHD.Remux.DV.HDR10.TrueHD.Atmos.HEVC.mkv", 55.0),
        _cand(H2, "Inception.2010.2160p.UHD.Remux.DV.HDR10.TrueHD.Atmos.HEVC.mkv", 75.0),
    ]
    ranked = score_candidates(
        cands,
        cached_hashes={H1, H2},
        media_type="movie",
        title="Inception",
        original_language="en",
        year=2010,
        runtime_minutes=148,
        scorer_settings={"max_gb_per_hour": 25.0, "only_cached": True},
    )
    by_hash = {c.info_hash: c for c in ranked}
    assert by_hash[H1].rejected_reason is None
    assert by_hash[H2].rejected_reason == "exceeds_size_cap"


def test_original_language_aware_dub_rejection_and_junk_filtering() -> None:
    # English movie rejects Russian/Italian/French dubs without English, prefers pure ENG over RUS+ENG
    en_cands = [
        _cand(H1, "Inception.2010.1080p.BDRemux.RUS.Dub.mkv", 25.0),
        _cand(H2, "Inception.2010.2160p.WEB-DL.ITA.mkv", 18.0),
        _cand(H3, "Inception.2010.2160p.WEB-DL.RUS.ENG.HEVC.mkv", 18.0),
        _cand(H4, "Inception.2010.2160p.WEB-DL.DV.HEVC.mkv", 18.0),
        _cand(H5, "Inception.2010.2160p.Topaz.AI.Upscale.HEVC.mkv", 18.0),
        _cand(H6, "Inception.2010.HDTS.XviD.avi", 2.0),
    ]
    en_ranked = score_candidates(
        en_cands,
        cached_hashes={H1, H2, H3, H4, H5, H6},
        media_type="movie",
        title="Inception",
        original_language="en",
        year=2010,
        runtime_minutes=148,
    )
    by_h = {c.info_hash: c for c in en_ranked}
    assert by_h[H1].rejected_reason == "foreign_dub"
    assert by_h[H2].rejected_reason == "foreign_dub"
    assert by_h[H3].rejected_reason is None  # dual ENG+RUS allowed but penalized vs pure H4
    assert by_h[H4].score > by_h[H3].score
    assert by_h[H5].rejected_reason == "ai_upscale"
    assert by_h[H6].rejected_reason == "cam_or_ts"
    assert pick_best_candidate(en_ranked).info_hash == H4  # type: ignore[union-attr]

    # Korean movie (Parasite) keeps Korean original release, rejects Russian dub
    ko_cands = [
        _cand(H1, "Parasite.2019.2160p.KOR.BluRay.HEVC.mkv", 22.0),
        _cand(H2, "Parasite.2019.2160p.RUS.MVO.HEVC.mkv", 22.0),
    ]
    ko_ranked = score_candidates(
        ko_cands,
        cached_hashes={H1, H2},
        media_type="movie",
        title="Parasite",
        original_title="기생충",
        original_language="ko",
        year=2019,
        runtime_minutes=132,
    )
    ko_by_h = {c.info_hash: c for c in ko_ranked}
    assert ko_by_h[H1].rejected_reason is None
    assert ko_by_h[H2].rejected_reason == "foreign_dub"
