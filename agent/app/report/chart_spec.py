# SPDX-License-Identifier: LicenseRef-B-Query-Source-Available-1.0
# Copyright (c) 2026 Shahril Kamaruzzaman
from __future__ import annotations

import logging
from typing import Any

from app.models import ChartSpec, SqlOk

log = logging.getLogger(__name__)

_MAX_CATEGORIES = 24
_MAX_PIE_SLICES = 8


def column_types(result: SqlOk) -> dict[str, str]:






    types: dict[str, str] = {}
    for column in result.columns:
        kinds = set()
        for row in result.rows[:50]:
            kinds.add(_classify(row.get(column)))
        if "number" in kinds:
            types[column] = "number"
        elif "date" in kinds:
            types[column] = "date"
        else:
            types[column] = "string"
    return types


def _classify(value: Any) -> str:







    if value is None:
        return "null"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        text = value.strip()

        if len(text) >= 10 and text[4] == "-" and text[7] == "-" and text[:4].isdigit():
            return "date"
        try:
            float(text)
            return "number"
        except ValueError:
            return "string"
    return "string"


def validate_chart(spec: ChartSpec | None, result: SqlOk) -> ChartSpec | None:

    if spec is None or spec.kind == "none":
        return None
    if result.row_count == 0:
        return None
    if result.row_count < 2 and spec.kind in ("line", "scatter"):

        log.info("suppressing chart: single data point implies a trend that is not there")
        return None

    types = column_types(result)
    numeric = [c for c, t in types.items() if t == "number"]
    dates = [c for c, t in types.items() if t == "date"]
    strings = [c for c, t in types.items() if t == "string"]

    x, y = spec.x, spec.y

    def pick(preferred: list[str], exclude: list[str]) -> str | None:





        for candidate in preferred:
            if candidate in types and candidate not in exclude:
                return candidate
        return None

    if spec.kind == "line":
        x = x if x in dates else pick(dates, []) or pick(strings, [])
        y = y if y in numeric else pick(numeric, [x] if x else [])
        if not x or not y:
            return None

    elif spec.kind == "bar":
        y = y if y in numeric else pick(numeric, [])


        x = x if (x in types and x != y) else (
            pick(strings, [y] if y else []) or pick(dates, [y] if y else [])
        )
        if not x or not y:
            return None

        if result.row_count > _MAX_CATEGORIES:
            log.info("bar chart has many categories; renderer trims to top N")

    elif spec.kind == "pie":
        label = x if x and x in types else (pick(strings, []) or pick(dates, []))
        value = y if y in numeric else pick(numeric, [label] if label else [])
        if not label or not value:
            return None
        if result.row_count > _MAX_PIE_SLICES:

            return ChartSpec(kind="bar", x=label, y=value, title=spec.title)
        x, y = label, value

    elif spec.kind == "scatter":
        x = x if x in numeric else pick(numeric, [])
        y = y if y in numeric and y != x else pick(numeric, [x] if x else [])
        if not x or not y:
            return None

    else:
        return None

    return ChartSpec(kind=spec.kind, x=x, y=y, series=spec.series, title=spec.title or "")
