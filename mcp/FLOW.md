# FLOW.md — MCP Service

> How the modules and functions in [`mcp/app`](./app) call each other.
>
> Read this when you want to know "if I change this function, what breaks?" — the diagrams
> are ordered from the outside in: process startup, then one tool call, then each module.

**Package layout**

| File | Responsibility |
|---|---|
| [`main.py`](./app/main.py) | ASGI app, bearer auth, health/readiness, wiring |
| [`mcp_server.py`](./app/mcp_server.py) | The five MCP tools — the only public surface |
| [`sql_guard.py`](./app/sql_guard.py) | Pure SQL validation: the read-only enforcement point |
| [`db.py`](./app/db.py) | Two connection pools (`pagila_ro`, `pagila_app`) |
| [`schema_digest.py`](./app/schema_digest.py) | Catalogue queries → prompt-ready schema text |
| [`audit.py`](./app/audit.py) | Append-only audit writer, Postgres-backed rate limiter |
| [`config.py`](./app/config.py) | Environment settings |
| [`logging_config.py`](./app/logging_config.py) | JSON logs with secret redaction |
| [`metrics.py`](./app/metrics.py) | Prometheus counters and histograms |

---

## 1. Module dependency graph

Who imports whom. `sql_guard` is deliberately dependency-free (except `sqlglot`) so it can
be unit-tested without a database, a network, or any of the rest of the service.

```mermaid
flowchart TD
    main["main.py<br/>create_app"]
    server["mcp_server.py<br/>build_mcp"]
    guard["sql_guard.py<br/>validate"]
    db["db.py<br/>Database"]
    digest["schema_digest.py<br/>SchemaDigest"]
    audit["audit.py<br/>AuditLog · RateLimiter"]
    cfg["config.py<br/>Settings"]
    logcfg["logging_config.py"]
    metrics["metrics.py"]
    notes["schema_notes.yaml"]

    main --> server
    main --> db
    main --> digest
    main --> audit
    main --> cfg
    main --> logcfg
    main --> metrics

    server --> guard
    server --> db
    server --> digest
    server --> audit
    server --> cfg
    server --> metrics

    digest --> db
    digest --> notes
    audit --> db

    guard --> sqlglot_lib["sqlglot<br/>(library)"]
    db --> pg["psycopg3<br/>(library)"]

    classDef leaf fill:#1b2431,stroke:#3d4b60,color:#dfe6f1
    class guard,cfg,logcfg,metrics,notes leaf
```

**Changing `sql_guard.validate()` breaks** `mcp_server.run_query` and `explain_query` only.
That narrow blast radius is the reason it is a pure function over a string.

---

## 2. Startup sequence

`create_app()` runs at import. Everything that touches I/O happens in the lifespan, so the
module can be imported in a test without a database.

```mermaid
sequenceDiagram
    autonumber
    participant U as uvicorn
    participant M as main.create_app
    participant S as Settings
    participant D as Database
    participant G as SchemaDigest
    participant L as lifespan

    U->>M: import app.main:app
    M->>S: get_settings()  (validate env, raise on bad secrets)
    M->>M: configure_logging("mcp")
    M->>D: Database(settings)      (constructs, opens nothing)
    M->>G: SchemaDigest(db, version)
    M->>M: build_mcp(...)          (registers 5 tools, no I/O)
    M->>M: mcp.http_app(path="/")
    M-->>U: Starlette app + BearerAuthMiddleware

    U->>L: startup
    L->>D: open()  → both pools connected
    L->>G: refresh()  → 4 catalogue queries + notes
    Note over L,G: digest is cached in memory for the process lifetime
    L-->>U: ready
```

| Function | Called by | Calls | Failure behaviour |
|---|---|---|---|
| `Settings.__init__` | `create_app` | validators | **Aborts startup** (missing secret) |
| `Database.open` | lifespan | `AsyncConnectionPool.open` ×2 | Aborts startup → pod not ready |
| `SchemaDigest.refresh` | lifespan | `_load_tables/_columns/_primary_keys/_foreign_keys`, `_load_notes`, `_render` | Aborts startup |
| `build_mcp` | `create_app` | `mcp.tool` registration | — |

