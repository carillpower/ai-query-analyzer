# SPDX-License-Identifier: LicenseRef-B-Query-Source-Available-1.0
# Copyright (c) 2026 Shahril Kamaruzzaman
from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

import httpx

from app.config import Settings
from app.models import ChartSpec, SqlBlocked, SqlError, SqlOk

log = logging.getLogger(__name__)


class McpUnavailable(RuntimeError):
    pass


class McpClient:







    def __init__(self, settings: Settings) -> None:






        self._settings = settings
        self._client: httpx.AsyncClient | None = None
        self._session_id: str | None = None
        self._rpc_id = 0
        self._lock = asyncio.Lock()

    async def open(self) -> None:





        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(self._settings.mcp_timeout_seconds),


            follow_redirects=True,
            headers={
                "Authorization": f"Bearer {self._settings.mcp_bearer_token}",
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
            },
        )
        await self._initialize()

    async def close(self) -> None:

        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def _initialize(self) -> None:

        await self._rpc(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "pagila-agent", "version": "1.0"},
            },
        )
        await self._notify("notifications/initialized")


    def _next_id(self) -> int:

        self._rpc_id += 1
        return self._rpc_id

    async def _rpc(self, method: str, params: dict[str, Any] | None = None) -> Any:






        assert self._client is not None, "McpClient.open() was not called"
        payload = {"jsonrpc": "2.0", "id": self._next_id(), "method": method}
        if params is not None:
            payload["params"] = params

        headers = {"Mcp-Session-Id": self._session_id} if self._session_id else {}
        try:
            response = await self._client.post(self._settings.mcp_url, json=payload, headers=headers)
            self._session_id = response.headers.get("mcp-session-id", self._session_id)
        except httpx.HTTPError as exc:
            raise McpUnavailable(f"cannot reach the analytics engine: {exc}") from exc

        if response.status_code == 401:
            raise McpUnavailable("analytics engine rejected the agent credential")
        if response.status_code >= 500:
            raise McpUnavailable(f"analytics engine error {response.status_code}")

        body = self._parse(response)
        if "error" in body:
            raise McpUnavailable(f"MCP error: {body['error']}")
        return body.get("result")

    async def _notify(self, method: str) -> None:






        assert self._client is not None
        try:
            await self._client.post(
                self._settings.mcp_url,
                json={"jsonrpc": "2.0", "method": method},
                headers={"Mcp-Session-Id": self._session_id} if self._session_id else {},
            )
        except httpx.HTTPError:

            pass

    @staticmethod
    def _parse(response: httpx.Response) -> dict[str, Any]:








        text = (response.text or "").strip()
        if not text:
            raise McpUnavailable(
                f"empty response from {response.request.url} (HTTP {response.status_code}). "
                "Check MCP_URL: the MCP endpoint is served at a trailing-slash path (/mcp/)."
            )
        if response.headers.get("content-type", "").startswith("text/event-stream"):
            for line in text.splitlines():
                if line.startswith("data:"):
                    return json.loads(line[5:].strip())
            raise McpUnavailable("empty event stream from analytics engine")
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            raise McpUnavailable(f"unparseable response from analytics engine: {exc}") from exc


    async def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:






        async with self._lock:
            result = await self._rpc("tools/call", {"name": name, "arguments": arguments})

        if not isinstance(result, dict):
            raise McpUnavailable(f"unexpected tool result type from {name}")


        if result.get("isError"):
            message = _text_of(result) or f"{name} failed"
            raise McpUnavailable(message)

        for block in result.get("content") or []:
            if isinstance(block, dict) and block.get("type") == "text":
                raw = block.get("text", "")
                try:
                    return json.loads(raw)
                except json.JSONDecodeError:
                    return {"status": "ok", "text": raw}

        if isinstance(result.get("structuredContent"), dict):
            return result["structuredContent"]
        return {"status": "ok"}


    async def get_schema(self) -> str:

        payload = await self.call_tool("get_schema", {})
        if "text" in payload:
            return str(payload["text"])
        return json.dumps(payload)

    async def search_columns(self, query: str, limit: int = 12) -> str:

        payload = await self.call_tool("search_columns", {"query": query, "limit": limit})
        return str(payload.get("text", json.dumps(payload)))

    async def run_query(self, sql: str, max_rows: int = 500) -> SqlOk | SqlError | SqlBlocked:







        payload = await self.call_tool("run_query", {"sql": sql, "max_rows": max_rows})
        status = payload.get("status")
        if status == "blocked":
            return SqlBlocked(
                code=payload.get("code", "NON_SELECT_BLOCKED"),
                statement_type=payload.get("statement_type", "WRITE"),
                policy=payload.get("policy", "read_only"),
                message=payload.get("message", "This assistant can only read data."),
                remediation=payload.get("remediation", "Ask a read-only question instead."),
                retryable=False,
            )
        if status == "error":
            err = payload.get("error") or {}
            return SqlError(
                code=err.get("code", "QUERY_ERROR"),
                message=err.get("message", "The query failed."),
                hint=err.get("hint", ""),
            )
        return SqlOk(
            columns=payload.get("columns", []),
            rows=payload.get("rows", []),
            row_count=payload.get("row_count", 0),
            truncated=payload.get("truncated", False),
            duration_ms=payload.get("duration_ms", 0),
            applied_limit=payload.get("applied_limit", 0),
            warnings=payload.get("warnings", []),
        )

    async def sample_values(self, table: str, column: str, limit: int = 20) -> dict[str, Any]:

        return await self.call_tool("sample_values", {"table": table, "column": column, "limit": limit})

    async def healthy(self) -> bool:

        try:
            await self.get_schema()
            return True
        except Exception:
            return False


def _text_of(result: dict[str, Any]) -> str:

    for block in result.get("content") or []:
        if isinstance(block, dict) and block.get("type") == "text":
            return str(block.get("text", ""))
    return ""


def make_chart_spec(raw: Any) -> ChartSpec:





    if isinstance(raw, dict):
        try:
            return ChartSpec(**raw)
        except Exception:
            return ChartSpec()
    return ChartSpec()
