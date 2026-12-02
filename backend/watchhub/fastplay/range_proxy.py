"""RFC 7233 Range parsing, segment planning, and safe local-disk resolution."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

_EXPLICIT_RANGE_RE = re.compile(r"^bytes=(\d+)-(\d*)$", re.IGNORECASE)
_SUFFIX_RANGE_RE = re.compile(r"^bytes=-(\d+)$", re.IGNORECASE)


class RangeNotSatisfiableError(Exception):
    """Raised when an HTTP Range header cannot be satisfied for total_size."""

    def __init__(self, total_size: int) -> None:
        self.total_size = total_size
        super().__init__(f"Range not satisfiable for total_size={total_size}")


@dataclass(frozen=True)
class ByteRange:
    start: int
    end: int
    is_partial: bool

    @property
    def length(self) -> int:
        return self.end - self.start + 1


@dataclass(frozen=True)
class StreamSegment:
    kind: Literal["head", "tail", "cdn"]
    start: int
    length: int

    @property
    def end(self) -> int:
        return self.start + self.length - 1


@dataclass(frozen=True)
class StreamPlan:
    source: Literal["HEAD_CACHE", "TAIL_CACHE", "HYBRID", "TORBOX_CDN"]
    segments: list[StreamSegment]


def parse_range_header(range_header: str | None, total_size: int) -> ByteRange:
    """Parse an RFC 7233 single byte range including suffix ranges (bytes=-N)."""
    if total_size <= 0:
        raise RangeNotSatisfiableError(0)

    if range_header is None or not range_header.strip():
        return ByteRange(start=0, end=total_size - 1, is_partial=False)

    header = range_header.strip()
    if "," in header:
        raise RangeNotSatisfiableError(total_size)

    suffix_match = _SUFFIX_RANGE_RE.match(header)
    if suffix_match:
        suffix_len = int(suffix_match.group(1))
        if suffix_len <= 0:
            raise RangeNotSatisfiableError(total_size)
        start = max(0, total_size - suffix_len)
        return ByteRange(start=start, end=total_size - 1, is_partial=True)

    explicit_match = _EXPLICIT_RANGE_RE.match(header)
    if explicit_match:
        start = int(explicit_match.group(1))
        raw_end = explicit_match.group(2)
        end = int(raw_end) if raw_end else total_size - 1
        if start >= total_size:
            raise RangeNotSatisfiableError(total_size)
        end = min(end, total_size - 1)
        if start > end:
            raise RangeNotSatisfiableError(total_size)
        return ByteRange(start=start, end=end, is_partial=True)

    raise RangeNotSatisfiableError(total_size)


def plan_stream_segments(
    byte_range: ByteRange,
    *,
    total_size: int,
    head_bytes: int,
    tail_start_byte: int,
    tail_bytes: int,
    has_head: bool,
    has_tail: bool,
) -> StreamPlan:
    """Choose the optimal segment plan across head cache, tail cache, and CDN."""
    if (
        has_tail
        and tail_bytes > 0
        and byte_range.start >= tail_start_byte
        and byte_range.end < total_size
    ):
        offset = byte_range.start - tail_start_byte
        return StreamPlan(
            source="TAIL_CACHE",
            segments=[StreamSegment(kind="tail", start=offset, length=byte_range.length)],
        )

    if has_head and head_bytes > 0 and byte_range.end < head_bytes:
        return StreamPlan(
            source="HEAD_CACHE",
            segments=[
                StreamSegment(kind="head", start=byte_range.start, length=byte_range.length)
            ],
        )

    if has_head and head_bytes > 0 and byte_range.start < head_bytes <= byte_range.end:
        head_len = head_bytes - byte_range.start
        if (
            has_tail
            and tail_bytes > 0
            and head_bytes == tail_start_byte
            and byte_range.end < total_size
        ):
            tail_len = byte_range.end - tail_start_byte + 1
            return StreamPlan(
                source="HYBRID",
                segments=[
                    StreamSegment(kind="head", start=byte_range.start, length=head_len),
                    StreamSegment(kind="tail", start=0, length=tail_len),
                ],
            )
        cdn_len = byte_range.end - head_bytes + 1
        return StreamPlan(
            source="HYBRID",
            segments=[
                StreamSegment(kind="head", start=byte_range.start, length=head_len),
                StreamSegment(kind="cdn", start=head_bytes, length=cdn_len),
            ],
        )

    return StreamPlan(
        source="TORBOX_CDN",
        segments=[StreamSegment(kind="cdn", start=byte_range.start, length=byte_range.length)],
    )


def resolve_safe_local_video(
    local_video_path: str | None, allowed_roots: list[Path]
) -> Path | None:
    """Resolve local_video_path and verify it is a file strictly inside allowed_roots."""
    if not local_video_path:
        return None
    try:
        candidate = Path(local_video_path).resolve(strict=False)
        if not candidate.is_file():
            return None
        for root in allowed_roots:
            resolved_root = Path(root).resolve(strict=False)
            if candidate.is_relative_to(resolved_root):
                return candidate
    except OSError:
        return None
    return None