---

## 3. Request flow — one tool call

Every tool call arrives over HTTP, passes the bearer check, and lands in a closure inside
`build_mcp`.

```mermaid
flowchart TD
    REQ["HTTP POST /mcp/"] --> MW{"BearerAuthMiddleware.__call__<br/>hmac.compare_digest"}
    MW -->|"no / bad token"| R401["401 JSONResponse"]
    MW -->|"valid"| ROUTE{"which tool?"}

    ROUTE -->|"get_schema"| T1["return digest.text<br/><i>no DB, no guard</i>"]
    ROUTE -->|"search_columns"| T2["digest.search(query, limit)"]
    ROUTE -->|"run_query"| T3["run_query(sql, max_rows)"]
    ROUTE -->|"explain_query"| T4["validate → db.explain"]
    ROUTE -->|"sample_values"| T5["digest.has_column → db.sample_values"]

    T3 --> V{"sql_guard.validate"}

    classDef stop fill:#3a2028,stroke:#a34456,color:#ffd9df
    classDef pass fill:#17301f,stroke:#3f7d54,color:#d7f5e0
    class R401 stop
    class T1,T2 pass
```

### 3.1 `run_query` in detail

This is the function that matters. Note the **order** of the steps: the guard runs before
any rate-limit accounting, so a malformed query costs nothing; and `sql.validated` is
audited *before* execution, so a crash mid-query still leaves a record.

```mermaid
flowchart TD
    START["run_query(sql, max_rows)"] --> CAP["cap = min(max_rows, QUERY_MAX_ROWS)"]
    CAP --> VAL["sql_guard.validate(sql)"]

    VAL --> V1{"result type?"}

    V1 -->|"PolicyBlocked"| B1["metrics: sql_policy_blocked<br/>audit: sql.policy_blocked"]
    B1 --> B2["return status=blocked<br/>retryable=false<br/><b>TERMINAL</b>"]

    V1 -->|"GuardError"| E1["metrics: sql_rejected<br/>audit: sql.rejected"]
    E1 --> E2["return status=error<br/>retryable=true"]

    V1 -->|"GuardedSQL"| OK1["RateLimiter.check(bucket)"]
    OK1 --> OK2{"allowed?"}
    OK2 -->|"no"| R1["return RATE_LIMITED"]
    OK2 -->|"yes"| OK3["audit: sql.validated<br/><i>before execution, deliberately</i>"]
    OK3 --> OK4["db.fetch(guarded.sql)"]
    OK4 --> OK5{"fetch result"}
    OK5 -->|"PolicyBlocked (42501)"| B3["same shape as layer 1<br/>audit: layer=database"]
    OK5 -->|"QueryError"| E3["audit: query.error<br/>return repairable error"]
    OK5 -->|"QueryResult"| OK6["audit: query.ok<br/>return rows + duration"]

    classDef term fill:#3a2028,stroke:#a34456,color:#ffd9df
    classDef rep fill:#2a2a1c,stroke:#8a7b2c,color:#f7ecc0
    classDef good fill:#17301f,stroke:#3f7d54,color:#d7f5e0
    class B2,B3 term
    class E2,E3,R1 rep
    class OK6 good
```

### 3.2 Call trace, function by function

