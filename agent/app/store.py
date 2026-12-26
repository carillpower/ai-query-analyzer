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

from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from app.config import Settings

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class QuotaDecision:


    allowed: bool
    used: int
    limit: int
    retry_after_seconds: int


class Store:







    def __init__(self, settings: Settings, pool: AsyncConnectionPool) -> None:

        self._settings = settings
        self._pool = pool


    async def audit(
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

        sql_hash = hashlib.sha256(sql.encode()).digest() if sql else None
        try:
            async with self._pool.connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        INSERT INTO app.audit_log
                            (request_id, user_id, provider, event, sql, sql_hash,
                             error_code, row_count, duration_ms, detail)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        """,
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
                            json.dumps(detail) if detail else None,
                        ),
                    )
        except Exception as exc:

            log.error(
                "audit write failed",
                extra={"fields": {"event": event, "error": str(exc), "request_id": request_id}},
            )


    async def check_minute_rate(self, bucket: str, limit: int) -> QuotaDecision:

        if limit <= 0:
            return QuotaDecision(True, 0, 0, 0)
        now = dt.datetime.now(dt.timezone.utc)
        window = now.replace(second=0, microsecond=0)
        rows = await self._increment(f"rl:{bucket}:{limit}", window)
        hits = int(rows[0]["hits"]) if rows else 1
        retry = int((window + dt.timedelta(minutes=1) - now).total_seconds()) + 1
        return QuotaDecision(hits <= limit, hits, limit, max(1, retry))

    async def check_daily_quota(self, email: str, limit: int) -> QuotaDecision:






        if limit <= 0:
            return QuotaDecision(True, 0, 0, 0)
        now = dt.datetime.now(dt.timezone.utc)
        window = now.replace(hour=0, minute=0, second=0, microsecond=0)
        rows = await self._increment(f"quota:{email.lower()}:{limit}", window)
        used = int(rows[0]["hits"]) if rows else 1
        retry = int((window + dt.timedelta(days=1) - now).total_seconds()) + 1
        return QuotaDecision(used <= limit, used, limit, max(1, retry))

    async def _increment(self, key: str, window: dt.datetime) -> list[dict[str, Any]]:





        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    INSERT INTO app.rate_counter (bucket_key, window_start, hits)
                    VALUES (%s, %s, 1)
                    ON CONFLICT (bucket_key, window_start)
                    DO UPDATE SET hits = app.rate_counter.hits + 1
                    RETURNING hits
                    """,
                    (key, window),
                )
                return await cur.fetchall()


    async def save_dashboard(
        self,
        *,
        user_id: uuid.UUID | None,
        request_id: str,
        question: str,
        html: str,
        ttl_hours: int = 24,
    ) -> str:






        expires = dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=ttl_hours)
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    INSERT INTO app.dashboard (user_id, request_id, question, html, expires_at)
                    VALUES (%s, %s, %s, %s, %s)
                    RETURNING id
                    """,
                    (str(user_id) if user_id else None, request_id, question, html, expires),
                )
                row = await cur.fetchone()
        return str(row["id"])

    async def get_dashboard(self, dashboard_id: str, user_id: uuid.UUID) -> str | None:

        try:
            key = str(uuid.UUID(dashboard_id))
        except (ValueError, AttributeError):
            return None
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    SELECT html FROM app.dashboard
                     WHERE id = %s
                       AND user_id = %s
                       AND expires_at > now()
                    """,
                    (key, str(user_id)),
                )
                row = await cur.fetchone()
        return str(row["html"]) if row else None

    async def prune(self) -> None:

        try:
            async with self._pool.connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute("DELETE FROM app.dashboard WHERE expires_at < now()")
                    await cur.execute(
                        "DELETE FROM app.auth_magic_link WHERE expires_at < now() - interval '1 day'"
                    )
                    await cur.execute(
                        "DELETE FROM app.rate_counter WHERE window_start < now() - interval '2 days'"
                    )
        except Exception as exc:
            log.warning("prune failed", extra={"fields": {"error": str(exc)}})


def make_pool(settings: Settings) -> AsyncConnectionPool:





    return AsyncConnectionPool(
        conninfo=(
            f"host={settings.db_host} port={settings.db_port} dbname={settings.db_name} "
            f"user={settings.db_user} password={settings.db_password} "
            f"application_name=pagila-agent"
        ),
        min_size=settings.db_pool_min,
        max_size=settings.db_pool_max,
        open=False,
        timeout=5.0,



        check=AsyncConnectionPool.check_connection,
        kwargs={"row_factory": dict_row, "autocommit": True},
    )
