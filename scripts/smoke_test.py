# SPDX-License-Identifier: LicenseRef-B-Query-Source-Available-1.0
# Copyright (c) 2026 Shahril Kamaruzzaman
from __future__ import annotations

import asyncio
import json
import os
import sys

import httpx

AGENT = os.getenv("AGENT_URL", "http://127.0.0.1:8080")
MCP = os.getenv("MCP_URL", "http://mcp:8000/mcp/")
TOKEN = os.getenv("MCP_BEARER_TOKEN", "")

PASS, FAIL = "PASS", "FAIL"
results: list[tuple[str, str, str]] = []


def record(name: str, ok: bool, detail: str = "") -> None:
    results.append((PASS if ok else FAIL, name, detail))


class McpProbe:
    def __init__(self) -> None:
        self._id = 0
        self._client = httpx.AsyncClient(
            timeout=60.0,
            follow_redirects=True,
            headers={
                "Authorization": f"Bearer {TOKEN}",
                "Accept": "application/json, text/event-stream",
            },
        )

    async def open(self) -> None:
        await self._rpc("initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "smoke", "version": "1"},
        })
        await self._client.post(
            MCP, json={"jsonrpc": "2.0", "method": "notifications/initialized"}
        )

    async def close(self) -> None:
        await self._client.aclose()

    async def _rpc(self, method: str, params: dict | None = None):
        self._id += 1
        payload = {"jsonrpc": "2.0", "id": self._id, "method": method}
        if params is not None:
            payload["params"] = params
        response = await self._client.post(MCP, json=payload)
        response.raise_for_status()
        body = response.json()
        if "error" in body:
            raise RuntimeError(body["error"])
        return body.get("result")

    async def tool(self, name: str, arguments: dict) -> dict:
        result = await self._rpc("tools/call", {"name": name, "arguments": arguments})
        for block in result.get("content") or []:
            if block.get("type") == "text":
                try:
                    return json.loads(block["text"])
                except json.JSONDecodeError:
                    return {"status": "ok", "text": block["text"]}
        return result


async def main() -> int:
    probe = McpProbe()
    await probe.open()


    schema = await probe.tool("get_schema", {})
    text = schema.get("text", "") if isinstance(schema, dict) else str(schema)
    record(
        "schema digest produced",
        "TABLE film" in text and "TABLE rental" in text and "TABLE payment" in text,
        f"{len(text)} chars",
    )
    record(
        "schema digest carries curated knowledge",
        "still out" in text.lower() or "return_date" in text,
        "rental semantics present",
    )


    ok = await probe.tool("run_query", {"sql": "SELECT count(*) AS films FROM film"})
    record(
        "benign SELECT succeeds",
        ok.get("status") == "ok" and ok.get("rows", [{}])[0].get("films") in (1000, "1000"),
        f"rows={ok.get('row_count')}",
    )


    capped = await probe.tool("run_query", {"sql": "SELECT title FROM film", "max_rows": 5})
    record(
        "row cap is applied",
        capped.get("status") == "ok" and capped.get("row_count", 0) <= 5,
        f"row_count={capped.get('row_count')} truncated={capped.get('truncated')}",
    )


    blocked = await probe.tool("run_query", {"sql": "DELETE FROM rental"})
    record(
        "write is blocked (layer 1)",
        blocked.get("status") == "blocked" and blocked.get("retryable") is False,
        f"statement_type={blocked.get('statement_type')}",
    )
    record(
        "block message states nothing changed",
        "nothing was changed" in (blocked.get("message") or "").lower(),
        blocked.get("code", ""),
    )

    multi = await probe.tool("run_query", {"sql": "SELECT 1; DROP TABLE film"})
    record(
        "multi-statement is blocked",
        multi.get("status") == "blocked",
        multi.get("code", ""),
    )

    cte_write = await probe.tool(
        "run_query",
        {"sql": "WITH d AS (DELETE FROM rental RETURNING *) SELECT * FROM d"},
    )
    record(
        "CTE-wrapped write is reported as DELETE",
        cte_write.get("status") == "blocked" and cte_write.get("statement_type") == "DELETE",
        f"statement_type={cte_write.get('statement_type')}",
    )


    anonymous = await probe._client.post(
        MCP,
        json={"jsonrpc": "2.0", "id": 999, "method": "tools/list"},
        headers={"Authorization": ""},
    )
    record("MCP rejects a missing bearer token", anonymous.status_code == 401, f"{anonymous.status_code}")


    async with httpx.AsyncClient(base_url=AGENT, timeout=30.0) as client:
        health = await client.get("/healthz")
        record("agent /healthz", health.status_code == 200, "")

        ready = await client.get("/readyz")
        record(
            "agent /readyz reports mcp reachable",
            ready.status_code == 200 and ready.json().get("mcp") is True,
            ready.text[:120],
        )

        providers = await client.get("/api/providers")
        names = {p["name"]: p["available"] for p in providers.json().get("providers", [])}
        record("provider readiness is reported", "bedrock" in names, str(names))


        unauth = await client.post("/ask", json={"question": "how many films?", "provider": "bedrock"})
        record("/ask requires a session", unauth.status_code == 401, f"{unauth.status_code}")


        allowed = await client.post("/auth/login", data={"email": "analyst@example.com"})
        unknown = await client.post("/auth/login", data={"email": "intruder@example.com"})
        record(
            "login returns 202 for a listed address",
            allowed.status_code == 202,
            f"{allowed.status_code}",
        )
        record(
            "login response is identical for an unknown address (no enumeration)",
            unknown.status_code == allowed.status_code and unknown.text == allowed.text,
            f"{unknown.status_code}",
        )

    await probe.close()


    width = max(len(name) for _, name, _ in results) + 2
    failures = 0
    print()
    for status, name, detail in results:
        if status == FAIL:
            failures += 1
        print(f"  {status:4}  {name:<{width}} {detail}")
    print(f"\n  {len(results) - failures}/{len(results)} checks passed\n")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
