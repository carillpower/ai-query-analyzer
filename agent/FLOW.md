# FLOW.md — Agent Service

> How the modules and functions in [`agent/app`](./app) call each other.
>
> The agent is the only user-facing component. It owns authentication, the LLM repair loop,
> and dashboard rendering — and it holds **no analytics credential**: reads go through MCP.

**Package layout**

| Path | Responsibility |
|---|---|
| [`main.py`](./app/main.py) | FastAPI routes: login, ask, dashboards, health |
| [`config.py`](./app/config.py) | Settings; strict on config errors, tolerant of runtime outages |
| [`models.py`](./app/models.py) | Request/response shapes, incl. the three `run_query` outcomes |
| [`store.py`](./app/store.py) | Audit rows, per-user quotas, stored dashboards (`pagila_app`) |
| [`mcp_client.py`](./app/mcp_client.py) | JSON-RPC client + typed tool wrappers |
| `agent/` | [`loop.py`](./app/agent/loop.py) the repair loop, [`prompts.py`](./app/agent/prompts.py) prompt assembly |
| `auth/` | [`access.py`](./app/auth/access.py) allow-list, [`magic_link.py`](./app/auth/magic_link.py), [`session.py`](./app/auth/session.py), [`email.py`](./app/auth/email.py) |
| `llm/` | [`base.py`](./app/llm/base.py) protocol, [`bedrock.py`](./app/llm/bedrock.py), [`deepseek.py`](./app/llm/deepseek.py), [`factory.py`](./app/llm/factory.py) |
| `report/` | [`chart_spec.py`](./app/report/chart_spec.py) validation, [`builder.py`](./app/report/builder.py) HTML render |

---

## 1. Module dependency graph

```mermaid
flowchart TD
    main["main.py"]
    cfg["config.py"]
    models["models.py"]
    store["store.py"]
    mcp["mcp_client.py"]
    loop["agent/loop.py"]
    prompts["agent/prompts.py"]
    factory["llm/factory.py"]
    ds["llm/deepseek.py"]
    br["llm/bedrock.py"]
    lbase["llm/base.py"]
    access["auth/access.py"]
    link["auth/magic_link.py"]
    sess["auth/session.py"]
    mail["auth/email.py"]
    chart["report/chart_spec.py"]
    build["report/builder.py"]
    skills["SKILLS.md<br/>(baked into image)"]
    yaml["access.yaml<br/>(ConfigMap, ro)"]

    main --> cfg
    main --> models
    main --> store
    main --> mcp
    main --> loop
    main --> factory
    main --> access
    main --> link
    main --> sess
    main --> mail
    main --> chart
    main --> build

    loop --> prompts
    loop --> mcp
    loop --> models
    loop --> lbase
    prompts --> skills

    factory --> ds
    factory --> br
    ds --> lbase
    br --> lbase

    access --> yaml
    main --> store

    classDef leaf fill:#1b2431,stroke:#3d4b60,color:#dfe6f1
    class cfg,models,lbase,skills,yaml leaf
```

**Narrow blast radius, on purpose:** `agent/loop.py` imports only `prompts`, `mcp_client`,
`models` and the provider *protocol* — never a concrete provider. That is why swapping
DeepSeek for Bedrock is a factory change and nothing else.

---

## 2. Startup sequence and the fail-closed gate

`access.load_or_fail()` runs during `create_app()`, **before** the app is returned. An
invalid allow-list therefore stops the process; it never becomes a service that silently
denies everyone.

```mermaid
sequenceDiagram
    autonumber
    participant U as uvicorn
    participant M as main.create_app
    participant S as Settings
    participant A as AccessControl
    participant Y as access.yaml
    participant L as lifespan

    U->>M: import app.main:app
    M->>S: get_settings()
    Note over S: bad secret / USE_RAG=yes / SMTP From≠User → <b>abort</b>
    M->>M: configure_logging("agent")
    M->>A: AccessControl(path, fail_mode)
    A->>Y: read + parse
    alt invalid and fail_mode=closed
        A-->>M: raise AccessConfigError
        M-->>U: <b>startup aborted</b>
    else valid
        A-->>M: policy loaded
    end
    M-->>U: FastAPI app

    U->>L: startup
    L->>L: pool.open()
    L->>L: mcp.open()  → initialize + notifications/initialized
    Note over L: MCP down is logged, NOT fatal — UI must stay up
    L->>L: providers.probe_all()
    L->>L: store.audit("agent.start")
    L-->>U: ready
```

| Function | Failure behaviour | Why |
|---|---|---|
| `Settings` validators | **fatal** | A wrong config is a decision someone got wrong |
| `AccessControl.load_or_fail` | **fatal** (fail_mode=closed) | Deny-all-by-typo must be loud |
| `pool.open` | **fatal** | Nothing works without the operational store |
| `mcp.open` | logged, degraded | The UI should show the problem, not crash-loop |
| `providers.probe_all` | records unavailability | Greys out the checkbox instead of failing later |