```
run_query(sql, max_rows)                              mcp_server.py
├── max(1, min(max_rows, settings.query_max_rows))     cap: never trust caller upward
├── validate(sql, ...)                                 sql_guard.py
│   ├── len(sql) > max_sql_chars        → GuardError("QUERY_TOO_COMPLEX")
│   ├── sqlglot.parse(sql, "postgres")  ParseError → GuardError("SYNTAX_ERROR")
│   ├── len(parsed) > 1                 → _blocked("MULTI_STATEMENT")
│   ├── iter_nodes(root)                sql_guard.py — generic AST walk
│   ├── _max_select_depth(root)         → GuardError("QUERY_TOO_COMPLEX")
│   ├── _statement_type(nodes)          → _blocked("NOT_A_SELECT" | "WRITE_OR_DDL")
│   ├── _is_read_query(root)?           → _blocked("NOT_A_SELECT")
│   ├── args["into"] present?           → _blocked("WRITE_OR_DDL")   [SELECT INTO]
│   ├── exp.Lock present?               → _blocked("LOCKING_CLAUSE")
│   ├── exp.Table in system schema?     → _blocked("SYSTEM_SCHEMA")
│   ├── exp.Func not in ALLOWED?        → _blocked("SYSTEM_FUNCTION") | GuardError(...)
│   ├── _has_star_target + _table_names → GuardError("SELECT_STAR_HIGH_VOLUME")
│   ├── bare exp.Literal > 256 chars?   → GuardError("EXCESSIVE_LITERAL")
│   ├── _user_limit(select_stmts)       → default | clamp
│   └── _wrap_with_limit(sql, limit)    → GuardedSQL
├── PolicyBlocked  → metrics + audit + return  (terminal)
├── GuardError     → metrics + audit + return  (repairable)
├── limiter.check()                    audit.py → db.execute (UPSERT ... RETURNING)
├── audit.write("sql.validated")        audit.py → db.execute (INSERT)
├── db.fetch(verdict.sql)               db.py
│   ├── set_config(statement_timeout) on the connection
│   ├── execute → fetchmany(max_rows + 1)   [+1 detects truncation]
│   ├── QueryCanceled                → QueryError("TIMEOUT")
│   ├── psycopg.Error                → _translate_error
│   │   ├── blocked_from_sqlstate    → PolicyBlocked  (42501 / 25006)
│   │   └── SQLSTATE map             → QueryError
│   └── _jsonable_row                → Decimal→str, datetime→iso, …
└── audit.write("query.ok" | "query.error")
```

---

## 4. `sql_guard.py` internals

The three return types are the contract. Anything that adds a fourth breaks every caller.

```mermaid
classDiagram
    class GuardedSQL {
        sql: str
        original_sql: str
        statement_type: str
        applied_limit: int
        warnings: tuple
    }
    class PolicyBlocked {
        code: str
        statement_type: str
        message: str
        remediation: str
        retryable = False
    }
    class GuardError {
        code: str
        hint: str
        statement_type: str
    }
    GuardedSQL : proceed
    PolicyBlocked : terminal — never retried
    GuardError : repairable — loop may retry
```

| Function | Role | Used by |
|---|---|---|
| `validate` | The entry point; returns one of the three types | `run_query`, `explain_query` |
| `iter_nodes` | Depth-first AST walk over `iter_expressions()` (sqlglot) | `validate`, `_has_star_target`, `_table_names` |
| `_iter_child_nodes` | Direct child expressions of a node | `iter_nodes`, `_max_select_depth` |
| `_max_select_depth` | Counts **subquery** nesting, not expression nesting (iterative: a hostile query must not blow the Python stack) | `validate` (G10) |
| `_statement_type` | First non-SELECT keyword anywhere in the tree | `validate` (G2/G3) |
| `_is_read_query` | Accepts SELECT/set-operation roots; rejects DML/DDL/Command roots | `validate` |
| `_blocked` | Builds the user-facing refusal text | `validate`, `blocked_from_sqlstate` |
| `_function_names` | Maps sqlglot function names back to PostgreSQL names for the allow-list | `validate` (G7) |
| `_from_source` | Reads the FROM source across sqlglot versions (`from_` / `from`) | `validate`, `_table_names` |
| `_has_star_target` | Detects `SELECT *` / `table.*` in the target list | `validate` (G9) |
| `_table_names` | Relations in the immediate FROM/JOIN sources | `validate` (G9) |
| `_user_limit` | Reads an explicit LIMIT | `validate` (G8) |
| `_wrap_with_limit` | `SELECT * FROM (<sql>) q LIMIT n` | `validate` (G8) |
| `_strip_trailing_semicolon` | Makes wrapping safe when the SQL ends in `;` | `_wrap_with_limit` |
| `blocked_from_sqlstate` | Maps DB refusals (`42501`, `25006`) onto the same terminal shape | `db._translate_error` |

