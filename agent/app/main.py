# SPDX-License-Identifier: LicenseRef-B-Query-Source-Available-1.0
# Copyright (c) 2026 Shahril Kamaruzzaman
from __future__ import annotations

import contextlib
import json
import logging
import time
import uuid
from typing import Any

from fastapi import Depends, FastAPI, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from psycopg_pool import AsyncConnectionPool

from app.agent.loop import AgentLoop
from app.auth.access import AccessConfigError, AccessControl
from app.auth.email import EmailError, EmailSender
from app.auth.magic_link import MagicLinkStore, build_link
from app.auth.session import COOKIE_NAME, SessionStore, SessionUser
from app.config import Settings, get_settings
from app.llm.base import ProviderUnavailable
from app.llm.factory import ProviderFactory
from app.logging_config import configure_logging
from app.mcp_client import McpClient, McpUnavailable
from app.models import AskRequest, AskResponse
from app.report.builder import DOWNLOAD_CSP, ReportBuilder
from app.report.chart_spec import validate_chart
from app.store import Store, make_pool

log = logging.getLogger(__name__)
app_name = 'B-Query'

def create_app(settings: Settings | None = None) -> FastAPI:









    settings = settings or get_settings()
    configure_logging("agent", settings.log_level)

    pool: AsyncConnectionPool = make_pool(settings)
    store = Store(settings, pool)
    links = MagicLinkStore(settings, pool)
    sessions = SessionStore(settings, pool)
    mailer = EmailSender(settings)
    providers = ProviderFactory(settings)
    mcp = McpClient(settings)
    loop = AgentLoop(settings, mcp)
    reports = ReportBuilder()



    access = AccessControl(
        settings.access_config_path,
        fail_mode=settings.access_fail_mode,
        reload_seconds=settings.access_reload_seconds,
    )
    access.load_or_fail()

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):






        await pool.open(wait=True, timeout=15.0)
        try:
            await mcp.open()
        except McpUnavailable as exc:


            log.error("MCP unavailable at startup", extra={"fields": {"error": str(exc)}})
        await providers.probe_all()
        await store.audit("agent.start", detail={"env": settings.env})
        try:
            yield
        finally:
            await mcp.close()
            await pool.close()

    app = FastAPI(title=app_name, lifespan=lifespan, docs_url=None, redoc_url=None)


    async def current_user(request: Request) -> SessionUser | None:






        sid = request.cookies.get(COOKIE_NAME)
        if not sid:
            return None
        user = await sessions.lookup(sid)
        if user is None:
            return None


        if not access.is_allowed(user.email):
            log.warning(
                "session for non-allowed address rejected",
                extra={"fields": {"email": user.email}},
            )
            return None
        return user


    @app.get("/healthz")
    async def healthz() -> JSONResponse:





        return JSONResponse({"status": "ok", "service": "agent", "env": settings.env})

    @app.get("/readyz")
    async def readyz() -> JSONResponse:





        db_ok = True
        try:
            async with pool.connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute("SELECT 1")
        except Exception:
            db_ok = False
        mcp_ok = await mcp.healthy()
        ready = db_ok and mcp_ok
        return JSONResponse(
            {"status": "ready" if ready else "not_ready", "database": db_ok, "mcp": mcp_ok},
            status_code=200 if ready else 503,
        )

    @app.get("/metrics")
    async def metrics() -> Response:

        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    @app.get("/api/providers")
    async def provider_status() -> JSONResponse:





        statuses = await providers.probe_all()
        return JSONResponse(
            {
                "providers": [
                    {"name": s.name, "available": s.available, "reason": s.reason}
                    for s in statuses
                ],
                "email": mailer.enabled,
                "rag": settings.rag_enabled,
            }
        )


    @app.get("/", response_class=HTMLResponse)
    async def index(request: Request) -> Response:

        if await current_user(request) is not None:
            return RedirectResponse("/app", status_code=303)
        return RedirectResponse("/auth/login", status_code=303)

    @app.get("/auth/login", response_class=HTMLResponse)
    async def login_form(request: Request) -> Response:

        return HTMLResponse(_page(_LOGIN_HTML, {"error": ""}))

    @app.post("/auth/login")
    async def login_submit(request: Request, email: str = Form(default="")) -> Response:






        address = (email or "").strip().lower()
        request_id = uuid.uuid4().hex



        allowed = access.is_allowed(address)
        if allowed:
            try:
                issue = await links.issue(address, request_ip=_client_ip(request))
                if issue.token:
                    link = build_link(settings.public_base_url, issue.token)
                    await mailer.send_magic_link(address, link)
                await store.audit(
                    "auth.login.issued",
                    request_id=request_id,
                    detail={"email": address, "email_sent": mailer.enabled},
                )
            except EmailError as exc:

                await store.audit(
                    "auth.login.denied",
                    request_id=request_id,
                    error_code="SMTP_AUTH_FAILED",
                    detail={"email": address, "reason": str(exc)[:500]},
                )
                log.error("smtp failure", extra={"fields": {"error": str(exc)}})
        else:
            await store.audit(
                "auth.login.denied",
                request_id=request_id,
                detail={"email": address, "reason": "not_allowlisted"},
            )

        return HTMLResponse(
            _page(_LOGIN_SENT_HTML, {"email_sent": mailer.enabled}), status_code=202
        )

    @app.get("/auth/verify")
    async def verify(request: Request, t: str = "") -> Response:






        result = await links.consume(t)
        if not result.ok:
            await store.audit(
                "auth.verify.fail",
                error_code=result.reason.upper(),
            )
            return HTMLResponse(
                _page(_VERIFY_FAIL_HTML, {"reason": result.reason}), status_code=410
            )


        if not result.email or not access.is_allowed(result.email):
            await store.audit(
                "auth.verify.fail",
                error_code="ACCESS_DENIED",
                detail={"email": result.email},
            )
            return HTMLResponse(
                _page(_VERIFY_FAIL_HTML, {"reason": "access_denied"}), status_code=403
            )

        sid, _expires = await sessions.create(
            result.user_id or "", user_agent=request.headers.get("user-agent")
        )
        await store.audit(
            "auth.verify.ok",
            user_id=uuid.UUID(result.user_id) if result.user_id else None,
            detail={"email": result.email},
        )

        response = RedirectResponse("/app", status_code=303)
        response.set_cookie(value=sid, **sessions.cookie_settings())
        return response

    @app.post("/auth/logout")
    async def logout(request: Request) -> Response:





        sid = request.cookies.get(COOKIE_NAME)
        if sid:
            await sessions.revoke(sid)
        response = RedirectResponse("/auth/login", status_code=303)
        response.delete_cookie(COOKIE_NAME, path="/")
        return response


    @app.get("/app", response_class=HTMLResponse)
    async def app_page(request: Request) -> Response:






        user = await current_user(request)
        if user is None:
            return RedirectResponse("/auth/login", status_code=303)
        statuses = await providers.probe_all()
        providers_payload = [
            {"name": s.name, "available": s.available, "reason": s.reason} for s in statuses
        ]
        return HTMLResponse(
            _page(
                _APP_HTML,
                {
                    "email": _escape(user.email),


                    "providers_json": json.dumps(providers_payload).replace("<", "\\u003c"),
                },
            )
        )


    @app.post("/ask")
    async def ask(request: Request, payload: AskRequest) -> Response:











        user = await current_user(request)
        if user is None:
            return JSONResponse({"error": "authentication required"}, status_code=401)

        request_id = uuid.uuid4().hex
        started = time.perf_counter()

        limit = await store.check_minute_rate(f"ask:{user.email}", settings.rate_limit_ask_per_min)
        if not limit.allowed:
            return JSONResponse(
                {"error": "rate limited", "retry_after": limit.retry_after_seconds},
                status_code=429,
                headers={"Retry-After": str(limit.retry_after_seconds)},
            )

        quota = await store.check_daily_quota(user.email, access.quota_for(user.email))
        if not quota.allowed:
            return JSONResponse(
                {"error": "daily quota exhausted", "used": quota.used, "limit": quota.limit},
                status_code=429,
            )

        try:
            provider = providers.get(payload.provider)
        except ProviderUnavailable as exc:
            return JSONResponse(
                {
                    "status": "failed",
                    "error": "PROVIDER_UNAVAILABLE",
                    "message": f"{payload.provider} is not available: {exc}",
                    "hint": "Pick the other model, or ask the operator to configure it.",
                },
                status_code=503,
            )

        await store.audit(
            "ask.start",
            request_id=request_id,
            user_id=user.user_id,
            provider=payload.provider,
            detail={"question": payload.question[:500]},
        )

        try:
            outcome = await loop.run(payload.question, provider, request_id=request_id)
        except McpUnavailable as exc:
            await store.audit(
                "ask.failed", request_id=request_id, error_code="MCP_UNAVAILABLE",
                user_id=user.user_id,
            )
            return JSONResponse(
                {
                    "status": "failed",
                    "error": "MCP_UNAVAILABLE",
                    "message": "The analytics engine is unreachable. Nothing was changed.",
                    "hint": str(exc)[:200],
                },
                status_code=503,
            )

        duration_ms = int((time.perf_counter() - started) * 1000)


        if outcome.status == "blocked" and outcome.blocked is not None:


            await store.audit(
                "ask.blocked",
                request_id=request_id,
                user_id=user.user_id,
                provider=payload.provider,
                sql=outcome.sql,
                error_code=outcome.blocked.code,
                duration_ms=duration_ms,
                detail={"statement_type": outcome.blocked.statement_type},
            )
            body = AskResponse(
                request_id=request_id,
                question=payload.question,
                status="blocked",
                provider=payload.provider,
                answer=outcome.blocked.message,
                blocked=outcome.blocked,
                attempts=[a.as_dict() for a in outcome.attempts],
                iterations=outcome.iterations,
                duration_ms=duration_ms,
            )


            return JSONResponse(body.model_dump())


        if outcome.status != "ok":


            await store.audit(
                "ask.failed",
                request_id=request_id,
                user_id=user.user_id,
                provider=payload.provider,
                error_code=outcome.failure_reason.split(":")[0] or "FAILED",
                duration_ms=duration_ms,
            )
            body = AskResponse(
                request_id=request_id,
                question=payload.question,
                status="failed",
                provider=payload.provider,
                answer=_failure_message(outcome.failure_reason),
                attempts=[a.as_dict() for a in outcome.attempts],
                iterations=outcome.iterations,
                duration_ms=duration_ms,
            )
            return JSONResponse(body.model_dump())




        chart = validate_chart(outcome.chart, outcome.result) if outcome.result else None
        dashboard_url = None
        if outcome.result is not None:
            html = reports.render(
                question=payload.question,
                answer=outcome.answer,
                sql=outcome.sql,
                result=outcome.result,
                chart=chart,
                provider=payload.provider,
                request_id=request_id,
                assumption=outcome.assumption,
            )
            dashboard_id = await store.save_dashboard(
                user_id=user.user_id,
                request_id=request_id,
                question=payload.question,
                html=html,
            )
            dashboard_url = f"/dashboards/{dashboard_id}.html"

        await store.audit(
            "ask.ok",
            request_id=request_id,
            user_id=user.user_id,
            provider=payload.provider,
            sql=outcome.sql,
            row_count=outcome.result.row_count if outcome.result else 0,
            duration_ms=duration_ms,
        )

        body = AskResponse(
            request_id=request_id,
            question=payload.question,
            status="ok",
            provider=payload.provider,
            answer=outcome.answer,
            assumption=outcome.assumption,
            sql=outcome.sql,
            result=outcome.result,
            chart=chart,
            attempts=[a.as_dict() for a in outcome.attempts],
            iterations=outcome.iterations,
            duration_ms=duration_ms,
            dashboard_url=dashboard_url,
        )
        return JSONResponse(body.model_dump())

    @app.get("/dashboards/{dashboard_id}.html")
    async def download_dashboard(request: Request, dashboard_id: str) -> Response:







        user = await current_user(request)
        if user is None:
            return JSONResponse({"error": "authentication required"}, status_code=401)

        html = await store.get_dashboard(dashboard_id, user.user_id)
        if html is None:
            return JSONResponse({"error": "not found"}, status_code=404)

        filename = f"{app_name}-dashboard-{dashboard_id[:8]}.html"
        return Response(
            content=html,
            media_type="text/html; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',


                "Content-Security-Policy": DOWNLOAD_CSP,
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
            },
        )

    return app


