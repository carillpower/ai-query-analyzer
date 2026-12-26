# SPDX-License-Identifier: LicenseRef-B-Query-Source-Available-1.0
# Copyright (c) 2026 Shahril Kamaruzzaman
from __future__ import annotations

import contextlib
import hmac
import logging
from typing import Any

from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse, Response
from starlette.routing import Mount, Route

from app.audit import AuditLog, RateLimiter
from app.config import Settings, get_settings
from app.db import Database
from app.logging_config import configure_logging
from app.mcp_server import build_mcp
from app.schema_digest import SchemaDigest

log = logging.getLogger(__name__)

_PUBLIC_PATHS = ("/healthz", "/readyz", "/metrics")


class BearerAuthMiddleware:







    def __init__(self, app: Any, token: str) -> None:

        self.app = app
        self._token = token.encode()

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:





        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        if path in _PUBLIC_PATHS or not path.startswith("/mcp"):
            await self.app(scope, receive, send)
            return

        headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
        presented = headers.get("authorization", "")
        supplied = presented[7:].strip() if presented.lower().startswith("bearer ") else ""

        if not supplied or not hmac.compare_digest(supplied.encode(), self._token):
            log.warning("mcp auth rejected", extra={"fields": {"path": path}})
            response = JSONResponse({"error": "unauthorized"}, status_code=401)
            await response(scope, receive, send)
            return

        await self.app(scope, receive, send)


def create_app(settings: Settings | None = None) -> Starlette:






    settings = settings or get_settings()
    configure_logging("mcp", settings.log_level)

    db = Database(settings)
    digest = SchemaDigest(db, settings.schema_version)
    limiter = RateLimiter(db)
    audit = AuditLog(db)

    mcp = build_mcp(settings, db, digest, limiter, audit)

    mcp_app = mcp.http_app(path="/", stateless_http=True, json_response=True)

    async def healthz(request: Request) -> Response:





        return JSONResponse({"status": "ok", "service": "mcp", "env": settings.env})

    async def readyz(request: Request) -> Response:





        ready = await db.ping()
        return JSONResponse(
            {"status": "ready" if ready else "not_ready", "database": ready},
            status_code=200 if ready else 503,
        )

    async def metrics(request: Request) -> Response:

        return PlainTextResponse(
            generate_latest().decode(), headers={"Content-Type": CONTENT_TYPE_LATEST}
        )

    @contextlib.asynccontextmanager
    async def lifespan(app: Starlette):





        async with mcp_app.router.lifespan_context(app):
            await db.open()
            await digest.refresh()
            log.info("mcp ready", extra={"fields": {"env": settings.env}})
            try:
                yield
            finally:
                await db.close()
                log.info("mcp stopped")

    app = Starlette(
        routes=[
            Route("/healthz", healthz),
            Route("/readyz", readyz),
            Route("/metrics", metrics),
            Mount("/mcp", app=mcp_app),
        ],
        lifespan=lifespan,
    )
    app.add_middleware(BearerAuthMiddleware, token=settings.mcp_bearer_token)
    return app


app = create_app()
