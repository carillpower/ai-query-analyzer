# SPDX-License-Identifier: LicenseRef-B-Query-Source-Available-1.0
# Copyright (c) 2026 Shahril Kamaruzzaman
from __future__ import annotations

import datetime as dt
import hashlib
import ipaddress
import logging
import secrets
import uuid
from dataclasses import dataclass

import psycopg
from psycopg_pool import AsyncConnectionPool

from app.config import Settings

log = logging.getLogger(__name__)

_TOKEN_BYTES = 32


@dataclass(frozen=True)
class IssueResult:


    issued: bool
    token: str | None = None
    expires_at: dt.datetime | None = None


@dataclass(frozen=True)
class VerifyResult:






    ok: bool
    reason: str = ""
    email: str | None = None
    user_id: str | None = None


def _hash_token(token: str) -> bytes:





    return hashlib.sha256(token.encode()).digest()


def new_token() -> str:

    return secrets.token_urlsafe(_TOKEN_BYTES)


class MagicLinkStore:


    def __init__(self, settings: Settings, pool: AsyncConnectionPool) -> None:

        self._settings = settings
        self._pool = pool

    async def issue(
        self, email: str, *, request_ip: str | None = None
    ) -> IssueResult:





        token = new_token()
        expires = dt.datetime.now(dt.timezone.utc) + dt.timedelta(
            minutes=self._settings.magic_link_ttl_minutes
        )
        ip_value = _safe_ip(request_ip)

        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    INSERT INTO app.auth_magic_link (email, token_hash, expires_at, requested_ip)
                    VALUES (%s, %s, %s, %s)
                    """,
                    (email.lower(), _hash_token(token), expires, ip_value),
                )
        return IssueResult(issued=True, token=token, expires_at=expires)

    async def consume(self, token: str) -> VerifyResult:

        if not token or len(token) > 256:
            return VerifyResult(ok=False, reason="malformed")

        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:

                await cur.execute(
                    """
                    UPDATE app.auth_magic_link
                       SET used_at = now()
                     WHERE token_hash = %s
                       AND used_at IS NULL
                       AND expires_at > now()
                    RETURNING email
                    """,
                    (_hash_token(token),),
                )
                row = await cur.fetchone()
                if row is None:
                    return VerifyResult(ok=False, reason="invalid_or_expired")

                email = str(row["email"]).lower()

                await cur.execute(
                    """
                    INSERT INTO app.app_user (email, last_login_at)
                    VALUES (%s, now())
                    ON CONFLICT (lower(email)) DO UPDATE
                        SET last_login_at = now()
                    RETURNING user_id
                    """,
                    (email,),
                )
                user_row = await cur.fetchone()
                if user_row is None:


                    await cur.execute(
                        "SELECT user_id FROM app.app_user WHERE lower(email) = %s",
                        (email,),
                    )
                    user_row = await cur.fetchone()
                if user_row is None:
                    return VerifyResult(ok=False, reason="user_upsert_failed")

                return VerifyResult(
                    ok=True, email=email, user_id=str(user_row["user_id"])
                )

    async def purge_expired(self, older_than_hours: int = 24) -> None:






        cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=older_than_hours)
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "DELETE FROM app.auth_magic_link WHERE expires_at < %s", (cutoff,)
                )


def _safe_ip(value: str | None) -> str | None:

    if not value:
        return None
    try:
        return str(ipaddress.ip_address(value.strip()))
    except ValueError:
        return None


def build_link(base_url: str, token: str) -> str:






    base = base_url.rstrip("/")
    return f"{base}/auth/verify?t={token}"


def new_session_id() -> str:

    return secrets.token_urlsafe(32)


def session_key(sid: str) -> bytes:

    return hashlib.sha256(sid.encode()).digest()


def uuid_or_none(value: str | None) -> uuid.UUID | None:





    try:
        return uuid.UUID(value) if value else None
    except (ValueError, AttributeError):
        return None


def is_unique_violation(exc: Exception) -> bool:





    return isinstance(exc, psycopg.errors.UniqueViolation)