---

## 3. Login flow

```mermaid
sequenceDiagram
    autonumber
    participant U as User
    participant M as main.login_submit
    participant AC as AccessControl
    participant ML as MagicLinkStore
    participant ST as Store
    participant EM as EmailSender

    U->>M: POST /auth/login {email}
    M->>AC: is_allowed(email)
    alt denied
        M->>ST: audit("auth.login.denied")
        Note over M: no token, no email
    else allowed
        M->>ML: issue(email, request_ip)
        ML-->>M: raw token (stored as sha256)
        M->>EM: send_magic_link(email, build_link(token))
        alt SMTP fails
            M->>ST: audit("auth.login.denied", SMTP_AUTH_FAILED)
        else sent (or logged in dev)
            M->>ST: audit("auth.login.issued")
        end
    end
    M-->>U: 202 <b>identical body in every branch</b>
```

```mermaid
sequenceDiagram
    autonumber
    participant U as User
    participant V as main.verify
    participant ML as MagicLinkStore
    participant AC as AccessControl
    participant S as SessionStore

    U->>V: GET /auth/verify?t=…
    V->>ML: consume(token)
    ML->>ML: UPDATE ... WHERE used_at IS NULL RETURNING email
    Note over ML: atomic single-use
    alt no row
        V-->>U: 410 already used / expired
    else row
        V->>AC: is_allowed(email)  <i>re-check for revocation</i>
        alt no longer allowed
            V-->>U: 403 access_denied
        else allowed
            V->>S: create(user_id, user_agent)
            S-->>V: raw sid (stored as sha256)
            V-->>U: 303 /app + Set-Cookie HttpOnly SameSite=Lax
        end
    end
```

| Function | Called by | Calls |
|---|---|---|
| `parse_access_config` | `AccessControl._read` | YAML parse + full schema validation |
| `AccessPolicy.is_allowed` | `AccessControl.is_allowed`, `main.current_user` | pure predicate |
| `AccessControl.maybe_reload` | `is_allowed` | `_current_mtime`, `_read` (validate-then-swap) |
| `MagicLinkStore.issue` | `login_submit` | `new_token`, `_hash_token`, INSERT |
| `MagicLinkStore.consume` | `verify` | atomic UPDATE…RETURNING, upsert `app_user` |
| `SessionStore.create` | `verify` | `new_session_id`, `session_key`, INSERT |
| `SessionStore.lookup` | `current_user` | JOIN + `last_seen_at` touch |
| `EmailSender.send_magic_link` | `login_submit` | `asyncio.to_thread(_send_sync)` |

---

## 4. Ask flow — the full path

This is the diagram to read first. Note where the loop is entered, and that a **blocked**
outcome returns `200` with an explanation rather than an error status.

```mermaid
sequenceDiagram
    autonumber
    participant U as User
    participant M as main.ask
    participant CU as current_user
    participant ST as Store
    participant PF as ProviderFactory
    participant LP as AgentLoop
    participant MC as McpClient
    participant MCPS as mcp service
    participant RB as ReportBuilder

    U->>M: POST /ask {question, provider}
    M->>CU: session cookie → user, re-check allow-list
    CU-->>M: user | None → 401
    M->>ST: check_minute_rate(email)
    ST-->>M: 429 + Retry-After if over
    M->>ST: check_daily_quota(email, quota from access.yaml)
    ST-->>M: 429 if exhausted
    M->>PF: get(provider)
    PF-->>M: provider | ProviderUnavailable → 503
    M->>ST: audit("ask.start")
    M->>LP: run(question, provider, request_id)

    LP->>MC: get_schema()
    MC->>MCPS: tools/call get_schema
    MCPS-->>MC: digest text
    MC-->>LP: digest

    loop bounded: iterations ≤ 8, wall ≤ 90 s
        LP->>LP: provider.complete(messages)
        LP->>LP: extract_json(text)
        alt action = "query"
            LP->>MC: run_query(sql)
            MC->>MCPS: tools/call run_query
            MCPS-->>MC: ok | error | blocked
            MC-->>LP: SqlOk | SqlError | SqlBlocked
        else action = "final"
            LP-->>M: LoopResult
        end
    end

    Note over LP: SqlBlocked → return immediately.<br/>No repair prompt, one iteration only.

    M->>M: validate_chart(outcome.chart, outcome.result)
    M->>RB: render(...)  → single-file HTML
    M->>ST: save_dashboard(...)
    M->>ST: audit("ask.ok" | "ask.blocked" | "ask.failed")
    M-->>U: AskResponse {status: ok | blocked | failed}
```

### 4.1 The loop's decision points

