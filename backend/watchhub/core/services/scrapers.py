"""Single authoritative release parser, relevance validator, and parallel stream scrapers."""

from __future__ import annotations

import asyncio
import base64
import json
import re
from dataclasses import dataclass, field
from typing import Any

import httpx

from watchhub.fastplay.cache_engine import validate_info_hash

TORRENTIO_BASE = "https://torrentio.strem.fun"
COMET_BASE = "https://comet.elfhosted.com"
_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

_REMASTER_4K_RE = re.compile(
    r"\b(?:4k|uhd)[\s._-]*remaster(?:ed)?\b|\bremaster(?:ed)?[\s._-]*(?:in[\s._-]*)?(?:4k|uhd)\b",
    re.IGNORECASE,
)
_RES_2160P_RE = re.compile(r"\b2160p\b", re.IGNORECASE)
_RES_1080P_RE = re.compile(r"\b1080p\b", re.IGNORECASE)
_RES_720P_RE = re.compile(r"\b720p\b", re.IGNORECASE)
_RES_SD_RE = re.compile(r"\b(?:480p|576p)\b", re.IGNORECASE)
_RES_4K_UHD_RE = re.compile(r"\b(?:4k|uhd)\b", re.IGNORECASE)

_DV_RE = re.compile(r"\b(?:dv|dovi|dolby[\s._-]?vision)\b", re.IGNORECASE)
_HDR10_PLUS_RE = re.compile(r"\bhdr10\+|hdr10plus\b", re.IGNORECASE)
_HDR10_RE = re.compile(r"\bhdr10\b", re.IGNORECASE)
_HDR_RE = re.compile(r"\bhdr\b", re.IGNORECASE)
_IMAX_RE = re.compile(r"\bimax\b", re.IGNORECASE)

_EXT_STRIP_RE = re.compile(r"\.(?:mkv|mp4|avi|ts|wmv|m4v|webm)(?=\s|$)", re.IGNORECASE)
_CAM_TS_RE = re.compile(
    r"\b(?:cam|hdcam|camrip|ts|telesync|hdts|telecine|tc|scr|dvdscr|r5|workprint)\b",
    re.IGNORECASE,
)
_AI_UPSCALE_RE = re.compile(
    r"\b(?:topaz|ai[\s._-]?upscal\w*|upscaled)\b", re.IGNORECASE
)
_FPS60_RE = re.compile(r"\b60\s?fps\b", re.IGNORECASE)
_JUNK_RE = re.compile(r"\b(?:sample|trailer|1xbet|extras|bonus)\b", re.IGNORECASE)

_REMUX_RE = re.compile(r"\b(?:bd)?remux\b", re.IGNORECASE)
_BLURAY_RE = re.compile(r"\b(?:blu[\s._-]?ray|bdrip|brrip)\b", re.IGNORECASE)
_WEBDL_RE = re.compile(r"\bweb[\s._-]?dl\b", re.IGNORECASE)
_WEBRIP_RE = re.compile(r"\bweb[\s._-]?rip\b", re.IGNORECASE)
_HDTV_RE = re.compile(r"\bhdtv\b", re.IGNORECASE)
_DVD_RE = re.compile(r"\bdvd(?:rip)?\b", re.IGNORECASE)

_HEVC_RE = re.compile(r"\b(?:hevc|[xh]\.?265)\b", re.IGNORECASE)
_AV1_RE = re.compile(r"\bav1\b", re.IGNORECASE)
_AVC_RE = re.compile(r"\b(?:avc|[xh]\.?264)\b", re.IGNORECASE)
_VC1_RE = re.compile(r"\bvc[\s._-]?1\b", re.IGNORECASE)

_ATMOS_RE = re.compile(r"\batmos\b", re.IGNORECASE)
_TRUEHD_RE = re.compile(r"\btrue[\s._-]?hd\b", re.IGNORECASE)
_DTS_HD_MA_RE = re.compile(r"\bdts[\s._-]?hd[\s._-]?(?:ma|hra)\b", re.IGNORECASE)
_DTS_X_RE = re.compile(r"\bdts[:\s._-]?x\b", re.IGNORECASE)
_DTS_HD_RE = re.compile(r"\bdts[\s._-]?hd\b", re.IGNORECASE)
_DTS_RE = re.compile(r"\bdts\b", re.IGNORECASE)
_DDP_51_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:ddp|dd\+|e[\s._-]?ac[\s._-]?3)[\s._-]?5[\s._-]?1(?![A-Za-z0-9])",
    re.IGNORECASE,
)
_DDP_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:ddp|dd\+|e[\s._-]?ac[\s._-]?3)(?:[\s._-]?[257][\s._-]?[01])?(?![A-Za-z0-9])",
    re.IGNORECASE,
)
_AC3_RE = re.compile(r"\b(?:ac3|dd[\s._-]?5[\s._-]?1|dolby[\s._-]?digital)\b", re.IGNORECASE)
_AAC_RE = re.compile(r"\baac\b", re.IGNORECASE)