Two behaviours worth remembering because they look like bugs when changed:

1. **LIMIT is applied by wrapping, not by rewriting the `limit` argument.** Wrapping is safe
   for any SELECT and clamps an oversized LIMIT for free. AST surgery is where subtle bugs live.
2. **`_max_select_depth` counts Select nodes, not AST depth.** Counting raw depth
   rejected `1+1+1+…` forty times, which is a harmless expression tree.

---

## 5. `db.py` — two pools, two capabilities

```mermaid
flowchart LR
    subgraph svc["mcp service"]
        D["Database"]
    end
    subgraph pools["two pools"]
        RO["_ro pool<br/>pagila_ro<br/>read-only tx"]
        APP["_app pool<br/>pagila_app<br/>schema app"]
    end
    subgraph pg["PostgreSQL"]
        PUB["schema public<br/>film · rental · payment"]
        SCHEMA["schema app<br/>audit · rate_counter"]
    end

    D -->|"fetch / explain / sample_values"| RO
    D -->|"execute (parameterised)"| APP
    RO --> PUB
    RO -.->|"DENIED"| SCHEMA
    APP --> SCHEMA
    APP -.->|"DENIED"| PUB
```

| Function | Pool | Purpose |
|---|---|---|
| `open` | both | Create and connect both pools; raises if either is unusable. Both use `check=check_connection`, so a connection the server closed while idle is replaced on checkout instead of being handed to a caller |
| `close` | both | Idempotent shutdown |
| `ping` | both | `SELECT 1` on each; readiness must fail if either is broken |
| `fetch` | `_ro` | The only path that runs generated SQL. **Retries once** on `OperationalError` (the stale-socket case the pool check cannot catch); sets per-connection timeouts with `set_config(..., true)` so they cannot leak across pooled requests |
| `_fetch_once` | `_ro` | One attempt; the retry policy lives in `fetch` |
| `explain` | `_ro` | `EXPLAIN` **without** ANALYZE — planning aid, never executes |
| `sample_values` | `_ro` | Identifiers validated by the caller, then quoted with `psycopg.sql.Identifier` |
| `execute` | `_app` | Parameterised writes for audit/rate counters. No string-building path exists. Same single retry as `fetch` |
| `_execute_once` | `_app` | One attempt; the retry policy lives in `execute` |
| `_translate_error` | — | SQLSTATE → terminal block or repairable error |
| `_jsonable` / `_jsonable_row` | — | Driver types → JSON; `Decimal` becomes a string to preserve precision |

**Why the retry exists.** Verified live: restart the database while MCP is running, and the
first query afterwards used to fail with `terminating connection`. Two layers now handle it —
`check_connection` rejects the dead connection on checkout (the common case, and it fires
before any query runs), and a single retry covers a socket that dies between the check and the
query. Only `OperationalError` is retried: a SQL error is never retried here, because the guard
and the loop own that decision.

---

## 6. `schema_digest.py` — metadata to prompt text

```mermaid
flowchart LR
    REFRESH["refresh()"] --> T["_load_tables<br/><i>reltuples estimate</i>"]
    REFRESH --> C["_load_columns<br/><i>native type spelling</i>"]
    REFRESH --> PK["_load_primary_keys<br/><i>key order</i>"]
    REFRESH --> FK["_load_foreign_keys<br/><i>pg_constraint</i>"]
    REFRESH --> N["_load_notes<br/><i>schema_notes.yaml</i>"]
    T --> BUILD["build TableInfo map"]
    C --> BUILD
    PK --> BUILD
    FK --> BUILD
    N --> BUILD
    BUILD --> R["_render()"]
    R --> TEXT["digest.text → get_schema"]

    SEARCH["search(query)"] --> R
    HAS["has_column(table,col)"] --> SAMPLE["sample_values gate"]
    NAMES["column_names(table)"] --> HINT["UNDEFINED_COLUMN hint"]

    classDef io fill:#1b2431,stroke:#3d4b60,color:#dfe6f1
    class T,C,PK,FK,N io
```

