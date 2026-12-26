# SPDX-License-Identifier: LicenseRef-B-Query-Source-Available-1.0
# Copyright (c) 2026 Shahril Kamaruzzaman
from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any

from app.agent import prompts
from app.config import Settings
from app.llm.base import LLMProvider, ProviderUnavailable, extract_json
from app.mcp_client import McpClient, McpUnavailable
from app.models import ChartSpec, SqlBlocked, SqlError, SqlOk

log = logging.getLogger(__name__)



_MAX_SAME_ERROR = 3
_PROGRESS_STOP = 2


@dataclass
class Attempt:







    iteration: int
    sql: str
    outcome: str
    code: str = ""
    detail: str = ""
    row_count: int = 0

    def as_dict(self) -> dict[str, Any]:

        return {
            "iteration": self.iteration,
            "sql": self.sql,
            "outcome": self.outcome,
            "code": self.code,
            "detail": self.detail,
            "row_count": self.row_count,
        }


@dataclass
class LoopResult:







    status: str
    answer: str = ""
    assumption: str | None = None
    sql: str | None = None
    result: SqlOk | None = None
    chart: ChartSpec | None = None
    blocked: SqlBlocked | None = None
    attempts: list[Attempt] = field(default_factory=list)
    iterations: int = 0
    failure_reason: str = ""


def _normalise(sql: str) -> str:

    return re.sub(r"\s+", " ", (sql or "").strip().lower())


def _hash(sql: str) -> str:





    return hashlib.sha256(_normalise(sql).encode()).hexdigest()


def _summarise(result: SqlOk, max_rows: int = 12) -> str:





    lines = [f"columns: {', '.join(result.columns)}", f"rows: {result.row_count}"]
    if result.truncated:
        lines.append("truncated: yes (more rows exist)")
    for row in result.rows[:max_rows]:
        lines.append(json.dumps(row, default=str))
    if len(result.rows) > max_rows:
        lines.append(f"... {len(result.rows) - max_rows} more rows")
    return "\n".join(lines)