_CONTAINER_RE = re.compile(r"\.(mkv|mp4|avi|ts|wmv|m4v|webm)\b", re.IGNORECASE)
_SIZE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(TB|TiB|GB|GiB|MB|MiB)", re.IGNORECASE)
_SEEDERS_RE = re.compile(r"👤\s*(\d+)")
_INDEXER_RE = re.compile(r"⚙️\s*([^\n|👤💾]+)")
_CYRILLIC_RE = re.compile(r"[\u0400-\u04FF]")
_DUB_RE = re.compile(r"\b(?:dub|dubbed|mvo|avo|dvo|vo)\b", re.IGNORECASE)
_MULTI_RE = re.compile(r"\b(?:multi|dual)\b", re.IGNORECASE)
_HYBRID_RE = re.compile(r"\bhybrid\b", re.IGNORECASE)
_YEAR_RE = re.compile(r"\b(19\d\d|20\d\d)\b")
_EP_RANGE_RE = re.compile(
    r"\bS(\d{1,2})[\s._-]*E(\d{1,3})(?:[\s._-]*[-–][\s._-]*E?(\d{1,3})|E(\d{1,3}))?\b",
    re.IGNORECASE,
)
_ALT_EP_RE = re.compile(r"\b(\d{1,2})x(\d{1,3})\b", re.IGNORECASE)
_SEASON_ONLY_RE = re.compile(r"\b(?:s(\d{1,2})|season[\s._-]*(\d{1,2}))\b", re.IGNORECASE)
_COMPLETE_PACK_RE = re.compile(
    r"\b(?:complete[\s._-]*(?:series|collection)|s0?1[\s._-]*-[\s._-]*s0?\d{1,2})\b",
    re.IGNORECASE,
)
_SPECIAL_TAG_RE = re.compile(r"\b(?:specials?|s00|season[\s._-]*0+)\b", re.IGNORECASE)

_FLAG_TO_LANG = {
    "🇷🇺": "RUS",
    "🇺🇦": "UKR",
    "🇮🇹": "ITA",
    "🇫🇷": "FRE",
    "🇪🇸": "SPA",
    "🇲🇽": "SPA",
    "🇩🇪": "GER",
    "🇨🇿": "CZE",
    "🇵🇱": "POL",
    "🇮🇳": "HIN",
    "🇬🇧": "ENG",
    "🇺🇸": "ENG",
    "🇰🇷": "KOR",
    "🇯🇵": "JPN",
}

_LANG_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("RUS", re.compile(r"\b(?:rus|russian)\b", re.IGNORECASE)),
    ("UKR", re.compile(r"\b(?:ukr|ukrainian)\b", re.IGNORECASE)),
    ("ITA", re.compile(r"\b(?:ita|italian)\b", re.IGNORECASE)),
    ("FRE", re.compile(r"\b(?:vff|vfq|truefrench|fre|french)\b", re.IGNORECASE)),
    ("CZE", re.compile(r"\b(?:cz|cze|czech)\b", re.IGNORECASE)),
    ("SPA", re.compile(r"\b(?:spa|spanish|latino|castellano)\b", re.IGNORECASE)),
    ("GER", re.compile(r"\b(?:ger|german)\b", re.IGNORECASE)),
    ("HIN", re.compile(r"\b(?:hin|hindi)\b", re.IGNORECASE)),
    ("KOR", re.compile(r"\b(?:kor|korean)\b", re.IGNORECASE)),
    ("JPN", re.compile(r"\b(?:jpn|japanese)\b", re.IGNORECASE)),
    ("POL", re.compile(r"\b(?:pol|polish)\b", re.IGNORECASE)),
    ("ENG", re.compile(r"\b(?:eng|english)\b", re.IGNORECASE)),
]

_STOP_WORDS = frozenset({"the", "a", "an", "of", "and", "in", "on", "at", "to", "for"})


