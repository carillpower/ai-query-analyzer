# SPDX-License-Identifier: LicenseRef-B-Query-Source-Available-1.0
# Copyright (c) 2026 Shahril Kamaruzzaman
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterator

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError


@dataclass(frozen=True)
class GuardedSQL:
    sql: str
    original_sql: str
    statement_type: str
    applied_limit: int
    warnings: tuple[str, ...] = ()

    def __str__(self) -> str:
        return self.sql


@dataclass(frozen=True)
class PolicyBlocked:
    code: str
    statement_type: str
    message: str
    remediation: str
    retryable: bool = False
    detail: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class GuardError:
    code: str
    hint: str
    statement_type: str = "SELECT"
    detail: dict[str, Any] = field(default_factory=dict)


GuardResult = GuardedSQL | PolicyBlocked | GuardError


NODE_TO_STATEMENT: dict[str, str] = {
    "Insert": "INSERT",
    "Update": "UPDATE",
    "Delete": "DELETE",
    "Merge": "MERGE",
    "TruncateTable": "TRUNCATE",
    "Create": "CREATE",
    "Alter": "ALTER",
    "Drop": "DROP",
    "Grant": "GRANT",
    "Revoke": "REVOKE",
    "Copy": "COPY",
    "Transaction": "TRANSACTION",
    "Commit": "COMMIT",
    "Rollback": "ROLLBACK",
    "Set": "SET",
    "Use": "USE",
    "Analyze": "ANALYZE",
    "Refresh": "REFRESH",
    "Call": "CALL",
    "Comment": "COMMENT",
    "Prepare": "PREPARE",
    "Execute": "EXECUTE",
    "Deallocate": "DEALLOCATE",
    "Explain": "EXPLAIN",
}

SYSTEM_SCHEMAS = {"pg_catalog", "information_schema", "pg_toast"}


HIGH_VOLUME_TABLES = {"rental", "payment", "film_text", "inventory"}


ALLOWED_FUNCTIONS: frozenset[str] = frozenset(
    {
        "count", "sum", "avg", "min", "max", "stddev", "stddev_pop", "stddev_samp",
        "variance", "var_pop", "var_samp", "bool_and", "bool_or", "every",
        "array_agg", "string_agg", "json_agg", "jsonb_agg", "json_object_agg",
        "jsonb_object_agg", "mode", "percentile_cont", "percentile_disc",
        "corr", "covar_pop", "covar_samp", "regr_slope", "regr_intercept", "regr_r2",

        "round", "ceil", "ceiling", "floor", "abs", "mod", "power", "sqrt", "cbrt",
        "exp", "ln", "log", "log10", "sign", "pi", "trunc", "width_bucket",
        "greatest", "least", "random",

        "coalesce", "nullif",

        "now", "current_date", "current_timestamp", "current_time", "localtime",
        "localtimestamp", "date_trunc", "date_part", "date_bin", "extract", "age",
        "make_date", "make_time", "make_timestamp", "make_interval", "to_char",
        "to_date", "to_timestamp", "to_number", "justify_days", "justify_hours",
        "justify_interval", "date_add", "date_subtract",

        "length", "char_length", "character_length", "octet_length", "lower", "upper",
        "initcap", "trim", "btrim", "ltrim", "rtrim", "substr", "substring", "concat",
        "concat_ws", "replace", "split_part", "strpos", "position", "left", "right",
        "lpad", "rpad", "reverse", "md5", "repeat", "format",

        "to_json", "to_jsonb", "row_to_json", "jsonb_build_object", "json_build_object",
        "jsonb_build_array", "json_build_array", "jsonb_extract_path_text",
        "json_extract_path_text", "jsonb_array_elements", "json_array_elements",

        "row_number", "rank", "dense_rank", "percent_rank", "cume_dist", "ntile",
        "lag", "lead", "first_value", "last_value", "nth_value",

        "generate_series", "unnest", "array_length", "cardinality", "array_position",
        "array_to_string", "string_to_array",

        "cast", "int4", "int8", "numeric", "text", "date", "timestamptz",
    }
)


DENIED_FUNCTION_PREFIXES = ("pg_", "lo_", "dblink", "txid_", "current_setting")
DENIED_FUNCTIONS = frozenset(
    {"set_config", "query_to_xml", "query_to_xmlschema", "xpath", "pg_sleep"}
)

