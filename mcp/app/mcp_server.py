# SPDX-License-Identifier: LicenseRef-B-Query-Source-Available-1.0
# Copyright (c) 2026 Shahril Kamaruzzaman
from __future__ import annotations

import logging
import time
import uuid
from typing import Any

from fastmcp import FastMCP

from app.audit import AuditLog, RateLimiter
from app.config import Settings
from app.db import Database, QueryError, QueryResult
from app.metrics import QUERY_DURATION, QUERY_TOTAL, RATE_LIMITED, SQL_POLICY_BLOCKED, SQL_REJECTED
from app.schema_digest import SchemaDigest
from app.sql_guard import GuardError, GuardedSQL, PolicyBlocked, validate

log = logging.getLogger(__name__)

_INSTRUCTIONS = """\
Gateway to a read-only analytics database (Pagila, a DVD-rental dataset).

Rules enforced by this service, not by convention:
  * Only a single SELECT statement is executed. Any other statement is blocked, reported
    to the caller as `status: "blocked"`, and must NOT be retried or rewritten.
  * Results are capped. Use get_schema before writing SQL, and search_columns when you
    need a subset.
  * Errors come back as `status: "error"` with a code and hint. Those are repairable.
  * `status: "blocked"` is terminal. Never retry a blocked statement.
"""