@dataclass
class ParsedRelease:
    release_name: str
    filename: str
    resolution: str
    hdr: str | None
    is_imax: bool
    source_badge: str | None
    codec: str | None
    audio: str | None
    container: str
    size_bytes: int
    size_gb: float
    seeders: int
    indexer: str
    is_cam_or_ts: bool
    is_ai_upscale: bool
    is_60fps: bool
    is_junk: bool
    has_cyrillic: bool
    has_english: bool
    is_dub: bool
    is_multi: bool
    is_hybrid: bool
    languages: list[str] = field(default_factory=list)


@dataclass
class RawStreamCandidate:
    info_hash: str
    file_id: int | None
    parsed: ParsedRelease
    source_addon: str


def _parse_size_bytes(text: str, explicit_size: int | None) -> int:
    if explicit_size is not None and int(explicit_size) > 0:
        return int(explicit_size)
    match = _SIZE_RE.search(text)
    if not match:
        return 0
    val = float(match.group(1))
    unit = match.group(2).upper()
    if unit.startswith("T"):
        return int(val * (1024**4))
    if unit.startswith("G"):
        return int(val * (1024**3))
    if unit.startswith("M"):
        return int(val * (1024**2))
    return 0


def parse_release(
    raw_title: str,
    filename: str = "",
    size_bytes: int | None = None,
    description: str = "",
) -> ParsedRelease:
    """Single authoritative metadata/codec/HDR/language parser for torrent releases."""
    clean_raw = (raw_title or "").strip()
    clean_desc = (description or "").strip()
    clean_file = (filename or "").strip()

    first_line = (
        clean_raw.splitlines()[0].strip()
        if clean_raw
        else (clean_desc.splitlines()[0].strip() if clean_desc else clean_file)
    )
    release_name = first_line or clean_file

    name_and_file = f"{release_name} {clean_file}".strip()
    meta_text = "\n".join(p for p in (clean_raw, clean_desc, clean_file) if p)

    # Strip file extension before checking CAM/TS so ".ts" container isn't flagged as TeleSync
    cam_probe = _EXT_STRIP_RE.sub(" ", name_and_file)
    is_cam_or_ts = bool(_CAM_TS_RE.search(cam_probe))
    is_ai_upscale = bool(_AI_UPSCALE_RE.search(name_and_file))
    is_60fps = bool(_FPS60_RE.search(name_and_file))
    is_junk = bool(_JUNK_RE.search(cam_probe))

    # Resolution precedence: 2160p -> 1080p -> 720p -> 480p -> 4K/UHD (excluding "4K Remaster")
    res_scratch = _REMASTER_4K_RE.sub(" ", name_and_file)
    if _RES_2160P_RE.search(name_and_file):
        resolution = "2160p"
    elif _RES_1080P_RE.search(name_and_file):
        resolution = "1080p"
    elif _RES_720P_RE.search(name_and_file):
        resolution = "720p"
    elif _RES_SD_RE.search(name_and_file):
        resolution = "480p"
    elif _RES_4K_UHD_RE.search(res_scratch):
        resolution = "2160p"
    else:
        resolution = ""

    # HDR + Dolby Vision + IMAX
    has_dv = bool(_DV_RE.search(meta_text))
    has_hdr10p = bool(_HDR10_PLUS_RE.search(meta_text))
    has_hdr10 = bool(_HDR10_RE.search(meta_text))
    has_hdr = has_hdr10p or has_hdr10 or bool(_HDR_RE.search(meta_text))
    if has_dv and has_hdr10p:
        hdr: str | None = "DV + HDR10+"
    elif has_dv and has_hdr:
        hdr = "DV + HDR"
    elif has_dv:
        hdr = "DV"
    elif has_hdr10p:
        hdr = "HDR10+"
    elif has_hdr10:
        hdr = "HDR10"
    elif has_hdr:
        hdr = "HDR"
    else:
        hdr = None
    is_imax = bool(_IMAX_RE.search(name_and_file))

    # Source badge
    if is_cam_or_ts:
        source_badge: str | None = "CAM"
    elif _REMUX_RE.search(name_and_file):
        source_badge = "Remux"
    elif _BLURAY_RE.search(name_and_file):
        source_badge = "BluRay"
    elif _WEBDL_RE.search(name_and_file):
        source_badge = "WEB-DL"
    elif _WEBRIP_RE.search(name_and_file):
        source_badge = "WEBRip"
    elif _HDTV_RE.search(name_and_file):
        source_badge = "HDTV"
    elif _DVD_RE.search(name_and_file):
        source_badge = "DVD"
    else:
        source_badge = None

    # Codec
    if _HEVC_RE.search(name_and_file):
        codec: str | None = "HEVC"
    elif _AV1_RE.search(name_and_file):
        codec = "AV1"
    elif _AVC_RE.search(name_and_file):
        codec = "AVC"
    elif _VC1_RE.search(name_and_file):
        codec = "VC-1"
    else:
        codec = None

    # Audio (check combined Atmos variants first)
    has_atmos = bool(_ATMOS_RE.search(name_and_file))
    has_truehd = bool(_TRUEHD_RE.search(name_and_file))
    has_ddp = bool(_DDP_RE.search(name_and_file))
    if has_atmos and has_truehd:
        audio: str | None = "TrueHD Atmos"
    elif has_atmos and has_ddp:
        audio = "DDP Atmos"
    elif has_atmos:
        audio = "Atmos"
    elif has_truehd:
        audio = "TrueHD"
    elif _DTS_HD_MA_RE.search(name_and_file):
        audio = "DTS-HD MA"
    elif _DTS_X_RE.search(name_and_file):
        audio = "DTS:X"
    elif _DTS_HD_RE.search(name_and_file):
        audio = "DTS-HD"
    elif _DTS_RE.search(name_and_file):
        audio = "DTS"
    elif _DDP_51_RE.search(name_and_file):
        audio = "DDP 5.1"
    elif has_ddp:
        audio = "DDP"
    elif _AC3_RE.search(name_and_file):
        audio = "AC3"
    elif _AAC_RE.search(name_and_file):
        audio = "AAC"
    else:
        audio = None

    # Container extension
    ext_source = clean_file or release_name
    ext_matches = _CONTAINER_RE.findall(ext_source)
    container = f".{ext_matches[-1].lower()}" if ext_matches else ""

    # Size, seeders, indexer
    resolved_size_bytes = _parse_size_bytes(meta_text, size_bytes)
    size_gb = round(resolved_size_bytes / (1024**3), 2) if resolved_size_bytes > 0 else 0.0

    seed_m = _SEEDERS_RE.search(meta_text)
    seeders = int(seed_m.group(1)) if seed_m else 0

    idx_m = _INDEXER_RE.search(meta_text)
    indexer = idx_m.group(1).strip() if idx_m else ""

    # Languages
    langs: list[str] = []
    for flag, code in _FLAG_TO_LANG.items():
        if flag in meta_text and code not in langs:
            langs.append(code)
    for code, pat in _LANG_PATTERNS:
        if pat.search(meta_text) and code not in langs:
            langs.append(code)

    has_cyrillic = bool(_CYRILLIC_RE.search(name_and_file))
    if has_cyrillic and "RUS" not in langs:
        langs.append("RUS")

    return ParsedRelease(
        release_name=release_name,
        filename=clean_file,
        resolution=resolution,
        hdr=hdr,
        is_imax=is_imax,
        source_badge=source_badge,
        codec=codec,
        audio=audio,
        container=container,
        size_bytes=resolved_size_bytes,
        size_gb=size_gb,
        seeders=seeders,
        indexer=indexer,
        is_cam_or_ts=is_cam_or_ts,
        is_ai_upscale=is_ai_upscale,
        is_60fps=is_60fps,
        is_junk=is_junk,
        has_cyrillic=has_cyrillic,
        has_english=("ENG" in langs),
        is_dub=bool(_DUB_RE.search(name_and_file)),
        is_multi=bool(_MULTI_RE.search(name_and_file)),
        is_hybrid=bool(_HYBRID_RE.search(name_and_file)),
        languages=langs,
    )


