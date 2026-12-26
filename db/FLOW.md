# FLOW.md — Database Layer

> How the files in [`db/`](./) relate, and how the tables they create are used by the
> services. There is no Python in this layer: the "functions" are initdb scripts and SQL
> objects, so the diagrams track **execution order**, **privilege**, and **ownership**.

**Files**

| File | Runs as | Purpose |
|---|---|---|
| [`Dockerfile`](./Dockerfile) | build | `postgres:18-alpine` + pgvector compiled from source + Pagila fetched at a pinned commit |
| [`initdb/10-pagila-schema.sql`](./initdb) | initdb | Pagila DDL (downloaded at build time) |
| [`initdb/11-pagila-data.sql`](./initdb) | initdb | Pagila rows (downloaded at build time) |
| [`initdb/20-roles.sh`](./initdb/20-roles.sh) | initdb | Creates `pagila_ro` and `pagila_app` and their grants |
| [`initdb/30-app-schema.sql`](./initdb/30-app-schema.sql) | initdb | Schema `app`: identity, sessions, audit, cache, quotas, dashboards |
| [`initdb/40-rag.sql`](./initdb/40-rag.sql) | initdb | pgvector extension + `rag_*` tables |

---

## 1. Build-time flow

The image is reproducible: Pagila is pinned to a commit and the build *asserts* the dump
still reports pg_dump 18, so an upstream change fails here rather than halfway through a
container start.

```mermaid
flowchart TD
    B1["stage 1: postgres:18-alpine"] --> P1["apk add clang/llvm<br/><i>major derived from pg_config</i>"]
    P1 --> P2["git clone pgvector v1.0.0"]
    P2 --> P3["make && make install<br/>DESTDIR=/pgvector-out"]

    B2["stage 2: postgres:18-alpine"] --> C1["COPY --from=pgvector-build"]
    C1 --> C2["curl Pagila @ pinned commit"]
    C2 --> A1{"assert pg_dump 18?"}
    A1 -->|"no"| FAIL["<b>build fails</b>"]
    A1 -->|"yes"| C3["COPY initdb scripts"]

    P3 --> C1

    classDef bad fill:#3a2028,stroke:#a34456,color:#ffd9df
    class FAIL bad
```

**Why PostgreSQL 18 and not 16:** upstream Pagila's dump uses `uuidv7()`, sets
`transaction_timeout`, and emits the `\restrict` psql meta-command. All three are PG18-era
artefacts and abort initdb on 16 or 17. Matching the dump's target is cheaper and more honest
than patching upstream SQL at build time.

**Why clang is needed:** `pg_config --configure` reports `LLVM_CONFIG=/usr/lib/llvmNN/…` and
PGXS builds JIT bitcode unconditionally. `make with_llvm=no` does **not** work — PGXS's
`Makefile.global` overrides the command-line variable. The major version is derived from
`pg_config`, so bumping the base image does not silently break the extension build.

---

## 2. Initdb execution order

Scripts run once, in lexical order, on an **empty** data directory. Any failure after the
Pagila scripts leaves a database that looks populated but has no roles — the single most
confusing first-run state, which is why `DEPLOYMENT.md` §6 checks all four conditions.

```mermaid
sequenceDiagram
    autonumber
    participant E as docker-entrypoint
    participant P as psql / bash
    participant D as pagila DB

    E->>P: 10-pagila-schema.sql
    P->>D: CREATE SCHEMA legacy, public types, tables, views
    E->>P: 11-pagila-data.sql
    P->>D: 1000 films, 16 044 rentals, 16 044 payments …
    E->>P: 20-roles.sh
    P->>D: CREATE ROLE pagila_ro / pagila_app + settings + grants
    E->>P: 30-app-schema.sql
    P->>D: CREATE SCHEMA app + 11 tables + grants
    E->>P: 40-rag.sql
    P->>D: CREATE EXTENSION vector + rag_* tables
    Note over E,D: database system is ready to accept connections
```