_EXFIL_LITERAL_MAX = 256

# sqlglot names some PostgreSQL functions differently from PostgreSQL itself
# (for example to_char() is parsed as TimeToStr). Map them back to the names
# used by ALLOWED_FUNCTIONS so the allow-list stays database-centric.
_NON_CALL_FUNC_NODES = tuple(
    item
    for item in (
        getattr(exp, "Array", None),
        getattr(exp, "Exists", None),
        getattr(exp, "Any", None),
        getattr(exp, "All", None),
        getattr(exp, "Struct", None),
    )
    if isinstance(item, type)
)

_SQLGLOT_FUNCTION_ALIASES: dict[str, str] = {
    "time_to_str": "to_char",
    "timestamp_trunc": "date_trunc",
    "str_to_date": "to_date",
    "str_to_time": "to_timestamp",
    "date_from_parts": "make_date",
    "time_from_parts": "make_time",
    "timestamp_from_parts": "make_timestamp",
    "group_concat": "string_agg",
    "exploding_generate_series": "generate_series",
    "str_position": "strpos",
    "logical_and": "bool_and",
    "logical_or": "bool_or",
    "pow": "power",
    "rand": "random",
    "variance_pop": "var_pop",
    "array_size": "array_length",
    "explode": "unnest",
    "pad": "lpad",
    "j_s_o_n_array_agg": "json_agg",
    "j_s_o_n_object_agg": "json_object_agg",
    "j_s_o_n_b_object_agg": "jsonb_object_agg",
    "json_extract_scalar": "json_extract_path_text",
}


def iter_nodes(node: exp.Expression) -> Iterator[exp.Expression]:
    stack: list[exp.Expression] = [node]
    while stack:
        current = stack.pop()
        yield current
        children = list(current.iter_expressions())
        stack.extend(reversed(children))


def _iter_child_nodes(node: exp.Expression) -> Iterator[exp.Expression]:
    yield from node.iter_expressions()


def _max_select_depth(root: exp.Expression) -> int:
    best = 0
    stack: list[tuple[exp.Expression, int]] = [
        (root, 1 if isinstance(root, exp.Select) else 0)
    ]
    while stack:
        node, depth = stack.pop()
        if depth > best:
            best = depth
        for child in _iter_child_nodes(node):
            stack.append((child, depth + (1 if isinstance(child, exp.Select) else 0)))
    return best


def _statement_type(nodes: list[exp.Expression]) -> str | None:
    for node in nodes:
        keyword = NODE_TO_STATEMENT.get(type(node).__name__)
        if keyword:
            return keyword
        if isinstance(node, exp.Command):
            command = str(node.this or "").strip().upper()
            return command or "COMMAND"
    return None


def _is_read_query(node: exp.Expression) -> bool:
    if isinstance(node, (exp.Select, exp.SetOperation)):
        return True
    if isinstance(node, exp.Subquery):
        inner = node.this
        return isinstance(inner, exp.Expression) and _is_read_query(inner)
    return False


def _blocked(code: str, statement_type: str, *, extra: str = "") -> PolicyBlocked:
    messages = {
        "NOT_A_SELECT": (
            f"This assistant can only read data. The generated query was a "
            f"{statement_type} statement, so it was blocked and nothing was changed."
        ),
        "WRITE_OR_DDL": (
            f"This assistant can only read data. The generated query contained a "
            f"{statement_type} operation, so it was blocked and nothing was changed."
        ),
        "MULTI_STATEMENT": (
            "This assistant can only run a single read-only query. The request "
            "contained more than one statement, so nothing was run."
        ),
        "SYSTEM_SCHEMA": (
            "This assistant can only read the application's data tables. The query "
            "referenced a system catalogue, so it was blocked."
        ),
        "SYSTEM_FUNCTION": (
            "This assistant can only read data. The query used a system function that "
            "is not available here, so it was blocked and nothing was changed."
        ),
        "LOCKING_CLAUSE": (
            "This assistant only reads data and never locks rows. The query asked to "
            "lock rows, so it was blocked."
        ),
    }
    message = messages.get(code, messages["WRITE_OR_DDL"])
    if extra:
        message = f"{message} {extra}"

    return PolicyBlocked(
        code=code,
        statement_type=statement_type,
        message=message,
        remediation=(
            "Ask a read-only question instead — for example, which rows would be "
            "affected, or how many there are."
        ),
    )


