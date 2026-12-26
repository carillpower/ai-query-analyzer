# SPDX-License-Identifier: LicenseRef-B-Query-Source-Available-1.0
# Copyright (c) 2026 Shahril Kamaruzzaman
from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import uuid
from dataclasses import dataclass
from typing import Any

from app.db import Database

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class RateDecision:


    allowed: bool
    remaining: int
    retry_after_seconds: int


class RateLimiter:






    def __init__(self, db: Database) -> None:

        self._db = db

    async def check(self, bucket: str, limit_per_minute: int) -> RateDecision:





        if limit_per_minute <= 0:
            return RateDecision(allowed=True, remaining=10**9, retry_after_seconds=0)

        now = dt.datetime.now(dt.timezone.utc)
        window = now.replace(second=0, microsecond=0)
        key = f"{bucket}:{limit_per_minute}"



        sql = """
            INSERT INTO app.rate_counter (bucket_key, window_start, hits)
            VALUES (%s, %s, 1)
            ON CONFLICT (bucket_key, window_start)
            DO UPDATE SET hits = app.rate_counter.hits + 1
            RETURNING hits
        """
        rows = await self._db.execute(sql, (key, window), max_rows=1)
        hits = int(rows[0]["hits"]) if rows else 0

        remaining = max(0, limit_per_minute - hits)
        retry_after = int((window + dt.timedelta(minutes=1) - now).total_seconds()) + 1
        return RateDecision(
            allowed=hits <= limit_per_minute,
            remaining=remaining,
            retry_after_seconds=max(1, retry_after),
        )

    async def prune(self, older_than_hours: int = 24) -> None:





        cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=older_than_hours)
        await self._db.execute("DELETE FROM app.rate_counter WHERE window_start < %s", (cutoff,))


class AuditLog:






    def __init__(self, db: Database) -> None:

        self._db = db

    async def write(
        self,
        event: str,
        *,
        request_id: str | None = None,
        user_id: uuid.UUID | None = None,
        provider: str | None = None,
        sql: str | None = None,
        error_code: str | None = None,
        row_count: int | None = None,
        duration_ms: int | None = None,
        detail: dict[str, Any] | None = None,
    ) -> None:







        statement = """
            INSERT INTO app.audit_log
                (request_id, user_id, provider, event, sql, sql_hash,
                 error_code, row_count, duration_ms, detail)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """
        sql_hash = hashlib.sha256(sql.encode()).digest() if sql else None
        payload = json.dumps(detail) if detail else None

        try:
            await self._db.execute(
                statement,
                (
                    request_id,
                    str(user_id) if user_id else None,
                    provider,
                    event,
                    sql,
                    sql_hash,
                    error_code,
                    row_count,
                    duration_ms,
                    payload,
                ),
            )
        except Exception as exc:

            log.error(
                "audit write failed",
                extra={"fields": {"event": event, "error": str(exc), "request_id": request_id}},
            )