`AgentLoop.run` is one function with a `while` loop. Each branch below is a place where a
change alters behaviour materially.

```mermaid
flowchart TD
    S(["run(question, provider)"]) --> SCH["mcp.get_schema()"]
    SCH -->|"McpUnavailable"| F1["failed: MCP_UNAVAILABLE"]
    SCH --> MSG["build messages:<br/>system(SKILLS) + schema + question"]

    MSG --> BUD{"wall clock<br/>exceeded?"}
    BUD -->|"yes"| F2["failed: BUDGET_EXHAUSTED"]
    BUD -->|"no"| LLM["provider.complete()"]

    LLM -->|"ProviderUnavailable"| F3["failed: PROVIDER_UNAVAILABLE"]
    LLM --> ACT{"action?"}

    ACT -->|"final, no query yet"| D1["ok: direct answer<br/><i>refusal or clarification</i>"]
    ACT -->|"final, after a query"| D2["ok: answer + rows + chart"]
    ACT -->|"query"| EMPTY{"sql present?"}
    EMPTY -->|"no"| ASK["nudge: return sql or answer"] --> BUD
    EMPTY -->|"yes"| DUP{"fingerprint seen?"}

    DUP -->|"yes"| DUP2["duplicate hint<br/><i>2 in a row → terminate</i>"] --> BUD
    DUP -->|"no"| RUN["mcp.run_query(sql, max_rows=200)"]

    RUN -->|"McpUnavailable"| F4["failed: MCP_UNAVAILABLE"]
    RUN --> OUT{"outcome"}

    OUT -->|"<b>SqlBlocked</b>"| BLK(["<b>blocked — TERMINAL</b><br/>no repair, no extra iteration"])
    OUT -->|"SqlError"| REP["repair_message()<br/>+ search_columns (iter ≥ 2)"]
    REP --> STREAK{"same code 3×?"}
    STREAK -->|"yes"| F5["failed: repeated CODE"]
    STREAK -->|"no"| BUD
    OUT -->|"SqlOk"| PRES["present_message()<br/>+ _summarise(rows)"]
    PRES --> FIN["provider.complete() → final"]
    FIN --> D2

    classDef term fill:#3a2028,stroke:#a34456,color:#ffd9df
    classDef good fill:#17301f,stroke:#3f7d54,color:#d7f5e0
    classDef rep fill:#2a2a1c,stroke:#8a7b2c,color:#f7ecc0
    class BLK term
    class D1,D2 good
    class F1,F2,F3,F4,F5,REP,PRES rep
```

| Helper | Role |
|---|---|
| `_normalise` | Trim + lowercase + collapse whitespace, so `SELECT  a` and `select a` are one attempt |
| `_hash` | Fingerprint of the normalised SQL, for the duplicate guard |
| `_summarise` | Compact result rendering (≤12 rows) for the final turn |
| `_chart_from` | Defensive parse of the model's chart object; never raises |

---

## 5. `mcp_client.py` — protocol boundary

```mermaid
flowchart LR
    L["AgentLoop"] --> W["typed wrappers"]
    W --> CT["call_tool(name, args)"]
    CT --> RPC["_rpc(method, params)"]
    RPC --> P["_parse(response)"]
    P --> H["httpx POST /mcp/"]
    H --> S["mcp service"]

    OPEN["open()"] --> INIT["_initialize()"]
    INIT --> RPC
    INIT --> N["_notify(initialized)"]

    classDef io fill:#1b2431,stroke:#3d4b60,color:#dfe6f1
    class H,S io
```

| Function | Layer | Notes |
|---|---|---|
| `open` / `close` | lifecycle | Handshake here, so a protocol mismatch surfaces at startup |
| `_rpc` | transport | All failures normalised to `McpUnavailable` |
| `_notify` | transport | Fire-and-forget by protocol; errors swallowed |
| `_parse` | transport | Accepts JSON **or** SSE; empty body reported as a URL problem |
| `call_tool` | protocol | Serialised by `asyncio.Lock` (one session id per process) |
| `run_query` | typed | Maps to `SqlOk` / `SqlError` / `SqlBlocked` — this mapping is why the loop branches on classes |
| `get_schema` / `search_columns` | typed | Return prompt text |
| `sample_values` | typed | Distinct values for a literal-spelling check |
| `healthy` | probe | Used by `/readyz` |

---

## 6. `llm/` — one interface, two implementations

```mermaid
classDiagram
    class LLMProvider {
        <<Protocol>>
        name: str
        model: str
        complete(messages, max_tokens) LLMResponse
        health() bool
    }
    class DeepSeekProvider
    class BedrockProvider
    class ProviderFactory {
        get(name) LLMProvider
        probe_all() list~ProviderStatus~
    }
    LLMProvider <|.. DeepSeekProvider
    LLMProvider <|.. BedrockProvider
    ProviderFactory --> LLMProvider : constructs and caches
```

