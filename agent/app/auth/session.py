# SPDX-License-Identifier: LicenseRef-B-Query-Source-Available-1.0
# Copyright (c) 2026 Shahril Kamaruzzaman
from __future__ import annotations

import datetime as dt
import logging
import uuid
from dataclasses import dataclass

from psycopg_pool import AsyncConnectionPool

from app.auth.magic_link import new_session_id, session_key
from app.config import Settings

log = logging.getLogger(__name__)

COOKIE_NAME = "pgagent_session"


@dataclass(frozen=True)
class SessionUser:


    user_id: uuid.UUID
    email: str


class SessionStore:






    def __init__(self, settings: Settings, pool: AsyncConnectionPool) -> None:

        self._settings = settings
        self._pool = pool

    async def create(self, user_id: str, *, user_agent: str | None = None) -> tuple[str, dt.datetime]:





        sid = new_session_id()
        expires = dt.datetime.now(dt.timezone.utc) + dt.timedelta(
            hours=self._settings.session_ttl_hours
        )
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    INSERT INTO app.auth_session (sid, user_id, expires_at, user_agent)
                    VALUES (%s, %s, %s, %s)
                    """,
                    (
                        session_key(sid),
                        user_id,
                        expires,
                        (user_agent or "")[:400] or None,
                    ),
                )
        return sid, expires

    async def lookup(self, sid: str) -> SessionUser | None:






        if not sid or len(sid) > 256:
            return None
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    SELECT s.user_id, u.email
                      FROM app.auth_session s
                      JOIN app.app_user u ON u.user_id = s.user_id
                     WHERE s.sid = %s
                       AND s.revoked_at IS NULL
                       AND s.expires_at > now()
                    """,
                    (session_key(sid),),
                )
                row = await cur.fetchone()
                if row is None:
                    return None

                await cur.execute(
                    "UPDATE app.auth_session SET last_seen_at = now() WHERE sid = %s",
                    (session_key(sid),),
                )
        return SessionUser(user_id=row["user_id"], email=str(row["email"]))

    async def revoke(self, sid: str) -> None:

        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "UPDATE app.auth_session SET revoked_at = now() WHERE sid = %s",
                    (session_key(sid),),
                )

    def cookie_settings(self) -> dict[str, object]:





        return {
            "key": COOKIE_NAME,
            "httponly": True,

            "samesite": "lax",
            "secure": self._settings.cookie_secure,
            "max_age": self._settings.session_ttl_hours * 3600,
            "path": "/",
        }