| Script | Depends on | Failure symptom |
|---|---|---|
| `10` / `11` | nothing | `films = 0` |
| `20-roles.sh` | `$PAGILA_RO_PASSWORD`, `$PAGILA_APP_PASSWORD` | `roles = 0`; often `bad interpreter: /bin/bash^M` (CRLF) |
| `30-app-schema.sql` | `20` (for the grants) | `app tables = 0`; services cannot audit or store sessions |
| `40-rag.sql` | pgvector in the image | `CREATE EXTENSION` error; `USE_RAG=Y` would degrade to static digest |

`.gitattributes` forces LF for `*.sh`, and the Dockerfile also runs `sed -i 's/\r$//'` on
`20-roles.sh`, because CRLF from a Windows checkout is a real and silent failure mode here.

---

## 3. Privilege map — the core of the design

Two roles, one capability each, with **no overlap**. This is what makes "MCP is the only path
to the data" true at the database level rather than by convention.

```mermaid
flowchart TB
    subgraph roles["roles"]
        RO["<b>pagila_ro</b><br/>default_transaction_read_only = on<br/>statement_timeout 15s"]
        APP["<b>pagila_app</b><br/>search_path = app"]
    end

    subgraph public["schema public — analytics"]
        P1["film · rental · payment"]
        P2["customer · staff · store"]
        P3["actor · film_actor · category …"]
    end

    subgraph apps["schema app — operational"]
        A1["app_user · auth_magic_link<br/>auth_session"]
        A2["audit_log<br/><i>INSERT + SELECT only</i>"]
        A3["rate_counter · query_cache<br/>dashboard"]
        A4["rag_* · query_memory"]
    end

    RO -->|"SELECT"| P1
    RO -->|"SELECT"| P2
    RO -->|"SELECT"| P3
    RO -.->|"<b>no grant</b>"| apps

    APP -->|"CRUD"| A1
    APP -->|"INSERT/SELECT"| A2
    APP -->|"CRUD"| A3
    APP -->|"CRUD"| A4
    APP -.->|"<b>no grant</b>"| public

    classDef store fill:#1b2431,stroke:#3d4b60,color:#dfe6f1
    class A1,A2,A3,A4 store
```

| Role | Used by | Can read analytics? | Can write? |
|---|---|---|---|
| `pagila_ro` | **MCP only** | Yes — `SELECT` on `public` | **No**, on any object |
| `pagila_app` | **agent** (sessions, audit, quotas) and MCP (audit, rate limits) | **No** — no grant on `public` | Only in schema `app` |

`audit_log` has `INSERT` and `SELECT` but no `UPDATE` or `DELETE`, so the audit trail is
append-only **by grant**. An application that can rewrite its own audit trail cannot answer
"what did the agent do?".

---

## 4. Who touches which table

```mermaid
flowchart LR
    subgraph agent["agent (pagila_app)"]
        AG1["magic_link.py"]
        AG2["session.py"]
        AG3["store.py"]
    end
    subgraph mcp["mcp (pagila_ro + pagila_app)"]
        MC1["schema_digest.py<br/><i>catalogue reads</i>"]
        MC2["audit.py"]
        MC3["db.fetch"]
    end

    T1[("app.app_user")]
    T2[("app.auth_magic_link")]
    T3[("app.auth_session")]
    T4[("app.audit_log")]
    T5[("app.rate_counter")]
    T6[("app.dashboard")]
    T7[("public.*")]

    AG1 --> T2
    AG2 --> T3
    AG3 --> T4
    AG3 --> T5
    AG3 --> T6

    MC1 -->|"information_schema<br/>pg_constraint"| T7
    MC2 --> T4
    MC3 -->|"SELECT only"| T7

    classDef tbl fill:#1b2431,stroke:#3d4b60,color:#dfe6f1
    class T1,T2,T3,T4,T5,T6,T7 tbl
```

| Table | Written by | Read by |
|---|---|---|
| `app_user` | agent (`magic_link.consume` upsert) | agent (`session.lookup`) |
| `auth_magic_link` | agent (`issue`) | agent (`consume`) — atomic single-use |
| `auth_session` | agent (`create`, `revoke`) | agent (`lookup`) |
| `audit_log` | agent + MCP | operator (psql); never updated |
| `rate_counter` | agent + MCP | same services |
| `dashboard` | agent (`save_dashboard`) | agent (`get_dashboard`, ownership-checked) |
| `rag_*`, `query_memory` | agent ingest (future) | agent retriever (future) |
| `public.*` | **nobody** | MCP via `pagila_ro` only |