def _client_ip(request: Request) -> str | None:





    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else None


def _failure_message(reason: str) -> str:






    if reason.startswith("PROVIDER_UNAVAILABLE"):
        return (
            "The selected model could not be reached. Try the other model — if both fail, "
            "the platform's model access needs attention."
        )
    if reason.startswith("MCP_UNAVAILABLE"):
        return "The analytics engine is unreachable, so no query was run."
    return (
        "I could not produce a correct query within the allowed attempts. "
        "The attempts are listed so you can see what was tried — narrowing the question "
        "usually helps."
    )


def _page(template: str, values: dict[str, Any]) -> str:





    out = template
    for key, value in values.items():
        out = out.replace("{{" + key + "}}", str(value))
    return out


def _escape(text: str) -> str:

    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&#x27;")
    )


_LOGIN_HTML = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Sign in · """+app_name+"""</title>
<style>
 body{margin:0;min-height:100vh;display:grid;place-items:center;background:#0f1218;
      color:#e6e9ef;font:15px/1.55 ui-sans-serif,system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
 .card{width:100%;max-width:400px;padding:32px;background:#161b24;border:1px solid #242b38;border-radius:12px}
 h1{margin:0 0 6px;font-size:19px;font-weight:600}
 p.sub{margin:0 0 22px;color:#8b95a7;font-size:13px}
 label{display:block;font-size:12px;text-transform:uppercase;letter-spacing:.07em;color:#8b95a7;margin-bottom:8px}
 input{width:100%;padding:11px 13px;border-radius:8px;border:1px solid #2c3444;background:#0f1319;
       color:#e6e9ef;font-size:14px}
 input:focus{outline:none;border-color:#6ea8fe}
 button{margin-top:18px;width:100%;padding:11px;border:0;border-radius:8px;background:#6ea8fe;
        color:#0b1220;font-weight:600;font-size:14px;cursor:pointer}
 button:hover{background:#8ab8ff}
 .note{margin-top:18px;font-size:12px;color:#6b7688}
</style></head><body>
<form class="card" method="post" action="/auth/login">
  <h1>"""+app_name+"""</h1>
  <p class="sub">Ask questions about the rental data in plain English.</p>
  <label for="email">Work email</label>
  <input id="email" name="email" type="email" required autocomplete="email"
         placeholder="you@example.com" autofocus>
  <button type="submit">Send sign-in link</button>
  <p class="note">Access is limited to approved addresses. If you should have access,
  contact the operator.</p>
</form></body></html>"""

_LOGIN_SENT_HTML = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Check your email · """+app_name+"""</title>
<style>
 body{margin:0;min-height:100vh;display:grid;place-items:center;background:#0f1218;
      color:#e6e9ef;font:15px/1.6 ui-sans-serif,system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
 .card{width:100%;max-width:440px;padding:32px;background:#161b24;border:1px solid #242b38;border-radius:12px}
 h1{margin:0 0 10px;font-size:19px;font-weight:600}
 p{margin:0 0 12px;color:#aab4c5;font-size:14px}
 .hint{margin-top:18px;padding:12px 14px;border-left:3px solid #f0b429;background:rgba(240,180,41,.07);
       font-size:12.5px;color:#d9dfea;border-radius:0 6px 6px 0}
 code{background:#0b0e13;padding:2px 6px;border-radius:4px;font-size:12px}
 a{color:#6ea8fe}
</style></head><body>
<div class="card">
  <h1>Check your email</h1>
  <p>If that address has access, a single-use sign-in link is on its way. It expires in
  10 minutes.</p>
  <p>Nothing arrived? Check spam, or ask the operator to confirm your address is on the
  access list.</p>
  <div class="hint">The response is identical for every address on purpose — this page
  never reveals who has access.</div>
  <p style="margin-top:18px"><a href="/auth/login">Try a different address</a></p>
</div></body></html>"""

_VERIFY_FAIL_HTML = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Link not valid · """+app_name+"""</title>
<style>
 body{margin:0;min-height:100vh;display:grid;place-items:center;background:#0f1218;
      color:#e6e9ef;font:15px/1.6 ui-sans-serif,system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
 .card{width:100%;max-width:440px;padding:32px;background:#161b24;border:1px solid #242b38;border-radius:12px}
 h1{margin:0 0 10px;font-size:19px;font-weight:600;color:#f0b429}
 p{margin:0 0 12px;color:#aab4c5;font-size:14px}
 a{color:#6ea8fe}
</style></head><body>
<div class="card">
  <h1>That link cannot be used</h1>
  <p>Sign-in links are single use and expire after 10 minutes. This one was already used,
  has expired, or your access has changed.</p>
  <p><a href="/auth/login">Request a new link</a></p>
</div></body></html>"""

_APP_HTML = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>"""+app_name+"""</title>
<style>
 :root{--bg:#0f1218;--panel:#161b24;--line:#242b38;--fg:#e6e9ef;--muted:#8b95a7;
       --accent:#6ea8fe;--warn:#f0b429;--bad:#f2777a}
 *{box-sizing:border-box}
 body{margin:0;background:var(--bg);color:var(--fg);
      font:15px/1.6 ui-sans-serif,system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
 header{display:flex;justify-content:space-between;align-items:center;padding:16px 28px;
        border-bottom:1px solid var(--line);background:#12161e}
 .brand{font-weight:600}
 .who{color:var(--muted);font-size:13px}
 main{max-width:900px;margin:0 auto;padding:32px 24px 80px}
 h1{font-size:22px;margin:0 0 6px;font-weight:600}
 p.lede{color:var(--muted);margin:0 0 24px;font-size:14px}
 textarea{width:100%;min-height:110px;padding:14px;border-radius:10px;border:1px solid #2c3444;
          background:#0f1319;color:var(--fg);font-size:15px;font-family:inherit;resize:vertical}
 textarea:focus{outline:none;border-color:var(--accent)}
 .row{display:flex;gap:16px;align-items:center;flex-wrap:wrap;margin-top:14px}
 .providers{display:flex;gap:18px;align-items:center;font-size:13.5px}
 .providers label{display:flex;gap:7px;align-items:center;cursor:pointer}
 .providers label.off{color:#5d6675;cursor:not-allowed}
 button{padding:11px 22px;border:0;border-radius:8px;background:var(--accent);color:#0b1220;
        font-weight:600;font-size:14px;cursor:pointer}
 button:disabled{background:#2b3444;color:#66707f;cursor:not-allowed}
 .panel{background:var(--panel);border:1px solid var(--line);border-radius:10px;
        padding:20px;margin-top:22px}
 .blocked{border-left:4px solid var(--warn);background:rgba(240,180,41,.08)}
 .blocked h2{color:var(--warn);margin:0 0 8px;font-size:14px;text-transform:uppercase;letter-spacing:.07em}
 .failed{border-left:4px solid var(--bad);background:rgba(242,119,122,.08)}
 .failed h2{color:var(--bad);margin:0 0 8px;font-size:14px;text-transform:uppercase;letter-spacing:.07em}
 .answer{white-space:pre-wrap;font-size:15.5px}
 .assumption{border-left:3px solid var(--warn);padding:9px 0 9px 14px;margin:14px 0;
             background:rgba(240,180,41,.07);font-size:14px}
 pre{background:#0b0e13;border:1px solid var(--line);border-radius:8px;padding:14px;
     overflow:auto;font-size:12.5px;color:#b9c4d6;
     font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace}
 table{width:100%;border-collapse:collapse;font-size:13px}
 th,td{text-align:left;padding:7px 10px;border-bottom:1px solid var(--line);
       white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:280px}
 th{color:var(--muted);font-weight:600}
 .scroll{max-height:360px;overflow:auto;border:1px solid var(--line);border-radius:8px;margin-top:12px}
 .meta{color:var(--muted);font-size:12px;margin-top:10px}
 .dl{display:inline-block;margin-top:12px;color:var(--accent);font-size:13.5px}
 .hidden{display:none}
 #status{color:var(--muted);font-size:13px;margin-top:14px}
 .spinner{display:inline-block;width:12px;height:12px;border:2px solid #2c3444;
          border-top-color:var(--accent);border-radius:50%;animation:spin .8s linear infinite;
          margin-right:8px;vertical-align:-1px}
 @keyframes spin{to{transform:rotate(360deg)}}
</style></head><body>
<header>
  <div class="brand">"""+app_name+"""</div>
  <div class="who">{{email}}</div>
</header>
<main>
  <h1>Ask a question about the rental data</h1>
  <p class="lede">Read-only. Every query is validated and executed against the analytics
  database; results can be downloaded as an interactive dashboard.</p>

  <textarea id="q" placeholder="e.g. Which 10 films were rented the most, and how much revenue did each generate?"></textarea>

  <div class="row">
    <div class="providers" id="providers"></div>
    <button id="go">Ask</button>
  </div>
  <div id="status"></div>

  <div id="out"></div>
</main>

<script>
"use strict";
var PROVIDERS = {{providers_json}};

function renderProviders() {
  var host = document.getElementById("providers");
  host.textContent = "";
  PROVIDERS.forEach(function (p, index) {
    var label = document.createElement("label");
    if (!p.available) { label.className = "off"; }
    var input = document.createElement("input");
    input.type = "radio";
    input.name = "provider";
    input.value = p.name;
    input.disabled = !p.available;
    if (p.available && !host.querySelector("input:checked")) { input.checked = true; }
    label.appendChild(input);
    label.appendChild(document.createTextNode(
      p.name === "bedrock" ? "AWS Bedrock" : "DeepSeek"
    ));
    if (!p.available) {
      var why = document.createElement("span");
      why.style.color = "#5d6675";
      why.textContent = " — " + p.reason;
      label.appendChild(why);
    }
    host.appendChild(label);
  });
}

function el(tag, cls, text) {
  var node = document.createElement(tag);
  if (cls) { node.className = cls; }
  if (text !== undefined && text !== null) { node.textContent = String(text); }
  return node;
}

function renderTable(columns, rows) {
  var wrap = el("div", "scroll");
  var table = el("table");
  var thead = el("thead");
  var tr = el("tr");
  columns.forEach(function (c) { tr.appendChild(el("th", null, c)); });
  thead.appendChild(tr);
  table.appendChild(thead);
  var tbody = el("tbody");
  rows.forEach(function (row) {
    var r = el("tr");
    columns.forEach(function (c) {
      var v = row[c];
      r.appendChild(el("td", null, v === null || v === undefined ? "—" : v));
    });
    tbody.appendChild(r);
  });
  table.appendChild(tbody);
  wrap.appendChild(table);
  return wrap;
}

function showBlocked(data) {
  var out = document.getElementById("out");
  out.textContent = "";
  var panel = el("div", "panel blocked");
  panel.appendChild(el("h2", null, "Read-only system"));
  panel.appendChild(el("div", "answer", data.blocked.message));
  var rem = el("div", "meta");
  rem.appendChild(el("b", null, "What you can do: "));
  rem.appendChild(document.createTextNode(data.blocked.remediation));
  panel.appendChild(rem);
  var type = el("div", "meta", "Blocked statement type: " + data.blocked.statement_type);
  panel.appendChild(type);
  out.appendChild(panel);
}

function showFailed(data) {
  var out = document.getElementById("out");
  out.textContent = "";
  var panel = el("div", "panel failed");
  panel.appendChild(el("h2", null, "Could not answer"));
  panel.appendChild(el("div", "answer", data.answer || ""));
  if (data.attempts && data.attempts.length) {
    panel.appendChild(el("div", "meta", "Attempts: " + data.attempts.length));
    var pre = el("pre");
    pre.textContent = data.attempts.map(function (a) {
      return "#" + a.iteration + " " + a.outcome + (a.code ? " (" + a.code + ")" : "") +
             "\\n" + a.sql;
    }).join("\\n\\n");
    panel.appendChild(pre);
  }
  out.appendChild(panel);
}

function showOk(data) {
  var out = document.getElementById("out");
  out.textContent = "";

  var panel = el("div", "panel");
  panel.appendChild(el("div", "answer", data.answer || ""));
  if (data.assumption) {
    var a = el("div", "assumption");
    a.appendChild(el("b", null, "Assumption: "));
    a.appendChild(document.createTextNode(data.assumption));
    panel.appendChild(a);
  }
  var meta = el("div", "meta",
    (data.result ? data.result.row_count : 0) + " row(s) · " +
    data.duration_ms + " ms · " + data.iterations + " iteration(s) · " + data.provider);
  panel.appendChild(meta);

  if (data.dashboard_url) {
    var link = el("a", "dl", "Download interactive dashboard");
    link.href = data.dashboard_url;
    panel.appendChild(link);
  }
  out.appendChild(panel);

  if (data.result && data.result.columns.length) {
    var tablePanel = el("div", "panel");
    tablePanel.appendChild(el("h2", null, "Result"));
    tablePanel.appendChild(renderTable(data.result.columns, data.result.rows));
    if (data.result.truncated) {
      tablePanel.appendChild(el("div", "meta", "Results truncated."));
    }
    out.appendChild(tablePanel);
  }

  if (data.sql) {
    var sqlPanel = el("div", "panel");
    sqlPanel.appendChild(el("h2", null, "SQL executed"));
    var pre = el("pre");
    pre.textContent = data.sql;
    sqlPanel.appendChild(pre);
    out.appendChild(sqlPanel);
  }
}

async function ask() {
  var question = document.getElementById("q").value.trim();
  var button = document.getElementById("go");
  var status = document.getElementById("status");
  if (question.length < 2) { status.textContent = "Type a question first."; return; }

  var chosen = document.querySelector("input[name=provider]:checked");
  if (!chosen) { status.textContent = "No model is available right now."; return; }

  button.disabled = true;
  status.textContent = "";
  var spin = el("span", "spinner");
  status.appendChild(spin);
  status.appendChild(document.createTextNode("Working — planning, querying, checking…"));

  try {
    var response = await fetch("/ask", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question: question, provider: chosen.value })
    });
    var data = await response.json();
    if (response.status === 429) {
      status.textContent = "Rate limited: " + (data.error || "too many requests") +
        (data.retry_after ? " (retry in " + data.retry_after + "s)" : "");
      return;
    }
    if (!response.ok) {
      status.textContent = data.message || data.error || ("Request failed (" + response.status + ")");
      return;
    }
    status.textContent = "";
    if (data.status === "blocked") { showBlocked(data); }
    else if (data.status === "failed") { showFailed(data); }
    else { showOk(data); }
  } catch (err) {
    status.textContent = "Network error: " + err.message;
  } finally {
    button.disabled = false;
  }
}

document.getElementById("go").addEventListener("click", ask);
document.getElementById("q").addEventListener("keydown", function (event) {
  if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) { ask(); }
});
renderProviders();
</script>
</body></html>"""


app = create_app()
