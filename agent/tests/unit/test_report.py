# SPDX-License-Identifier: LicenseRef-B-Query-Source-Available-1.0
# Copyright (c) 2026 Shahril Kamaruzzaman
from __future__ import annotations

import pytest

from app.models import ChartSpec, SqlOk
from app.report.builder import DOWNLOAD_CSP, ReportBuilder
from app.report.chart_spec import column_types, validate_chart


def _result(columns, rows) -> SqlOk:
    return SqlOk(columns=columns, rows=rows, row_count=len(rows), duration_ms=1)


MONTHLY = _result(
    ["month", "revenue"],
    [{"month": "2005-05-01", "revenue": "100.00"}, {"month": "2005-06-01", "revenue": "150.00"}],
)


def test_column_types_infers_dates_and_numbers() -> None:
    types = column_types(MONTHLY)
    assert types["month"] == "date"
    assert types["revenue"] == "number"


def test_line_chart_requires_a_time_axis() -> None:
    spec = validate_chart(ChartSpec(kind="line"), MONTHLY)
    assert spec is not None
    assert spec.x == "month"
    assert spec.y == "revenue"


def test_single_point_suppresses_trend_charts() -> None:

    single = _result(["month", "revenue"], [{"month": "2005-05-01", "revenue": "100"}])
    assert validate_chart(ChartSpec(kind="line"), single) is None


def test_empty_result_suppresses_every_chart() -> None:
    empty = _result(["a", "b"], [])
    assert validate_chart(ChartSpec(kind="bar"), empty) is None


def test_pie_with_many_slices_downgrades_to_bar() -> None:
    rows = [{"category": f"c{i}", "n": i} for i in range(20)]
    result = _result(["category", "n"], rows)
    spec = validate_chart(ChartSpec(kind="pie"), result)
    assert spec is not None
    assert spec.kind == "bar"


def test_unknown_columns_fall_back_to_real_ones() -> None:





    spec = validate_chart(ChartSpec(kind="bar", x="nope", y="alsonope"), MONTHLY)
    assert spec is not None
    assert spec.x in ("month", "revenue")
    assert spec.y in ("month", "revenue")
    assert spec.x != spec.y


def test_scatter_needs_two_numeric_axes() -> None:
    result = _result(["a", "b", "label"], [{"a": "1", "b": "2", "label": "x"}, {"a": "3", "b": "4", "label": "y"}])
    spec = validate_chart(ChartSpec(kind="scatter"), result)
    assert spec is not None
    assert {spec.x, spec.y} == {"a", "b"}



EVIL = "</script><img src=x onerror=alert(1)>"


@pytest.fixture(scope="module")
def rendered_html() -> str:





    builder = ReportBuilder()
    return builder.render(
        question=EVIL,
        answer=EVIL,
        sql="SELECT 1",
        result=_result(["name"], [{"name": EVIL}]),
        chart=None,
        provider="deepseek",
        request_id="req1",
    )


def test_script_breakout_is_neutralised(rendered_html: str) -> None:





    assert "</script><img" not in rendered_html
    assert "\\u003c" in rendered_html


def test_question_and_answer_are_html_escaped(rendered_html: str) -> None:

    found_raw = "<img src=x" in rendered_html
    assert not found_raw, "raw markup leaked into the document body"
    assert "&lt;img" in rendered_html


def test_no_remote_resources_are_referenced(rendered_html: str) -> None:






    has_external_script = "<script src=" in rendered_html
    has_stylesheet_link = "<link " in rendered_html
    assert not has_external_script, "dashboard loads an external script"
    assert not has_stylesheet_link, "dashboard loads an external stylesheet"


def test_plotly_is_inlined(rendered_html: str) -> None:
    assert "Plotly" in rendered_html
    assert len(rendered_html) > 1_000_000


def test_csp_is_restrictive() -> None:
    assert "default-src 'none'" in DOWNLOAD_CSP
    assert "http" not in DOWNLOAD_CSP


def test_no_inline_event_handlers_from_data(rendered_html: str) -> None:






    live_tag = "<img src=x onerror" in rendered_html
    assert not live_tag, "data produced a live event handler"
    assert "&lt;img" in rendered_html
