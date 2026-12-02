"""Rotating JSONL structured log store with automatic secret scrubbing."""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Iterable

from watchhub.db.models import LogEntry

VALID_SUBSYSTEMS = frozenset(
    {"core", "fastplay", "letterboxd", "fetcher", "automation", "datesync"}
)

_QUERY_SECRET_RE = re.compile(
    r"([?&](?:token|api_key|apikey|pass|password|secret|key)=)([^&\s\"']+)",
    re.IGNORECASE,
)
_USERINFO_URL_RE = re.compile(r"(https?://)([^:@/\s]+):([^@/\s]+)(@)", re.IGNORECASE)
_AUTH_HEADER_RE = re.compile(
    r"((?:authorization|x-emby-token|x-mediabrowser-token)\s*[:=]\s*(?:Bearer\s+|Basic\s+)?)([A-Za-z0-9._\-+/=]{6,})",
    re.IGNORECASE,
)


def scrub_secrets(text: str, extra_secrets: Iterable[str] = ()) -> str:
    """Redact credentials, tokens, and Basic auth userinfo from text."""
    if not text:
        return text
    cleaned = _QUERY_SECRET_RE.sub(r"\1[REDACTED]", text)
    cleaned = _USERINFO_URL_RE.sub(r"\1[REDACTED]:[REDACTED]\4", cleaned)
    cleaned = _AUTH_HEADER_RE.sub(r"\1[REDACTED]", cleaned)
    for secret in extra_secrets:
        val = (secret or "").strip()
        if len(val) >= 4:
            cleaned = cleaned.replace(val, "[REDACTED]")
    return cleaned


def _scrub_obj(obj: Any, extra_secrets: Iterable[str] = ()) -> Any:
    if isinstance(obj, str):
        return scrub_secrets(obj, extra_secrets)
    if isinstance(obj, dict):
        sanitized: dict[str, Any] = {}
        for k, v in obj.items():
            kl = str(k).lower()
            if any(tok in kl for tok in ("password", "api_key", "apikey", "secret", "token", "webdav_pass")):
                sanitized[str(k)] = "[REDACTED]"
            else:
                sanitized[str(k)] = _scrub_obj(v, extra_secrets)
        return sanitized
    if isinstance(obj, list):
        return [_scrub_obj(item, extra_secrets) for item in obj]
    return obj


class StructuredLogStore:
    """Writes rotating JSONL logs per subsystem and reads filtered entries cleanly."""

    def __init__(
        self,
        logs_dir: Path,
        *,
        max_bytes: int = 2 * 1024 * 1024,
        backup_count: int = 3,
        extra_secrets: Iterable[str] = (),
    ) -> None:
        self.logs_dir = Path(logs_dir)
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        self.max_bytes = max_bytes
        self.backup_count = backup_count
        self._extra_secrets = tuple(s for s in extra_secrets if s and len(s.strip()) >= 4)
        self._lock = threading.Lock()
        self._handlers: dict[str, RotatingFileHandler] = {}

    def _get_handler(self, subsystem: str) -> RotatingFileHandler:
        handler = self._handlers.get(subsystem)
        if handler is None:
            log_path = self.logs_dir / f"{subsystem}.jsonl"
            handler = RotatingFileHandler(
                log_path,
                maxBytes=self.max_bytes,
                backupCount=self.backup_count,
                encoding="utf-8",
            )
            self._handlers[subsystem] = handler
        return handler

    def log(
        self,
        subsystem: str,
        level: str,
        message: str,
        context: dict[str, Any] | None = None,
    ) -> LogEntry:
        """Write a scrubbed JSONL log entry for the given subsystem."""
        sub = subsystem if subsystem in VALID_SUBSYSTEMS else "core"
        now = time.time()
        iso_time = datetime.fromtimestamp(now, tz=timezone.utc).isoformat()
        clean_message = scrub_secrets(message, self._extra_secrets)
        clean_context = _scrub_obj(context or {}, self._extra_secrets)
        entry = LogEntry(
            timestamp=now,
            iso_time=iso_time,
            level=level.upper(),
            subsystem=sub,
            message=clean_message,
            context=clean_context,
        )
        record = logging.LogRecord(
            name=f"watchhub.{sub}",
            level=logging.INFO,
            pathname="",
            lineno=0,
            msg=entry.model_dump_json(),
            args=(),
            exc_info=None,
        )
        with self._lock:
            handler = self._get_handler(sub)
            handler.emit(record)
        return entry

    def read_entries(
        self,
        subsystem: str = "all",
        *,
        limit: int = 200,
        level: str | None = None,
    ) -> list[LogEntry]:
        """Read recent log entries for one subsystem or all subsystems sorted chronologically."""
        if limit <= 0:
            return []
        targets = (
            sorted(VALID_SUBSYSTEMS)
            if subsystem == "all"
            else [subsystem] if subsystem in VALID_SUBSYSTEMS else []
        )
        level_filter = level.upper() if level else None
        entries: list[LogEntry] = []

        with self._lock:
            for sub in targets:
                files = [self.logs_dir / f"{sub}.jsonl"]
                for idx in range(1, self.backup_count + 1):
                    backup = self.logs_dir / f"{sub}.jsonl.{idx}"
                    if backup.exists():
                        files.append(backup)
                for path in files:
                    if not path.exists():
                        continue
                    try:
                        with path.open("r", encoding="utf-8", errors="replace") as fh:
                            for line in fh:
                                line = line.strip()
                                if not line:
                                    continue
                                try:
                                    parsed = LogEntry.model_validate_json(line)
                                except Exception:
                                    continue
                                if level_filter and parsed.level != level_filter:
                                    continue
                                entries.append(parsed)
                    except OSError:
                        continue

        entries.sort(key=lambda e: e.timestamp)
        return entries[-limit:]

    def close(self) -> None:
        """Close open file handlers."""
        with self._lock:
            for handler in self._handlers.values():
                handler.close()
            self._handlers.clear()