def build_mcp(
    settings: Settings,
    db: Database,
    digest: SchemaDigest,
    limiter: RateLimiter,
    audit: AuditLog,
) -> FastMCP:









    mcp = FastMCP("pagila-analytics", instructions=_INSTRUCTIONS)


    @mcp.tool
    async def get_schema() -> str:




        return digest.text

    @mcp.tool
    async def search_columns(query: str, limit: int = 12) -> str:






        safe_limit = max(1, min(int(limit), 30))
        return digest.search(query, limit=safe_limit)


    @mcp.tool
    async def run_query(sql: str, max_rows: int = 500) -> dict[str, Any]:













        request_id = uuid.uuid4().hex

        cap = max(1, min(int(max_rows), settings.query_max_rows))


        verdict = validate(
            sql,
            default_limit=cap,
            hard_cap=settings.query_hard_row_cap,
            max_sql_chars=settings.query_max_sql_chars,
            max_depth=settings.query_max_depth,
        )

        if isinstance(verdict, PolicyBlocked):



            SQL_POLICY_BLOCKED.labels(statement_type=verdict.statement_type).inc()
            QUERY_TOTAL.labels(outcome="blocked").inc()
            await audit.write(
                "sql.policy_blocked",
                request_id=request_id,
                sql=sql,
                error_code=verdict.code,
                detail={"statement_type": verdict.statement_type},
            )
            log.warning(
                "sql policy blocked",
                extra={"fields": {
                    "request_id": request_id,
                    "code": verdict.code,
                    "statement_type": verdict.statement_type,
                }},
            )
            return {
                "status": "blocked",
                "code": "NON_SELECT_BLOCKED",
                "guard_code": verdict.code,
                "statement_type": verdict.statement_type,
                "policy": "read_only",
                "message": verdict.message,
                "remediation": verdict.remediation,
                "retryable": False,
            }

        if isinstance(verdict, GuardError):


            SQL_REJECTED.labels(code=verdict.code).inc()
            QUERY_TOTAL.labels(outcome="error").inc()
            await audit.write(
                "sql.rejected",
                request_id=request_id,
                sql=sql,
                error_code=verdict.code,
            )
            return {
                "status": "error",
                "error": {
                    "code": verdict.code,
                    "message": "The query was rejected before execution.",
                    "hint": verdict.hint,
                    "retryable": True,
                },
            }

        assert isinstance(verdict, GuardedSQL)


        decision = await limiter.check(f"mcp:{settings.mcp_bearer_token[:8]}", settings.rate_limit_per_min)
        if not decision.allowed:
            RATE_LIMITED.inc()
            QUERY_TOTAL.labels(outcome="ratelimited").inc()
            return {
                "status": "error",
                "error": {
                    "code": "RATE_LIMITED",
                    "message": "Too many queries. Wait and try again.",
                    "hint": f"Retry in about {decision.retry_after_seconds} seconds.",
                    "retryable": True,
                },
            }

        await audit.write(
            "sql.validated",
            request_id=request_id,
            sql=verdict.original_sql,
            detail={"applied_limit": verdict.applied_limit, "warnings": list(verdict.warnings)},
        )

        started = time.perf_counter()
        result = await db.fetch(
            verdict.sql,
            max_rows=verdict.applied_limit,
            request_id=request_id,
            timeout_ms=settings.statement_timeout_ms,
        )
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        QUERY_DURATION.observe(elapsed_ms)

        if isinstance(result, PolicyBlocked):

            SQL_POLICY_BLOCKED.labels(statement_type=result.statement_type).inc()
            QUERY_TOTAL.labels(outcome="blocked").inc()
            await audit.write(
                "sql.policy_blocked",
                request_id=request_id,
                sql=verdict.original_sql,
                error_code=result.code,
                detail={"layer": "database"},
            )
            return {
                "status": "blocked",
                "code": "NON_SELECT_BLOCKED",
                "guard_code": result.code,
                "statement_type": result.statement_type,
                "policy": "read_only",
                "message": result.message,
                "remediation": result.remediation,
                "retryable": False,
            }

        if isinstance(result, QueryError):
            QUERY_TOTAL.labels(outcome="error").inc()
            await audit.write(
                "query.error",
                request_id=request_id,
                sql=verdict.original_sql,
                error_code=result.code,
                duration_ms=result.duration_ms if hasattr(result, "duration_ms") else elapsed_ms,
                detail={"sqlstate": result.detail.get("sqlstate")},
            )
            return result.to_payload()

        assert isinstance(result, QueryResult)
        QUERY_TOTAL.labels(outcome="ok").inc()
        await audit.write(
            "query.ok",
            request_id=request_id,
            sql=verdict.original_sql,
            row_count=result.row_count,
            duration_ms=result.duration_ms,
        )
        return {
            "status": "ok",
            "request_id": request_id,
            "sql": verdict.original_sql,
            "columns": result.columns,
            "rows": result.rows,
            "row_count": result.row_count,
            "truncated": result.truncated or bool(verdict.warnings and "LIMIT_CLAMPED" in verdict.warnings),
            "duration_ms": result.duration_ms,
            "applied_limit": verdict.applied_limit,
            "warnings": list(verdict.warnings),
        }

    @mcp.tool
    async def explain_query(sql: str) -> dict[str, Any]:





        request_id = uuid.uuid4().hex
        verdict = validate(sql, default_limit=settings.query_max_rows, hard_cap=settings.query_hard_row_cap)

        if isinstance(verdict, PolicyBlocked):
            SQL_POLICY_BLOCKED.labels(statement_type=verdict.statement_type).inc()
            return {
                "status": "blocked",
                "code": "NON_SELECT_BLOCKED",
                "statement_type": verdict.statement_type,
                "policy": "read_only",
                "message": verdict.message,
                "remediation": verdict.remediation,
                "retryable": False,
            }
        if isinstance(verdict, GuardError):
            return {"status": "error", "error": {"code": verdict.code, "message": verdict.hint, "retryable": True}}

        assert isinstance(verdict, GuardedSQL)
        return await db.explain(verdict.sql, request_id=request_id)

    @mcp.tool
    async def sample_values(table: str, column: str, limit: int = 20) -> dict[str, Any]:






        table_name = (table or "").strip().lower()
        column_name = (column or "").strip().lower()

        if table_name not in digest.table_names:
            return {
                "status": "error",
                "error": {
                    "code": "UNDEFINED_TABLE",
                    "message": f"There is no table named {table_name!r}.",
                    "hint": "Call get_schema for the table list.",
                    "retryable": True,
                },
            }
        if not digest.has_column(table_name, column_name):
            return {
                "status": "error",
                "error": {
                    "code": "UNDEFINED_COLUMN",
                    "message": f"{table_name} has no column named {column_name!r}.",
                    "hint": f"Available columns: {', '.join(sorted(digest.column_names(table_name)))}",
                    "retryable": True,
                },
            }

        safe_limit = max(1, min(int(limit), 100))
        return await db.sample_values(table_name, column_name, limit=safe_limit)

    return mcp