class AgentLoop:






    def __init__(self, settings: Settings, mcp: McpClient) -> None:

        self._settings = settings
        self._mcp = mcp

    async def run(
        self, question: str, provider: LLMProvider, *, request_id: str = "-"
    ) -> LoopResult:



















        started = time.perf_counter()
        attempts: list[Attempt] = []
        seen: set[str] = set()
        same_code_streak: dict[str, int] = {}
        last: SqlOk | None = None
        last_sql: str | None = None
        assumption: str | None = None

        messages: list[dict[str, str]] = [
            {"role": "system", "content": prompts.system_prompt()},
        ]
        try:
            schema = await self._mcp.get_schema()
        except McpUnavailable as exc:
            return LoopResult(status="failed", failure_reason=f"MCP_UNAVAILABLE: {exc}")

        messages.append({"role": "user", "content": prompts.ground_message(schema)})
        messages.append({"role": "user", "content": f"Question: {question}"})

        iteration = 0
        while iteration < self._settings.max_iterations:
            if time.perf_counter() - started > self._settings.max_wall_seconds:
                return LoopResult(
                    status="failed",
                    attempts=attempts,
                    iterations=iteration,
                    failure_reason="BUDGET_EXHAUSTED: wall clock",
                )
            iteration += 1

            try:
                response = await provider.complete(messages, max_tokens=1400)
            except ProviderUnavailable as exc:
                return LoopResult(
                    status="failed",
                    attempts=attempts,
                    iterations=iteration,
                    failure_reason=f"PROVIDER_UNAVAILABLE: {exc}",
                )

            payload = extract_json(response.text) or {}
            action = str(payload.get("action", "query")).lower()
            if payload.get("assumption"):
                assumption = str(payload["assumption"])



            if action == "final" and last is None:
                return LoopResult(
                    status="ok",
                    answer=str(payload.get("answer", "")),
                    assumption=assumption,
                    attempts=attempts,
                    iterations=iteration,
                )

            if action == "final" and last is not None:
                return LoopResult(
                    status="ok",
                    answer=str(payload.get("answer", "")),
                    assumption=assumption,
                    sql=last_sql,
                    result=last,
                    chart=_chart_from(payload.get("chart")),
                    attempts=attempts,
                    iterations=iteration,
                )

            sql = str(payload.get("sql") or "").strip()
            if not sql:
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            "That reply had no SQL and no final answer. Return the JSON object "
                            "with either a `sql` or an `answer`."
                        ),
                    }
                )
                continue

            fingerprint = _hash(sql)
            if fingerprint in seen:
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            "You already ran that exact query. Change the approach — for example "
                            "different joins, a different grain, or a different filter."
                        ),
                    }
                )
                attempts.append(Attempt(iteration, sql, "duplicate", "DUPLICATE_SQL"))
                seen_count = same_code_streak.get("DUPLICATE_SQL", 0) + 1
                same_code_streak["DUPLICATE_SQL"] = seen_count
                if seen_count >= _PROGRESS_STOP:
                    return LoopResult(
                        status="failed",
                        attempts=attempts,
                        iterations=iteration,
                        failure_reason="BUDGET_EXHAUSTED: repeated identical SQL",
                    )
                continue
            seen.add(fingerprint)

            try:
                outcome = await self._mcp.run_query(sql, max_rows=200)
            except McpUnavailable as exc:
                return LoopResult(
                    status="failed",
                    attempts=attempts,
                    iterations=iteration,
                    failure_reason=f"MCP_UNAVAILABLE: {exc}",
                )


            if isinstance(outcome, SqlBlocked):
                attempts.append(
                    Attempt(iteration, sql, "blocked", outcome.code, outcome.statement_type)
                )
                log.warning(
                    "policy block terminal",
                    extra={"fields": {
                        "request_id": request_id,
                        "statement_type": outcome.statement_type,
                        "iteration": iteration,
                    }},
                )

                return LoopResult(
                    status="blocked",
                    blocked=outcome,
                    sql=sql,
                    attempts=attempts,
                    iterations=iteration,
                )


            if isinstance(outcome, SqlError):
                attempts.append(Attempt(iteration, sql, "error", outcome.code, outcome.hint))
                streak = same_code_streak.get(outcome.code, 0) + 1
                same_code_streak[outcome.code] = streak



                slice_text = None
                if iteration >= 2:
                    try:
                        slice_text = await self._mcp.search_columns(
                            f"{question} {outcome.code} {outcome.hint}"
                        )
                    except McpUnavailable:
                        slice_text = None

                messages.append({"role": "assistant", "content": response.text})
                messages.append(
                    {
                        "role": "user",
                        "content": prompts.repair_message(
                            sql, outcome.code, outcome.hint, slice_text
                        ),
                    }
                )

                if streak >= _MAX_SAME_ERROR:
                    return LoopResult(
                        status="failed",
                        attempts=attempts,
                        iterations=iteration,
                        failure_reason=f"BUDGET_EXHAUSTED: repeated {outcome.code}",
                    )
                continue


            assert isinstance(outcome, SqlOk)
            last, last_sql = outcome, sql
            attempts.append(Attempt(iteration, sql, "ok", row_count=outcome.row_count))

            messages.append({"role": "assistant", "content": response.text})
            messages.append(
                {
                    "role": "user",
                    "content": prompts.present_message(question, sql, _summarise(outcome)),
                }
            )
            iteration += 1

            if iteration > self._settings.max_iterations:
                break

            try:
                final = await provider.complete(messages, max_tokens=900)
            except ProviderUnavailable as exc:
                return LoopResult(
                    status="failed",
                    attempts=attempts,
                    iterations=iteration,
                    failure_reason=f"PROVIDER_UNAVAILABLE: {exc}",
                )

            final_payload = extract_json(final.text) or {}
            return LoopResult(
                status="ok",
                answer=str(final_payload.get("answer") or final.text.strip()),
                assumption=str(final_payload.get("assumption") or assumption)
                if (final_payload.get("assumption") or assumption)
                else None,
                sql=last_sql,
                result=last,
                chart=_chart_from(final_payload.get("chart")),
                attempts=attempts,
                iterations=iteration,
            )

        return LoopResult(
            status="failed",
            attempts=attempts,
            iterations=iteration,
            failure_reason="BUDGET_EXHAUSTED: iteration cap",
        )


def _chart_from(raw: Any) -> ChartSpec | None:






    if not isinstance(raw, dict):
        return None
    try:
        spec = ChartSpec(**raw)
    except Exception:
        return None
    return spec if spec.kind != "none" else None