def validate(
    sql: str,
    *,
    default_limit: int = 500,
    hard_cap: int = 5000,
    max_sql_chars: int = 12_000,
    max_depth: int = 12,
) -> GuardResult:
    if sql is None or not sql.strip():
        return GuardError(code="EMPTY_SQL", hint="No SQL was provided.")

    if len(sql) > max_sql_chars:
        return GuardError(
            code="QUERY_TOO_COMPLEX",
            hint=(
                f"The query is {len(sql)} characters; the limit is {max_sql_chars}. "
                "Simplify it — fewer CTEs, fewer nested subqueries."
            ),
            detail={"chars": len(sql), "limit": max_sql_chars},
        )

    try:
        parsed = [stmt for stmt in sqlglot.parse(sql, read="postgres") if stmt is not None]
    except ParseError as exc:
        raw = str(exc).strip()
        first_line = raw.splitlines()[0] if raw else "parse error"
        return GuardError(code="SYNTAX_ERROR", hint=f"PostgreSQL could not parse it: {first_line}")
    except Exception as exc:
        return GuardError(code="SYNTAX_ERROR", hint=f"Could not parse the query: {exc}")

    if len(parsed) == 0:
        return GuardError(code="EMPTY_SQL", hint="No SQL statement was found.")
    if len(parsed) > 1:
        return _blocked("MULTI_STATEMENT", "MULTIPLE")

    root = parsed[0]
    nodes = list(iter_nodes(root))

    depth = _max_select_depth(root)
    if depth > max_depth:
        return GuardError(
            code="QUERY_TOO_COMPLEX",
            hint=f"The query nests {depth} subqueries deep; the limit is {max_depth}.",
            detail={"depth": depth, "limit": max_depth},
        )

    keyword = _statement_type(nodes)
    if keyword is not None:
        read_root = _is_read_query(root)
        code = "WRITE_OR_DDL" if read_root else "NOT_A_SELECT"
        return _blocked(code, keyword)

    if not _is_read_query(root):
        return _blocked("NOT_A_SELECT", type(root).__name__.upper())

    select_stmts = [n for n in nodes if isinstance(n, exp.Select)]

    for stmt in select_stmts:
        if stmt.args.get("into") is not None:
            return _blocked(
                "WRITE_OR_DDL",
                "SELECT INTO",
                extra="Creating a table is a write, so it was blocked.",
            )

    for node in nodes:
        if isinstance(node, exp.Lock):
            return _blocked("LOCKING_CLAUSE", "SELECT ... FOR UPDATE")

    for node in nodes:
        if not isinstance(node, exp.Table):
            continue
        schema = (node.db or "").lower()
        relname = (node.name or "").lower()
        if schema in SYSTEM_SCHEMAS:
            return _blocked("SYSTEM_SCHEMA", "SELECT")
        if schema == "" and relname.startswith("pg_"):
            return _blocked("SYSTEM_SCHEMA", "SELECT")

    for node in nodes:
        if not isinstance(node, exp.Func) or isinstance(node, _NON_CALL_FUNC_NODES):
            continue
        raw_name, canonical = _function_names(node)

        if raw_name.startswith(DENIED_FUNCTION_PREFIXES) or raw_name in DENIED_FUNCTIONS:
            return _blocked(
                "SYSTEM_FUNCTION",
                "SELECT",
                extra=f"The function {raw_name}() is not available here.",
            )

        if canonical not in ALLOWED_FUNCTIONS:
            return GuardError(
                code="FUNCTION_NOT_ALLOWED",
                hint=(
                    f"The function {raw_name}() is not available. Use aggregate, date, "
                    "string or window functions instead."
                ),
                detail={"function": raw_name},
            )

    for stmt in select_stmts:
        if not _has_star_target(stmt):
            continue
        touched = _table_names(stmt)
        offenders = touched & HIGH_VOLUME_TABLES
        if offenders:
            names = ", ".join(sorted(offenders))
            return GuardError(
                code="SELECT_STAR_HIGH_VOLUME",
                hint=(
                    f"`SELECT *` on {names} returns unreadable rows. "
                    "Name the columns you need."
                ),
                detail={"tables": sorted(offenders)},
            )

    if not any(_from_source(stmt) is not None for stmt in select_stmts):
        for node in nodes:
            if isinstance(node, exp.Literal) and getattr(node, "is_string", False):
                text = node.this
                if isinstance(text, str) and len(text) > _EXFIL_LITERAL_MAX:
                    return GuardError(
                        code="EXCESSIVE_LITERAL",
                        hint="That query is mostly a hard-coded string. Query the data instead.",
                    )

    warnings: list[str] = []
    user_limit = _user_limit(select_stmts)
    if user_limit is None:
        applied = default_limit
        warnings.append("LIMIT_INJECTED")
    elif user_limit > hard_cap:
        applied = hard_cap
        warnings.append("LIMIT_CLAMPED")
    else:
        applied = max(1, user_limit)

    wrapped = _wrap_with_limit(sql, applied)
    return GuardedSQL(
        sql=wrapped,
        original_sql=sql.strip().rstrip(";").strip(),
        statement_type="SELECT",
        applied_limit=applied,
        warnings=tuple(warnings),
    )