| Function | Reads | Returns |
|---|---|---|
| `refresh` | all five loaders | populates `_tables`, `_text` |
| `text` (property) | memory | the full digest string |
| `search` | memory | a ranked subset, FK neighbours included |
| `has_column` | memory | gate for `sample_values` (identifiers cannot be parameterised) |
| `column_names` | memory | hint text when the model invents a column |
| `_render` | `TableInfo` + notes | prompt text; core tables first |

`_load_foreign_keys` uses `pg_constraint`, not `information_schema.constraint_column_usage`,
because the latter cannot disambiguate composite keys — and a wrong join path in the digest
becomes a confidently wrong answer.

---

## 7. `audit.py` — two writers, both on the app pool

```mermaid
flowchart TD
    subgraph rl["RateLimiter"]
        RC["check(bucket, limit)"] --> RSQL["INSERT ... ON CONFLICT DO UPDATE<br/>RETURNING hits"]
        RP["prune(hours)"]
    end
    subgraph al["AuditLog"]
        AW["write(event, ...)"] --> AINS["INSERT INTO app.audit_log"]
    end
    RSQL --> EXEC["db.execute()<br/>pagila_app"]
    AINS --> EXEC
    RP --> EXEC
    EXEC --> TBL[("app.rate_counter<br/>app.audit_log")]
    AW -.->|"on failure: log ERROR,<br/>never raise"| LOG["structured log"]

    classDef warn fill:#2a2a1c,stroke:#8a7b2c,color:#f7ecc0
    class LOG warn
```

Both use `RETURNING`/`ON CONFLICT` so a second replica cannot race them. `AuditLog.write`
never raises: losing an audit row is bad, failing a user's query because the audit insert
hiccuped is worse.

---

## 8. `main.py` — the wire-up

| Function / class | Called at | Purpose |
|---|---|---|
| `BearerAuthMiddleware.__call__` | every HTTP request | Constant-time token check; `/healthz`, `/readyz`, `/metrics` are exempt |
| `create_app` | import | Build deps, mount `/mcp`, add middleware |
| `lifespan` | startup/shutdown | Open pools, build digest, close on exit |
| `healthz` | probe | Liveness only — must stay 200 during a DB outage |
| `readyz` | probe | `db.ping()`; 503 removes the pod from the Service |
| `metrics` | scrape | `generate_latest()` |

**Why `/mcp/` has a trailing slash:** the mounted MCP app serves its endpoint at `/`, so
`/mcp` answers an empty `307`. The agent's client follows redirects and reports an empty
body as a URL problem, because that is what it is.

---

## 9. Changing things safely

| If you change… | Also update / check |
|---|---|
| `validate()` return types | `run_query`, `explain_query`, `blocked_from_sqlstate`, `scripts/guard_selftest.py` |
| `ALLOWED_FUNCTIONS` | `tests/unit/test_sql_guard.py` benign corpus — a missing function becomes a false positive |
| `HIGH_VOLUME_TABLES` | `test_star_on_high_volume_is_rejected_but_star_on_small_is_fine` |
| `Database` pool roles | `db/initdb/20-roles.sh` grants; `DEPLOYMENT.md` §6.4 checks |
| Tool names or arguments | `agent/app/mcp_client.py` typed wrappers; `SKILLS.md` mentions tools by name |
| `_render()` output shape | Nothing programmatic — but the model's behaviour changes, so re-run `scripts/smoke_test.py` |
