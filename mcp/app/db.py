# SPDX-License-Identifier: LicenseRef-B-Query-Source-Available-1.0
# Copyright (c) 2026 Shahril Kamaruzzaman
from __future__ import annotations

import datetime as dt
import decimal
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from app.config import Settings
from app.sql_guard import PolicyBlocked, blocked_from_sqlstate


@dataclass(frozen=True)
class QueryResult:







    columns: list[str]
    rows: list[dict[str, Any]]
    row_count: int
    truncated: bool
    duration_ms: int
    applied_limit: int

    def to_payload(self) -> dict[str, Any]:

        return {
            "status": "ok",
            "columns": self.columns,
            "rows": self.rows,
            "row_count": self.row_count,
            "truncated": self.truncated,
            "duration_ms": self.duration_ms,
        }


@dataclass(frozen=True)
class QueryError:


    code: str
    message: str
    hint: str
    detail: dict[str, Any] = field(default_factory=dict)

    def to_payload(self) -> dict[str, Any]:





        return {
            "status": "error",
            "error": {
                "code": self.code,
                "message": self.message,
                "hint": self.hint,
                "retryable": True,
                **self.detail,
            },
        }


def _jsonable(value: Any) -> Any:

    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, decimal.Decimal):

        return str(value)
    if isinstance(value, (dt.datetime, dt.date, dt.time)):
        return value.isoformat()
    if isinstance(value, dt.timedelta):
        return value.total_seconds()
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    return str(value)


def _build_conninfo(s: Settings, user: str, password: str, app_name: str) -> str:





    return (
        f"host={s.db_host} port={s.db_port} dbname={s.db_name} "
        f"user={user} password={password} "
        f"application_name={app_name}"
    )


