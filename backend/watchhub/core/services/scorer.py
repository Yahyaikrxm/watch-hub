"""Balanced 4K HDR/DV stream scorer with real-runtime sizing and language awareness."""

from __future__ import annotations

import math
from typing import Any

from watchhub.core.services.scrapers import RawStreamCandidate, is_relevant_release
from watchhub.db.models import StreamCandidate

ISO_TO_LANG: dict[str, str] = {
    "en": "ENG",
    "ko": "KOR",
    "ja": "JPN",
    "fr": "FRE",
    "it": "ITA",
    "es": "SPA",
    "de": "GER",
    "ru": "RUS",
    "hi": "HIN",
    "cs": "CZE",
    "pl": "POL",
    "uk": "UKR",
}

_RES_SCORES = {
    "2160p": 100.0,
    "1080p": 45.0,
    "720p": 15.0,
    "480p": -20.0,
}

_HDR_SCORES = {
    "DV + HDR10+": 22.0,
    "DV + HDR": 22.0,
    "DV": 18.0,
    "HDR10+": 15.0,
    "HDR10": 12.0,
    "HDR": 12.0,
}

_SOURCE_SCORES = {
    "BluRay": 18.0,
    "WEB-DL": 16.0,
    "Remux": 15.0,
    "WEBRip": 10.0,
    "HDTV": 4.0,
    "DVD": -15.0,
}

_CODEC_SCORES = {
    "HEVC": 10.0,
    "AV1": 6.0,
    "AVC": 4.0,
    "VC-1": -25.0,
}

_AUDIO_SCORES = {
    "TrueHD Atmos": 14.0,
    "DTS-HD MA": 12.0,
    "DTS:X": 12.0,
    "DDP Atmos": 10.0,
    "Atmos": 10.0,
    "TrueHD": 9.0,
    "DTS-HD": 9.0,
    "DDP 5.1": 6.0,
    "DDP": 6.0,
    "DTS": 6.0,
    "AC3": 3.0,
    "AAC": 1.0,
}

_CONTAINER_SCORES = {
    ".mkv": 8.0,
    ".mp4": 5.0,
    ".avi": -30.0,
    ".wmv": -50.0,
    ".ts": -15.0,
}


def _bitrate_sweetness_score(resolution: str, size_gb: float, eff_runtime_min: int) -> float:
    if size_gb <= 0:
        return 0.0
    hours = max(0.25, eff_runtime_min / 60.0)
    gb_per_hr = size_gb / hours

    if resolution == "2160p":
        if gb_per_hr <= 12.0:
            return (gb_per_hr / 12.0) * 15.0
        if gb_per_hr <= 22.0:
            return 15.0
        return max(8.0, 15.0 - (gb_per_hr - 22.0) * 0.35)

    if resolution == "1080p":
        if gb_per_hr <= 5.0:
            return (gb_per_hr / 5.0) * 10.0
        if gb_per_hr <= 10.0:
            return 10.0
        return max(4.0, 10.0 - (gb_per_hr - 10.0) * 0.4)

    return min(gb_per_hr, 5.0)