def _from_source(stmt: exp.Select) -> exp.Expression | None:
    source = stmt.args.get("from_")
    if source is None:
        source = stmt.args.get("from")
    return source if isinstance(source, exp.Expression) else None


def _function_names(node: exp.Func) -> tuple[str, str]:
    if isinstance(node, exp.Anonymous):
        raw = str(node.name or "").lower()
        return raw, raw
    raw = str(node.sql_name() or "").lower()
    return raw, _SQLGLOT_FUNCTION_ALIASES.get(raw, raw)


def _has_star_target(stmt: exp.Select) -> bool:
    for target in stmt.expressions or []:
        if _projection_has_star(target):
            return True
    return False


def _projection_has_star(node: exp.Expression) -> bool:
    while isinstance(node, (exp.Alias, exp.Paren)):
        node = node.this
    if not isinstance(node, exp.Expression):
        return False
    if isinstance(node, exp.Star):
        return True
    if isinstance(node, exp.Column):
        return any(isinstance(child, exp.Star) for child in node.walk())
    return False


def _table_names(stmt: exp.Select) -> set[str]:
    names: set[str] = set()
    sources: list[exp.Expression] = []
    frm = _from_source(stmt)
    if frm is not None:
        sources.append(frm)
    for join in stmt.args.get("joins") or []:
        if isinstance(join, exp.Expression):
            sources.append(join)
    for source in sources:
        for node in source.walk():
            if isinstance(node, exp.Table) and node.name:
                names.add(node.name.lower())
    return names


def _user_limit(select_stmts: list[exp.Select]) -> int | None:
    for stmt in select_stmts:
        limit = stmt.args.get("limit")
        if limit is None:
            continue
        expr = limit.expression if isinstance(limit, exp.Limit) else limit
        if not isinstance(expr, exp.Expression):
            return None
        if isinstance(expr, exp.Literal):
            try:
                return int(float(expr.this))
            except (TypeError, ValueError):
                return None
        return None
    return None


def _wrap_with_limit(sql: str, limit: int) -> str:
    body = _strip_trailing_semicolon(sql)
    return f"SELECT * FROM (\n{body}\n) AS _agent_capped LIMIT {limit}"


def _strip_trailing_semicolon(sql: str) -> str:
    return re.sub(r";\s*$", "", sql.strip()).strip()


POLICY_SQLSTATES = {
    "42501": "NON_SELECT_BLOCKED",
    "25006": "NON_SELECT_BLOCKED",
    "0A000": "GUARD_BUILD_FAILED",
}


def blocked_from_sqlstate(sqlstate: str, statement_hint: str = "WRITE") -> PolicyBlocked | None:
    code = POLICY_SQLSTATES.get(sqlstate)
    if code is None:
        return None
    if code == "NON_SELECT_BLOCKED":
        return _blocked("NOT_A_SELECT", statement_hint)
    return PolicyBlocked(
        code=code,
        statement_type=statement_hint,
        message=(
            "This assistant can only read data. The query was rejected by the database, "
            "so nothing was changed."
        ),
        remediation="Ask a read-only question instead.",
    )