---

## 5. Schema `app` — table relationships

```mermaid
erDiagram
    app_user ||--o{ auth_session : "has"
    app_user ||--o{ dashboard : "owns"
    app_user ||--o{ query_memory : "provenance"
    rag_corpus_version ||--o{ rag_document : "contains"
    rag_document ||--o{ rag_chunk : "split into"

    app_user {
        uuid user_id PK
        text email
        timestamptz created_at
        timestamptz last_login_at
    }
    auth_magic_link {
        uuid id PK
        text email
        bytea token_hash
        timestamptz expires_at
        timestamptz used_at
    }
    auth_session {
        bytea sid PK
        uuid user_id FK
        timestamptz expires_at
        timestamptz revoked_at
    }
    audit_log {
        bigserial id PK
        text request_id
        text event
        text sql
        bytea sql_hash
        text error_code
    }
    rate_counter {
        text bucket_key PK
        timestamptz window_start PK
        integer hits
    }
    dashboard {
        uuid id PK
        uuid user_id FK
        text html
        timestamptz expires_at
    }
```

Notes that matter for operations:

- `auth_magic_link.token_hash` and `auth_session.sid` are **hashes**. A table dump cannot be
  replayed as a login.
- `rate_counter` is keyed `(bucket_key, window_start)` so the atomic upsert is a single row
  per bucket per window — no read-modify-write race between replicas.
- `dashboard` and `auth_magic_link` are bounded by `expires_at`; a prune job removes them.
- `query_memory.reviewed` defaults to `false`, and unreviewed rows are never retrieved — a
  stored question→SQL pair is a *persistent* prompt-injection surface.

---

## 6. Volume and the `statement_timeout` boundary

| Object | Rows | Why it matters |
|---|---|---|
| `public.film` | 1 000 | Digest uses `reltuples`, not `COUNT(*)` |
| `public.inventory` | ~4 581 | One row per physical copy — not one per film |
| `public.rental` | 16 044 | High-volume: `SELECT *` is refused by the guard |
| `public.payment` | 16 044 | The revenue table |
| `public.customer` | 599 | |

Row volume is **not** the limit here — query shape is. Three independent bounds enforce that:

```mermaid
flowchart LR
    Q["generated SELECT"] --> G["sql_guard<br/>LIMIT injection + clamp"]
    G --> R["pagila_ro<br/>default_transaction_read_only"]
    R --> T["statement_timeout 15s<br/>idle_in_transaction 30s<br/>lock_timeout 5s"]
    T --> OK["bounded result"]

    classDef bound fill:#2a2a1c,stroke:#8a7b2c,color:#f7ecc0
    class G,R,T bound
```

A `42501` (insufficient_privilege) or `25006` (read_only_sql_transaction) from any of these is
mapped by MCP onto the same **terminal** policy refusal the AST guard produces — never onto a
repairable error, because there is nothing to "fix".

---

## 7. Changing things safely

| If you change… | Also update / check |
|---|---|
| Base PostgreSQL version | Pagila dump compatibility (build asserts pg_dump 18); pgvector LLVM derivation |
| `20-roles.sh` grants | `DEPLOYMENT.md` §6.4 checks; `guard_selftest.py` still passes; `tests/unit/test_sql_guard.py` unaffected |
| `30-app-schema.sql` | `agent/app/store.py`, `agent/app/auth/*`, `mcp/app/audit.py` column lists |
| `audit_log` grants | Append-only is a stated requirement — do not add `UPDATE`/`DELETE` for `pagila_app` |
| `40-rag.sql` dimensions | `EMBEDDING_DIM` must match `vector(1024)`; `RAG_CORPUS_MISMATCH` guards it |
| Anything after initdb has run | `Kubernetes deployment down -v` is required — initdb only runs on an empty data directory |