| Function | Notes |
|---|---|
| `extract_json` | Tolerates fences, prose before/after, and bare objects — cheaper than asking the model again |
| `DeepSeekProvider.complete` | OpenAI SDK; SDK errors → `ProviderUnavailable` so the loop never sees `openai.*` |
| `BedrockProvider.complete` | Wraps blocking boto3 in `asyncio.to_thread`; a synchronous call would stall the event loop |
| `BedrockProvider._converse` | Splits error codes by *operator action*: access denied, throttled, model not enabled |
| `ProviderFactory.get` | Caches instances (the boto3 client owns a connection pool) |
| `ProviderFactory.probe_all` | Feeds the UI checkbox state and `/api/providers` |

---

## 7. `report/` — data to HTML, never model-authored markup

```mermaid
flowchart TD
    SPEC["ChartSpec from the model"] --> VAL["validate_chart(spec, result)"]
    RES["SqlOk result"] --> VAL
    VAL --> TY["column_types() → _classify per cell"]
    TY --> DEC{"sensible?"}
    DEC -->|"≤1 row, line/scatter"| NO["return None<br/><i>a 1-point trend is a fabrication</i>"]
    DEC -->|"pie with >8 slices"| DOWN["downgrade to bar"]
    DEC -->|"unknown column"| FALL["fall back to real columns"]
    DEC -->|"ok"| KEEP["return ChartSpec"]

    KEEP --> BUILD["ReportBuilder.render"]
    NO --> BUILD
    DOWN --> BUILD
    FALL --> BUILD
    BUILD --> J2["dashboard.html.j2"]
    J2 --> HTML["single-file HTML<br/>Plotly inlined, data as JSON"]

    classDef bad fill:#3a2028,stroke:#a34456,color:#ffd9df
    class NO bad
```

| Function | Notes |
|---|---|
| `validate_chart` | Structural, not semantic: it can reject a pie with 20 slices, it cannot know a line is *better* |
| `_classify` | Samples the **data**, because the wire format loses the database type (numeric arrives as a string) |
| `ReportBuilder.render` | Two values bypass autoescaping: vendored Plotly (trusted asset) and the JSON payload (`<` → `\u003c`, which keeps JSON valid and blocks `</script>`) |
| `_plotly_source` | Reads the vendored bundle once; offline-safe by construction |

---

## 8. `store.py` — the agent's own persistence

```mermaid
flowchart LR
    subgraph api["routes"]
        ASK["main.ask"]
        LOG["main.login_* / verify"]
        DL["main.download_dashboard"]
    end
    subgraph st["Store (pagila_app)"]
        A["audit()"]
        RM["check_minute_rate()"]
        RD["check_daily_quota()"]
        SD["save_dashboard()"]
        GD["get_dashboard()"]
        PR["prune()"]
        INC["_increment()"]
    end
    T[("schema app<br/>audit_log · rate_counter · dashboard")]

    ASK --> RM
    ASK --> RD
    ASK --> A
    ASK --> SD
    LOG --> A
    DL --> GD
    RM --> INC
    RD --> INC
    A --> T
    INC --> T
    SD --> T
    GD --> T

    classDef store fill:#1b2431,stroke:#3d4b60,color:#dfe6f1
    class T store
```

| Function | Notes |
|---|---|
| `audit` | Never raises; a failed audit insert is logged at ERROR, never fails the request |
| `_increment` | One `ON CONFLICT … RETURNING` upsert; minute and day counters share it |
| `check_minute_rate` / `check_daily_quota` | Burst protection vs cost cap — different questions, different config owners |
| `save_dashboard` | Stored, not regenerated: a download is a snapshot of the data that answered the question |
| `get_dashboard` | `user_id` is in the WHERE, so a shared id is not a shared capability |
| `make_pool` | Returns an **unopened** pool; psycopg binds to the loop that opens it |

---

## 9. Changing things safely

| If you change… | Also update / check |
|---|---|
| `LoopResult.status` values | `main.ask` branches, `_failure_message`, `tests/unit/test_loop.py` |
| The `SqlBlocked` short-circuit | `test_policy_block_is_terminal_after_one_attempt` — this is the most important test in the repo |
| `AccessPolicy` parsing rules | `tests/unit/test_access.py`; `scripts/access_check.py` |
| Cookie flags | `SessionStore.cookie_settings` is the single source; `DEPLOYMENT.md` §11 |
| `render()` escaping | `tests/unit/test_report.py` XSS cases |
| Prompt wording | Nothing programmatic — but the model's behaviour changes, so re-run `scripts/smoke_test.py` |
| Tool arguments in `mcp_client` | Must match `mcp/app/mcp_server.py` signatures |
