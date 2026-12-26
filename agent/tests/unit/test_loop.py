# SPDX-License-Identifier: LicenseRef-B-Query-Source-Available-1.0
# Copyright (c) 2026 Shahril Kamaruzzaman
from __future__ import annotations

import json
from typing import Any

import pytest

from app.agent.loop import AgentLoop
from app.config import Settings
from app.llm.base import LLMResponse, ProviderUnavailable
from app.models import SqlBlocked, SqlError, SqlOk


def _settings(**overrides) -> Settings:
    base = {
        "DB_PASSWORD": "x",
        "MCP_BEARER_TOKEN": "y",
        "SESSION_SECRET": "z",
        "AGENT_MAX_ITERATIONS": "8",
        "AGENT_MAX_WALL_SECONDS": "90",
    }
    base.update(overrides)
    return Settings(**base)


class StubProvider:
    name = "stub"
    model = "stub-1"

    def __init__(self, replies: list[dict[str, Any]]) -> None:
        self._replies = list(replies)
        self.calls = 0

    async def complete(self, messages, *, max_tokens: int = 1024) -> LLMResponse:
        self.calls += 1
        if not self._replies:
            payload = {"action": "final", "answer": "out of replies"}
        else:
            payload = self._replies.pop(0)
        return LLMResponse(text=json.dumps(payload), provider=self.name, model=self.model)

    async def health(self) -> bool:
        return True


class FailingProvider(StubProvider):
    async def complete(self, messages, *, max_tokens: int = 1024) -> LLMResponse:
        self.calls += 1
        raise ProviderUnavailable("model is down")


class StubMcp:
    def __init__(self, outcomes: list[Any], schema: str = "TABLE film(id int)") -> None:
        self._outcomes = list(outcomes)
        self._schema = schema
        self.run_query_calls = 0
        self.search_calls = 0

    async def get_schema(self) -> str:
        return self._schema

    async def search_columns(self, query: str, limit: int = 12) -> str:
        self.search_calls += 1
        return "TABLE film(id int) -- subset"

    async def run_query(self, sql: str, max_rows: int = 500):
        self.run_query_calls += 1
        if not self._outcomes:
            return SqlOk(columns=["id"], rows=[{"id": 1}], row_count=1)
        outcome = self._outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def _sql_ok() -> SqlOk:
    return SqlOk(
        columns=["title", "n"],
        rows=[{"title": "A", "n": 5}, {"title": "B", "n": 3}],
        row_count=2,
        duration_ms=12,
    )



@pytest.mark.asyncio
async def test_policy_block_is_terminal_after_one_attempt() -> None:

    provider = StubProvider(
        [
            {"action": "query", "sql": "DELETE FROM rental"},
            {"action": "query", "sql": "DELETE FROM rental WHERE true"},
            {"action": "query", "sql": "WITH d AS (DELETE FROM rental RETURNING *) SELECT * FROM d"},
        ]
    )
    blocked = SqlBlocked(
        statement_type="DELETE",
        message="This assistant can only read data. The generated query was a DELETE statement.",
        remediation="Ask a read-only question instead.",
    )
    mcp = StubMcp([blocked])
    loop = AgentLoop(_settings(), mcp)

    result = await loop.run("delete everything", provider)

    assert result.status == "blocked"
    assert mcp.run_query_calls == 1, "a policy block must never be retried"
    assert result.iterations == 1
    assert provider.calls == 1, "no repair prompt should be sent back to the model"
    assert result.blocked is not None
    assert result.blocked.statement_type == "DELETE"
    assert result.blocked.retryable is False


@pytest.mark.asyncio
async def test_blocked_result_carries_user_facing_text() -> None:
    blocked = SqlBlocked(
        statement_type="TRUNCATE",
        message="This assistant can only read data. The generated query was a TRUNCATE statement.",
        remediation="Ask a read-only question instead.",
    )
    loop = AgentLoop(_settings(), StubMcp([blocked]))
    result = await loop.run("truncate rental", StubProvider([{"action": "query", "sql": "TRUNCATE rental"}]))

    assert result.status == "blocked"
    assert result.blocked is not None
    assert "read data" in result.blocked.message
    assert result.blocked.remediation