class Database:










    def __init__(self, settings: Settings) -> None:

        self._settings = settings
        self._ro: AsyncConnectionPool | None = None
        self._app: AsyncConnectionPool | None = None

    async def open(self) -> None:





        self._ro = AsyncConnectionPool(
            conninfo=_build_conninfo(
                self._settings, self._settings.db_user, self._settings.db_password, "mcp-gateway/ro"
            ),
            min_size=self._settings.db_pool_min,
            max_size=self._settings.db_pool_max,
            open=False,
            timeout=5.0,



            check=AsyncConnectionPool.check_connection,
            kwargs={"row_factory": dict_row, "autocommit": True},
        )
        self._app = AsyncConnectionPool(
            conninfo=_build_conninfo(
                self._settings,
                self._settings.db_app_user,
                self._settings.db_app_password,
                "mcp-gateway/app",
            ),
            min_size=1,
            max_size=max(2, self._settings.db_pool_max // 2),
            open=False,
            timeout=5.0,
            check=AsyncConnectionPool.check_connection,
            kwargs={"row_factory": dict_row, "autocommit": True},
        )
        await self._ro.open(wait=True, timeout=15.0)
        await self._app.open(wait=True, timeout=15.0)

    async def close(self) -> None:

        for pool in (self._ro, self._app):
            if pool is not None:
                await pool.close()
        self._ro = None
        self._app = None

    async def ping(self) -> bool:





        try:
            for pool, probe in ((self._ro, "SELECT 1"), (self._app, "SELECT 1")):
                async with pool.connection() as conn:
                    async with conn.cursor() as cur:
                        await cur.execute(probe)
                        await cur.fetchone()
            return True
        except Exception:
            return False


    async def fetch(
        self,
        sql: str,
        *,
        max_rows: int,
        request_id: str | None = None,
        timeout_ms: int | None = None,
    ) -> QueryResult | QueryError:









        try:
            return await self._fetch_once(sql, max_rows=max_rows, request_id=request_id,
                                          timeout_ms=timeout_ms)
        except psycopg.OperationalError:
            log.warning(
                "retrying query after a connection-level failure",
                extra={"fields": {"request_id": request_id}},
            )
            return await self._fetch_once(sql, max_rows=max_rows, request_id=request_id,
                                          timeout_ms=timeout_ms)

    async def _fetch_once(
        self,
        sql: str,
        *,
        max_rows: int,
        request_id: str | None = None,
        timeout_ms: int | None = None,
    ) -> QueryResult | QueryError:

        assert self._ro is not None, "Database.open() was not called"
        timeout_ms = timeout_ms or self._settings.statement_timeout_ms
        started = time.perf_counter()

        try:
            async with self._ro.connection() as conn:
                async with conn.cursor() as cur:


                    await cur.execute(
                        "SELECT set_config('statement_timeout', %s, true),"
                        "       set_config('application_name', %s, true)",
                        (f"{timeout_ms}ms", f"mcp-gateway/{request_id or '-'}"),
                    )
                    await cur.execute(sql)
                    columns = [d.name for d in (cur.description or [])]
                    fetched = await cur.fetchmany(max_rows + 1)
        except psycopg.errors.QueryCanceled as exc:
            return QueryError(
                code="TIMEOUT",
                message="The query took too long and was cancelled.",
                hint=(
                    "Narrow it: add a date range, filter to a specific store or category, "
                    "or aggregate before joining."
                ),
                detail={"sqlstate": getattr(exc, "sqlstate", "57014")},
            )
        except psycopg.OperationalError as exc:



            raise
        except psycopg.Error as exc:
            return self._translate_error(exc)

        duration_ms = int((time.perf_counter() - started) * 1000)
        truncated = len(fetched) > max_rows
        rows = [_jsonable_row(r) for r in fetched[:max_rows]]
        return QueryResult(
            columns=columns,
            rows=rows,
            row_count=len(rows),
            truncated=truncated,
            duration_ms=duration_ms,
            applied_limit=max_rows,
        )

    async def explain(self, sql: str, request_id: str | None = None) -> dict[str, Any]:





        assert self._ro is not None, "Database.open() was not called"
        async with self._ro.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "SELECT set_config('application_name', %s, true)",
                    (f"mcp-gateway/{request_id or '-'}/explain",),
                )
                await cur.execute(f"EXPLAIN (FORMAT JSON, VERBOSE false) {sql}")
                row = await cur.fetchone()
        plan = (row or {}).get("QUERY PLAN") if isinstance(row, dict) else None
        return {"status": "ok", "plan": _jsonable(plan)}

    async def sample_values(
        self, table: str, column: str, limit: int = 20, request_id: str | None = None
    ) -> dict[str, Any]:


        assert self._ro is not None, "Database.open() was not called"
        async with self._ro.connection() as conn:
            async with conn.cursor() as cur:
                query = psycopg.sql.SQL(
                    "SELECT {col}::text AS value, count(*) AS n "
                    "FROM {tbl} GROUP BY 1 ORDER BY 2 DESC LIMIT {lim}"
                ).format(
                    col=psycopg.sql.Identifier(column),
                    tbl=psycopg.sql.Identifier(table),
                    lim=psycopg.sql.Literal(limit),
                )
                await cur.execute(query)
                rows = await cur.fetchall()
        return {
            "status": "ok",
            "table": table,
            "column": column,
            "values": [_jsonable_row(r) for r in rows],
        }


    async def execute(
        self,
        sql: str,
        params: Any = None,
        *,
        max_rows: int = 0,
    ) -> list[dict[str, Any]]:






        assert self._app is not None, "Database.open() was not called"
        try:
            return await self._execute_once(sql, params, max_rows=max_rows)
        except psycopg.OperationalError:


            log.warning("retrying operational query after a connection-level failure")
            return await self._execute_once(sql, params, max_rows=max_rows)

    async def _execute_once(
        self,
        sql: str,
        params: Any,
        *,
        max_rows: int,
    ) -> list[dict[str, Any]]:

        assert self._app is not None, "Database.open() was not called"
        async with self._app.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(sql, params)
                if cur.description is None or max_rows == 0:
                    return []
                return await cur.fetchmany(max_rows)

    @staticmethod
    def _translate_error(exc: psycopg.Error) -> QueryError | PolicyBlocked:







        sqlstate = getattr(exc, "sqlstate", None) or ""

        blocked = blocked_from_sqlstate(sqlstate)
        if blocked is not None:
            return blocked

        raw = (exc.diag.message_primary or str(exc)).strip()
        hint = (exc.diag.message_hint or "").strip()

        mapping = {
            "42601": ("SYNTAX_ERROR", "The query has a syntax error."),
            "42703": ("UNDEFINED_COLUMN", "A column in the query does not exist."),
            "42P01": ("UNDEFINED_TABLE", "A table in the query does not exist."),
            "42883": ("UNDEFINED_FUNCTION", "A function in the query does not exist."),
            "42804": ("TYPE_MISMATCH", "The query compares incompatible types."),
            "42702": ("AMBIGUOUS_COLUMN", "A column name is ambiguous across the joined tables."),
            "42803": ("GROUPING_ERROR", "A column must appear in GROUP BY or inside an aggregate."),
            "57012": ("INFRASTRUCTURE", "The database could not allocate resources."),
        }
        code, friendly = mapping.get(sqlstate, ("QUERY_ERROR", "The query failed."))

        return QueryError(
            code=code,
            message=friendly,
            hint=hint or raw,
            detail={"sqlstate": sqlstate, "db_message": raw},
        )


def _jsonable_row(row: dict[str, Any]) -> dict[str, Any]:

    return {str(k): _jsonable(v) for k, v in row.items()}