def score_candidates(
    candidates: list[RawStreamCandidate],
    *,
    cached_hashes: set[str],
    media_type: str,
    title: str,
    original_title: str | None = None,
    original_language: str | None = None,
    year: int | None = None,
    runtime_minutes: int | None = None,
    season: int | None = None,
    episode: int | None = None,
    scorer_settings: dict[str, Any] | None = None,
    active_info_hash: str | None = None,
) -> list[StreamCandidate]:
    """Score, filter, and rank scraped stream candidates."""
    cfg = scorer_settings or {}
    eff_runtime = (
        int(runtime_minutes)
        if (runtime_minutes and int(runtime_minutes) > 0)
        else (45 if media_type == "tv" else 110)
    )
    max_gb_per_hour = float(cfg.get("max_gb_per_hour", 25.0))
    max_size_gb = (eff_runtime / 60.0) * max_gb_per_hour
    only_cached = bool(cfg.get("only_cached", True))
    prefer_orig_lang = bool(cfg.get("prefer_original_language", True))
    profile = str(cfg.get("profile", "balanced_4k_hdr"))

    orig_tag = ISO_TO_LANG.get((original_language or "en").strip().lower(), "ENG")
    norm_cached = {h.strip().lower() for h in cached_hashes}
    active_norm = active_info_hash.strip().lower() if active_info_hash else None

    scored: list[StreamCandidate] = []
    for raw in candidates:
        p = raw.parsed
        is_cached = raw.info_hash in norm_cached
        foreign_tags = set(p.languages) - {"ENG", orig_tag}

        rejected_reason: str | None = None
        relevant, rel_reason = is_relevant_release(
            p,
            media_type=media_type,
            title=title,
            original_title=original_title,
            year=year,
            season=season,
            episode=episode,
        )
        if not relevant:
            rejected_reason = rel_reason
        elif p.is_cam_or_ts:
            rejected_reason = "cam_or_ts"
        elif p.is_ai_upscale:
            rejected_reason = "ai_upscale"
        elif p.is_60fps:
            rejected_reason = "60fps_interpolation"
        elif p.is_junk:
            rejected_reason = "junk_or_sample"
        elif p.size_gb > 0 and p.size_gb > max_size_gb:
            rejected_reason = "exceeds_size_cap"
        elif prefer_orig_lang:
            if orig_tag == "ENG":
                if (p.has_cyrillic or foreign_tags) and not p.has_english:
                    rejected_reason = "foreign_dub"
            else:
                if (p.has_cyrillic and orig_tag != "RUS") or (
                    foreign_tags and not p.has_english and orig_tag not in p.languages
                ):
                    rejected_reason = "foreign_dub"

        hard_rejected = rejected_reason is not None
        if not hard_rejected and only_cached and not is_cached:
            rejected_reason = "not_cached"

        if hard_rejected:
            total_score = -1000.0
        else:
            score = 0.0
            score += _RES_SCORES.get(p.resolution, 0.0)
            if p.hdr:
                score += _HDR_SCORES.get(p.hdr, 0.0)
            if p.is_imax:
                score += 8.0
            if p.source_badge:
                score += _SOURCE_SCORES.get(p.source_badge, 0.0)
            if profile == "max_fidelity_remux" and p.source_badge == "Remux":
                score += 20.0
            elif profile == "bandwidth_efficient" and p.resolution == "2160p" and p.size_gb > 20.0:
                score -= 10.0
            if p.codec:
                score += _CODEC_SCORES.get(p.codec, 0.0)
            if p.audio:
                score += _AUDIO_SCORES.get(p.audio, 0.0)
            score += _CONTAINER_SCORES.get(p.container, 0.0)
            score += _bitrate_sweetness_score(p.resolution, p.size_gb, eff_runtime)

            if p.is_dub:
                score -= 40.0
            elif foreign_tags or (p.has_cyrillic and orig_tag != "RUS"):
                score -= 30.0
            elif not p.is_hybrid and not p.is_multi:
                score += 5.0

            if p.is_hybrid or p.is_multi:
                score -= 5.0

            if is_cached:
                score += 200.0
            if p.seeders > 0:
                score += min(math.log2(p.seeders + 1) * 2.0, 10.0)

            total_score = round(score, 2)

        scored.append(
            StreamCandidate(
                info_hash=raw.info_hash,
                file_id=raw.file_id,
                release_name=p.release_name,
                size_bytes=p.size_bytes,
                size_gb=p.size_gb,
                score=total_score,
                is_cached=is_cached,
                seeders=p.seeders,
                indexer=p.indexer or raw.source_addon,
                resolution=p.resolution,
                hdr=p.hdr,
                codec=p.codec,
                audio=p.audio,
                source_badge=p.source_badge,
                languages=list(p.languages),
                is_primary=bool(active_norm and raw.info_hash == active_norm),
                rejected_reason=rejected_reason,
            )
        )

    scored.sort(
        key=lambda c: (
            c.rejected_reason is None,
            c.is_cached,
            c.score,
            c.seeders,
        ),
        reverse=True,
    )
    return scored


def pick_best_candidate(candidates: list[StreamCandidate]) -> StreamCandidate | None:
    """Return the highest-ranked eligible stream candidate."""
    for cand in candidates:
        if cand.rejected_reason is None:
            return cand
    return None
