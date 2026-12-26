# SPDX-License-Identifier: LicenseRef-B-Query-Source-Available-1.0
# Copyright (c) 2026 Shahril Kamaruzzaman
from __future__ import annotations

from prometheus_client import Counter, Histogram

QUERY_TOTAL = Counter(
    "mcp_query_total",
    "Queries handled, by outcome.",
    labelnames=("outcome",),
)

SQL_REJECTED = Counter(
    "mcp_sql_rejected_total",
    "SQL refused by the guard, by code.",
    labelnames=("code",),
)




SQL_POLICY_BLOCKED = Counter(
    "mcp_sql_policy_blocked_total",
    "Non-SELECT statements refused, by statement class.",
    labelnames=("statement_type",),
)

QUERY_DURATION = Histogram(
    "mcp_query_duration_ms",
    "Query execution time in milliseconds.",
    buckets=(5, 10, 25, 50, 100, 250, 500, 1000, 2500, 5000, 15000),
)

RATE_LIMITED = Counter(
    "mcp_rate_limited_total",
    "Requests rejected by the rate limiter.",
)