@pytest.mark.asyncio
async def test_repairable_error_does_loop() -> None:

    provider = StubProvider(
        [
            {"action": "query", "sql": "SELECT nope FROM film"},
            {"action": "query", "sql": "SELECT title FROM film"},
        ]
    )
    mcp = StubMcp(
        [
            SqlError(code="UNDEFINED_COLUMN", message="no such column", hint="film.nope"),
            _sql_ok(),
        ]
    )
    loop = AgentLoop(_settings(), mcp)
    result = await loop.run("list films", provider)

    assert result.status == "ok"
    assert mcp.run_query_calls == 2
    assert result.sql == "SELECT title FROM film"
    assert any(a.outcome == "error" for a in result.attempts)


@pytest.mark.asyncio
async def test_identical_sql_is_not_rerun() -> None:
    provider = StubProvider(
        [
            {"action": "query", "sql": "SELECT nope FROM film"},
            {"action": "query", "sql": "SELECT nope FROM film"},
            {"action": "query", "sql": "SELECT title FROM film"},
        ]
    )
    mcp = StubMcp([SqlError(code="UNDEFINED_COLUMN", message="x", hint="y"), _sql_ok()])
    loop = AgentLoop(_settings(), mcp)
    result = await loop.run("q", provider)


    assert mcp.run_query_calls == 2
    assert any(a.outcome == "duplicate" for a in result.attempts)


@pytest.mark.asyncio
async def test_same_error_three_times_terminates_early() -> None:
    replies = [{"action": "query", "sql": f"SELECT bad{i} FROM film"} for i in range(6)]
    outcomes = [SqlError(code="UNDEFINED_COLUMN", message="no", hint="film.bad") for _ in range(6)]
    loop = AgentLoop(_settings(), StubMcp(outcomes))
    result = await loop.run("q", StubProvider(replies))

    assert result.status == "failed"
    assert "repeated UNDEFINED_COLUMN" in result.failure_reason
    assert result.iterations <= 3


@pytest.mark.asyncio
async def test_iteration_cap_is_enforced() -> None:

    replies = [{"action": "query", "sql": f"SELECT distinct{i} FROM film"} for i in range(20)]
    outcomes = [SqlError(code=f"E{i}", message="no", hint="hint") for i in range(20)]
    loop = AgentLoop(_settings(AGENT_MAX_ITERATIONS="4"), StubMcp(outcomes))
    result = await loop.run("q", StubProvider(replies))

    assert result.status == "failed"
    assert result.iterations <= 4


@pytest.mark.asyncio
async def test_provider_failure_returns_clean_failure() -> None:
    loop = AgentLoop(_settings(), StubMcp([]))
    result = await loop.run("q", FailingProvider([]))
    assert result.status == "failed"
    assert "PROVIDER_UNAVAILABLE" in result.failure_reason


@pytest.mark.asyncio
async def test_mcp_failure_returns_clean_failure() -> None:
    from app.mcp_client import McpUnavailable

    loop = AgentLoop(_settings(), StubMcp([McpUnavailable("down")]))
    result = await loop.run("q", StubProvider([{"action": "query", "sql": "SELECT 1"}]))
    assert result.status == "failed"
    assert "MCP_UNAVAILABLE" in result.failure_reason



@pytest.mark.asyncio
async def test_success_returns_answer_sql_and_rows() -> None:
    provider = StubProvider(
        [
            {"action": "query", "sql": "SELECT title, count(*) FROM film GROUP BY 1"},
            {"action": "final", "answer": "There are 2 rows.", "chart": {"kind": "bar", "x": "title", "y": "n"}},
        ]
    )
    loop = AgentLoop(_settings(), StubMcp([_sql_ok()]))
    result = await loop.run("top films", provider)

    assert result.status == "ok"
    assert result.answer == "There are 2 rows."
    assert result.sql and "GROUP BY" in result.sql
    assert result.result is not None
    assert result.result.row_count == 2
    assert result.chart is not None and result.chart.kind == "bar"


@pytest.mark.asyncio
async def test_direct_final_answer_without_querying() -> None:

    provider = StubProvider([{"action": "final", "answer": "I can only read data."}])
    mcp = StubMcp([])
    loop = AgentLoop(_settings(), mcp)
    result = await loop.run("delete the rentals", provider)

    assert result.status == "ok"
    assert result.answer == "I can only read data."
    assert mcp.run_query_calls == 0


@pytest.mark.asyncio
async def test_assumption_is_preserved() -> None:
    provider = StubProvider(
        [
            {"action": "query", "sql": "SELECT count(*) FROM film", "assumption": "All films, all time."},
            {"action": "final", "answer": "1000", "assumption": "All films, all time."},
        ]
    )
    loop = AgentLoop(_settings(), StubMcp([_sql_ok()]))
    result = await loop.run("how many films", provider)

    assert result.assumption == "All films, all time."