def _latin_tokens(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9]+", (text or "").lower())
    filtered = [w for w in words if w not in _STOP_WORDS]
    return filtered or words


def _extract_episode_markers(text: str) -> set[tuple[int, int]]:
    markers: set[tuple[int, int]] = set()
    for s_str, e1_str, e_range_str, e_next_str in _EP_RANGE_RE.findall(text):
        s_num = int(s_str)
        e1 = int(e1_str)
        if e_range_str:
            e2 = int(e_range_str)
            for ep in range(min(e1, e2), min(max(e1, e2), e1 + 30) + 1):
                markers.add((s_num, ep))
        elif e_next_str:
            markers.add((s_num, e1))
            markers.add((s_num, int(e_next_str)))
        else:
            markers.add((s_num, e1))

    for s_str, e_str in _ALT_EP_RE.findall(text):
        markers.add((int(s_str), int(e_str)))
    return markers


def is_relevant_release(
    parsed: ParsedRelease,
    *,
    media_type: str,
    title: str,
    original_title: str | None = None,
    year: int | None = None,
    season: int | None = None,
    episode: int | None = None,
) -> tuple[bool, str | None]:
    """Validate that a scraped torrent matches the requested title, year, and episode."""
    release_text = f"{parsed.release_name} {parsed.filename}".strip()
    title_check_text = release_text
    if media_type == "tv":
        # Match show title against the prefix before SxxExx / 2x07 / Season X so
        # episode subtitles (e.g. "Platonic S02E07 The Office Party") cannot false-match.
        first_marker_pos: int | None = None
        for pat in (_EP_RANGE_RE, _ALT_EP_RE, _SEASON_ONLY_RE):
            m = pat.search(release_text)
            if m is not None and (first_marker_pos is None or m.start() < first_marker_pos):
                first_marker_pos = m.start()
        if first_marker_pos is not None:
            prefix = release_text[:first_marker_pos].strip()
            if _latin_tokens(prefix):
                title_check_text = prefix

    release_words = set(_latin_tokens(title_check_text))

    candidate_titles = [t for t in (title, original_title) if t]
    title_matched = False
    for cand_title in candidate_titles:
        tokens = _latin_tokens(cand_title)
        if not tokens:
            continue
        matched = sum(1 for tok in tokens if tok in release_words)
        if len(tokens) <= 2:
            if matched == len(tokens):
                title_matched = True
                break
        elif matched / len(tokens) >= 0.6:
            title_matched = True
            break

    if not title_matched:
        return (False, "title_mismatch")

    # Movie year check (strip years embedded in the canonical title like 1917 / 2001 / 2049)
    if media_type == "movie" and year is not None:
        title_years = set(_YEAR_RE.findall(f"{title} {original_title or ''}"))
        rel_years = {
            int(y) for y in _YEAR_RE.findall(release_text) if y not in title_years
        }
        if rel_years and not any(abs(ry - int(year)) <= 1 for ry in rel_years):
            return (False, "year_mismatch")

    # TV Season & Episode validation (preserving Season 0 Specials!)
    if media_type == "tv" and season is not None and episode is not None:
        s_req = int(season)
        e_req = int(episode)
        markers = _extract_episode_markers(release_text)
        if markers:
            if (s_req, e_req) not in markers:
                return (False, "episode_mismatch")
        else:
            if s_req == 0:
                if not _SPECIAL_TAG_RE.search(release_text):
                    return (False, "specials_mismatch")
            else:
                explicit_seasons = {
                    int(m[0] or m[1])
                    for m in _SEASON_ONLY_RE.findall(release_text)
                    if (m[0] or m[1])
                }
                if explicit_seasons and s_req not in explicit_seasons:
                    if not _COMPLETE_PACK_RE.search(release_text):
                        return (False, "season_mismatch")
                elif not explicit_seasons and not _COMPLETE_PACK_RE.search(release_text):
                    return (False, "season_mismatch")

    return (True, None)


