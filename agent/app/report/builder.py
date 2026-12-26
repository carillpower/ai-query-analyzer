# SPDX-License-Identifier: LicenseRef-B-Query-Source-Available-1.0
# Copyright (c) 2026 Shahril Kamaruzzaman
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup

from app.models import ChartSpec, SqlOk

_TEMPLATE_DIR = Path(__file__).with_name("templates")
_PLOTLY = Path(__file__).resolve().parents[1] / "static" / "vendor" / "plotly.min.js"



DOWNLOAD_CSP = (
    "default-src 'none'; "
    "script-src 'unsafe-inline'; "
    "style-src 'unsafe-inline'; "
    "img-src data:; "
    "font-src data:; "
    "base-uri 'none'; "
    "form-action 'none'"
)


class ReportBuilder:






    def __init__(self) -> None:

        self._env = Environment(
            loader=FileSystemLoader(str(_TEMPLATE_DIR)),
            autoescape=select_autoescape(enabled_extensions=("html", "j2"), default=True),
            trim_blocks=True,
            lstrip_blocks=True,
        )
        self._plotly: str | None = None

    def _plotly_source(self) -> str:





        if self._plotly is None:
            try:
                self._plotly = _PLOTLY.read_text(encoding="utf-8")
            except OSError:
                self._plotly = ""
        return self._plotly

    def render(
        self,
        *,
        question: str,
        answer: str,
        sql: str | None,
        result: SqlOk | None,
        chart: ChartSpec | None,
        provider: str,
        request_id: str,
        assumption: str | None = None,
    ) -> str:







        template = self._env.get_template("dashboard.html.j2")



        payload: dict[str, Any] = {
            "columns": result.columns if result else [],
            "rows": result.rows if result else [],
            "chart": chart.model_dump() if chart else None,
        }










        safe_json = json.dumps(payload, default=str).replace("<", "\\u003c")

        return template.render(
            question=question,
            answer=answer,
            sql=sql,
            assumption=assumption,
            columns=payload["columns"],
            rows=payload["rows"],
            row_count=result.row_count if result else 0,
            truncated=result.truncated if result else False,
            duration_ms=result.duration_ms if result else 0,
            chart=payload["chart"],
            data_json=Markup(safe_json),
            provider=provider,
            request_id=request_id,
            plotly_js=Markup(self._plotly_source()),
        )
