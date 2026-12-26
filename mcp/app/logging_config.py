# SPDX-License-Identifier: LicenseRef-B-Query-Source-Available-1.0
# Copyright (c) 2026 Shahril Kamaruzzaman
from __future__ import annotations

import json
import logging
import os
import re
import sys
from typing import Any


_SECRET_KEY_RE = re.compile(
    r"(pass(word)?|secret|token|api[_-]?key|authorization|bearer|credential|dsn)",
    re.IGNORECASE,
)


_INLINE_PATTERNS = (
    re.compile(r"(?i)\b(password|passwd|secret|token|api[_-]?key)\s*[=:]\s*\S+"),
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-]+"),
    re.compile(r"(?i)\bpostgres(ql)?://[^\s\"']+"),
)

REDACTED = "***REDACTED***"


def redact_text(value: str) -> str:






    out = value
    for pat in _INLINE_PATTERNS:
        out = pat.sub(lambda m: m.group(0).split("=")[0].split(":")[0] + "=" + REDACTED
                      if ("=" in m.group(0) or ":" in m.group(0)) else REDACTED, out)
    return out


def _redact_mapping(data: dict[str, Any]) -> dict[str, Any]:





    clean: dict[str, Any] = {}
    for key, value in data.items():
        if _SECRET_KEY_RE.search(str(key)):
            clean[key] = REDACTED
        elif isinstance(value, str):
            clean[key] = redact_text(value)
        elif isinstance(value, dict):
            clean[key] = _redact_mapping(value)
        else:
            clean[key] = value
    return clean


class JsonFormatter(logging.Formatter):





    def __init__(self, service: str) -> None:

        super().__init__()
        self.service = service

    def format(self, record: logging.LogRecord) -> str:

        payload: dict[str, Any] = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "service": self.service,
            "logger": record.name,
            "msg": redact_text(record.getMessage()),
        }


        extra_fields = getattr(record, "fields", None)
        if isinstance(extra_fields, dict):
            payload.update(_redact_mapping(extra_fields))

        if record.exc_info:
            payload["exc"] = redact_text(self.formatException(record.exc_info))

        return json.dumps(payload, separators=(",", ":"), default=str)


def configure_logging(service: str, level: str | None = None) -> None:






    root = logging.getLogger()
    root.handlers.clear()
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter(service))
    root.addHandler(handler)
    root.setLevel((level or os.getenv("LOG_LEVEL", "INFO")).upper())


    for noisy in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        lg = logging.getLogger(noisy)
        lg.handlers.clear()
        lg.propagate = True