def _extract_info_hash(stream: dict[str, Any]) -> str | None:
    raw = stream.get("infoHash")
    if isinstance(raw, str) and raw.strip():
        try:
            return validate_info_hash(raw)
        except ValueError:
            pass
    binge = (stream.get("behaviorHints") or {}).get("bingeGroup") or ""
    for part in str(binge).split("|"):
        part = part.strip()
        if len(part) in (40, 64):
            try:
                return validate_info_hash(part)
            except ValueError:
                continue
    return None


def _dedup_group_key(parsed: ParsedRelease) -> tuple[str, str, str, str]:
    norm_name = " ".join(re.findall(r"[a-z0-9]+", parsed.release_name.lower()))
    return (
        norm_name,
        parsed.resolution,
        parsed.codec or "",
        parsed.source_badge or "",
    )


class StreamScraper:
    """Parallel async Stremio stream scraper (Torrentio + Comet)."""

    def __init__(
        self,
        http_client: httpx.AsyncClient,
        *,
        timeout_seconds: float = 8.0,
        comet_enabled: bool = True,
    ) -> None:
        self.http_client = http_client
        self.timeout_seconds = timeout_seconds
        self.comet_enabled = comet_enabled

    async def _fetch_addon(
        self, url: str, addon_name: str
    ) -> list[RawStreamCandidate]:
        resp = await self.http_client.get(
            url,
            headers={"User-Agent": _USER_AGENT, "Accept": "application/json"},
            timeout=self.timeout_seconds,
        )
        resp.raise_for_status()
        data = resp.json()
        streams = data.get("streams") if isinstance(data, dict) else None
        if not isinstance(streams, list):
            return []

        results: list[RawStreamCandidate] = []
        for s in streams:
            if not isinstance(s, dict):
                continue
            info_hash = _extract_info_hash(s)
            if not info_hash:
                continue
            hints = s.get("behaviorHints") or {}
            filename = str(hints.get("filename") or "")
            raw_size = hints.get("videoSize")
            size_int = int(raw_size) if isinstance(raw_size, (int, float)) else None
            parsed = parse_release(
                str(s.get("title") or ""),
                filename=filename,
                size_bytes=size_int,
                description=f"{s.get('description') or ''} {s.get('name') or ''}",
            )
            # Never treat Stremio/Torrentio fileIdx as a TorBox file_id — TorBox
            # assigns its own arbitrary file.id order inside season packs.
            results.append(
                RawStreamCandidate(
                    info_hash=info_hash,
                    file_id=None,
                    parsed=parsed,
                    source_addon=addon_name,
                )
            )
        return results

    async def fetch_candidates(
        self,
        imdb_id: str,
        *,
        media_type: str,
        title: str,
        original_title: str | None = None,
        year: int | None = None,
        season: int | None = None,
        episode: int | None = None,
        torbox_api_key: str = "",
    ) -> list[RawStreamCandidate]:
        """Query Torrentio and Comet in parallel and deduplicate identical releases."""
        if not imdb_id:
            return []

        stremio_type = "series" if media_type == "tv" else "movie"
        if media_type == "tv" and season is not None and episode is not None:
            stremio_id = f"{imdb_id}:{int(season)}:{int(episode)}"
        else:
            stremio_id = imdb_id

        tasks: list[asyncio.Future[Any] | Any] = [
            self._fetch_addon(
                f"{TORRENTIO_BASE}/stream/{stremio_type}/{stremio_id}.json",
                "torrentio",
            )
        ]

        clean_key = (torbox_api_key or "").strip()
        if self.comet_enabled and clean_key:
            cfg_json = json.dumps(
                {
                    "debridServices": [{"service": "torbox", "apiKey": clean_key}],
                    "indexers": ["bitsearch", "torrentgalaxy", "thepiratebay"],
                },
                separators=(",", ":"),
            )
            b64_cfg = base64.b64encode(cfg_json.encode("utf-8")).decode("ascii")
            tasks.append(
                self._fetch_addon(
                    f"{COMET_BASE}/{b64_cfg}/stream/{stremio_type}/{stremio_id}.json",
                    "comet",
                )
            )

        batches = await asyncio.gather(*tasks, return_exceptions=True)
        by_hash: dict[str, RawStreamCandidate] = {}
        for batch in batches:
            if isinstance(batch, Exception) or not isinstance(batch, list):
                continue
            for cand in batch:
                existing = by_hash.get(cand.info_hash)
                if existing is None:
                    by_hash[cand.info_hash] = cand
                else:
                    # Keep richer metadata / higher seeders
                    if cand.parsed.seeders > existing.parsed.seeders or (
                        not existing.parsed.filename and cand.parsed.filename
                    ):
                        by_hash[cand.info_hash] = cand

        # Collapse duplicate releases across trackers with identical normalized release + spec + ~size
        grouped: dict[tuple[str, str, str, str], list[RawStreamCandidate]] = {}
        for cand in by_hash.values():
            gkey = _dedup_group_key(cand.parsed)
            bucket = grouped.setdefault(gkey, [])
            replaced = False
            for idx, prev in enumerate(bucket):
                if (
                    cand.parsed.size_gb == 0
                    or prev.parsed.size_gb == 0
                    or abs(cand.parsed.size_gb - prev.parsed.size_gb) <= 0.25
                ):
                    if cand.parsed.seeders > prev.parsed.seeders:
                        bucket[idx] = cand
                    replaced = True
                    break
            if not replaced:
                bucket.append(cand)

        return [cand for bucket in grouped.values() for cand in bucket]
