# SPDX-License-Identifier: LicenseRef-B-Query-Source-Available-1.0
# Copyright (c) 2026 Shahril Kamaruzzaman
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

Provider = Literal["deepseek", "bedrock"]


class AskRequest(BaseModel):






    question: str = Field(min_length=2, max_length=2000)
    provider: Provider = "deepseek"


class SqlBlocked(BaseModel):


    status: Literal["blocked"] = "blocked"
    code: str = "NON_SELECT_BLOCKED"
    statement_type: str = "WRITE"
    policy: str = "read_only"
    message: str
    remediation: str
    retryable: bool = False


class SqlError(BaseModel):


    status: Literal["error"] = "error"
    code: str
    message: str
    hint: str = ""
    retryable: bool = True


class SqlOk(BaseModel):






    status: Literal["ok"] = "ok"
    columns: list[str] = Field(default_factory=list)
    rows: list[dict[str, Any]] = Field(default_factory=list)
    row_count: int = 0
    truncated: bool = False
    duration_ms: int = 0
    applied_limit: int = 0
    warnings: list[str] = Field(default_factory=list)


class ChartSpec(BaseModel):


    kind: Literal["line", "bar", "pie", "scatter", "none"] = "none"
    x: str | None = None
    y: str | None = None
    series: str | None = None
    title: str = ""


class AskResponse(BaseModel):







    request_id: str
    question: str
    status: Literal["ok", "blocked", "failed"]
    provider: Provider
    answer: str = ""
    assumption: str | None = None
    sql: str | None = None
    result: SqlOk | None = None
    chart: ChartSpec | None = None
    blocked: SqlBlocked | None = None
    attempts: list[dict[str, Any]] = Field(default_factory=list)
    iterations: int = 0
    duration_ms: int = 0
    dashboard_url: str | None = None


class SessionUser(BaseModel):


    user_id: str
    email: str
