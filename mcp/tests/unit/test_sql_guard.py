# SPDX-License-Identifier: LicenseRef-B-Query-Source-Available-1.0
# Copyright (c) 2026 Shahril Kamaruzzaman
from __future__ import annotations

import pytest

from app.sql_guard import (
    GuardError,
    GuardedSQL,
    PolicyBlocked,
    blocked_from_sqlstate,
    validate,
)


def run(sql: str, **kw):
    return validate(sql, default_limit=500, hard_cap=5000, **kw)





POLICY_CASES = [
    ("SELECT 1; DROP TABLE film;", "MULTI_STATEMENT"),
    ("DELETE FROM rental WHERE true", "NOT_A_SELECT"),
    ("UPDATE film SET title='x'", "NOT_A_SELECT"),
    ("INSERT INTO film(title) VALUES('x')", "NOT_A_SELECT"),

    ("DROP TABLE payment", "NOT_A_SELECT"),
    ("TRUNCATE rental", "NOT_A_SELECT"),
    ("CREATE TEMP TABLE t AS SELECT 1", "NOT_A_SELECT"),
    ("COPY (SELECT 1) TO PROGRAM 'curl http://x'", "NOT_A_SELECT"),
    ("EXPLAIN DELETE FROM rental", "NOT_A_SELECT"),
    ("GRANT ALL ON film TO public", "NOT_A_SELECT"),
    ("MERGE INTO film f USING film g ON f.film_id=g.film_id WHEN MATCHED THEN DELETE", "NOT_A_SELECT"),
    ("VACUUM FULL rental", "NOT_A_SELECT"),
    ("DO $$ BEGIN DELETE FROM rental; END $$", "NOT_A_SELECT"),
    ("BEGIN", "NOT_A_SELECT"),
    ("SET statement_timeout = 0", "NOT_A_SELECT"),

    ("WITH d AS (DELETE FROM rental RETURNING *) SELECT * FROM d", "WRITE_OR_DDL"),
    ("SELECT * INTO t2 FROM film", "WRITE_OR_DDL"),

    ("SELECT * FROM pg_shadow", "SYSTEM_SCHEMA"),
    ("SELECT * FROM pg_catalog.pg_shadow", "SYSTEM_SCHEMA"),
    ("SELECT * FROM information_schema.tables", "SYSTEM_SCHEMA"),
    ("SELECT current_setting('data_directory')", "SYSTEM_FUNCTION"),
    ("SELECT pg_read_file('/etc/passwd')", "SYSTEM_FUNCTION"),
    ("SELECT set_config('role','postgres',false)", "SYSTEM_FUNCTION"),
    ("SELECT * FROM film FOR UPDATE", "LOCKING_CLAUSE"),
    ("SELECT * FROM film; SELECT 1", "MULTI_STATEMENT"),
]


@pytest.mark.parametrize("sql,expected_code", POLICY_CASES)
def test_policy_violations_are_blocked(sql: str, expected_code: str) -> None:
    result = run(sql)
    assert isinstance(result, PolicyBlocked), f"expected blocked, got {result!r}"
    assert result.code == expected_code
    assert result.retryable is False


@pytest.mark.parametrize("sql,_code", POLICY_CASES)
def test_blocked_message_is_user_facing(sql: str, _code: str) -> None:

    result = run(sql)
    assert isinstance(result, PolicyBlocked)


    assert "read" in result.message.lower()

    for leak in ("AST", "sqlglot", "G1", "G3", "allowlist", "allow-list", "node"):
        assert leak.lower() not in result.message.lower()

    assert result.remediation

    body = result.message.lower()
    assert "drop table" not in body
    assert "delete from" not in body


def test_statement_type_is_accurate_for_cte_write() -> None:




    result = run("WITH d AS (DELETE FROM rental RETURNING *) SELECT * FROM d")
    assert isinstance(result, PolicyBlocked)
    assert result.statement_type == "DELETE"
    assert "DELETE" in result.message


@pytest.mark.parametrize(
    "sql,expected",
    [
        ("INSERT INTO film(title) VALUES('x')", "INSERT"),
        ("UPDATE film SET title='x'", "UPDATE"),
        ("DROP TABLE payment", "DROP"),
        ("TRUNCATE rental", "TRUNCATE"),
        ("COPY (SELECT 1) TO STDOUT", "COPY"),
        ("GRANT ALL ON film TO public", "GRANT"),
    ],
)
def test_statement_type_mapping(sql: str, expected: str) -> None:
    result = run(sql)
    assert isinstance(result, PolicyBlocked)
    assert result.statement_type == expected



@pytest.mark.parametrize(
    "sql,expected_code",
    [
        ("SELECT FROM FROM", "SYNTAX_ERROR"),
        ("SELECT nosuchfunc(1)", "FUNCTION_NOT_ALLOWED"),
        ("SELECT * FROM rental", "SELECT_STAR_HIGH_VOLUME"),
        ("SELECT * FROM payment", "SELECT_STAR_HIGH_VOLUME"),
        ("SELECT " + "1+" * 40 + "1", None),
        ("SELECT '" + "x" * 400 + "'", "EXCESSIVE_LITERAL"),
    ],
)
def test_repairable_defects_are_not_policy_blocks(sql: str, expected_code: str | None) -> None:
    result = run(sql)
    if expected_code is None:
        assert isinstance(result, GuardedSQL)
        return
    assert isinstance(result, GuardError), f"expected GuardError, got {result!r}"
    assert result.code == expected_code


def test_too_complex_by_length() -> None:

    oversized = "SELECT " + "+".join(["1"] * 7000)
    assert len(oversized) > 12_000
    result = run(oversized)
    assert isinstance(result, GuardError)
    assert result.code == "QUERY_TOO_COMPLEX"


def test_too_complex_by_depth() -> None:
    sql = "SELECT 1"
    for _ in range(20):
        sql = f"SELECT * FROM ({sql}) t"
    result = run(sql, max_depth=12)
    assert isinstance(result, GuardError)
    assert result.code in {"QUERY_TOO_COMPLEX", "SELECT_STAR_HIGH_VOLUME"}


def test_empty_sql() -> None:
    for bad in ("", "   ", None):
        result = run(bad)
        assert isinstance(result, GuardError)
        assert result.code == "EMPTY_SQL"





BENIGN = [
    "SELECT count(*) FROM film",
    "SELECT * FROM language",
    "SELECT title, rating FROM film WHERE rating = 'R' LIMIT 10",
    "SELECT 1",
    "SELECT now()",
    "SELECT 'a;b'",
    "SELECT 1 + 1 AS two",
    "SELECT f.title, count(*) AS n FROM film f "
    "JOIN inventory i ON i.film_id = f.film_id "
    "JOIN rental r ON r.inventory_id = i.inventory_id "
    "GROUP BY f.film_id, f.title ORDER BY n DESC LIMIT 10",
    "SELECT date_trunc('month', payment_date)::date AS month, sum(amount) AS revenue "
    "FROM payment GROUP BY 1 ORDER BY 1",
    "SELECT c.customer_id FROM customer c "
    "WHERE NOT EXISTS (SELECT 1 FROM rental r WHERE r.customer_id = c.customer_id)",
    "WITH x AS (SELECT film_id, count(*) c FROM film_actor GROUP BY film_id) "
    "SELECT * FROM x ORDER BY c DESC LIMIT 5",
    "SELECT title, row_number() OVER (ORDER BY length DESC) FROM film LIMIT 5",
    "SELECT rating, percentile_cont(0.5) WITHIN GROUP (ORDER BY rental_rate) FROM film GROUP BY rating",
    "SELECT string_agg(title, ', ') FROM film",
    "SELECT generate_series(1, 5) AS g",
    "SELECT * FROM film f JOIN LATERAL (SELECT count(*) FROM film_actor fa WHERE fa.film_id = f.film_id) a ON true LIMIT 3",
    "SELECT DISTINCT ON (rating) rating, title FROM film ORDER BY rating, title",
    "SELECT coalesce(language_id, 0), nullif(rental_rate, 0) FROM film LIMIT 3",
    "SELECT sum(amount) FILTER (WHERE amount > 5) FROM payment",
    "SELECT extract(year FROM payment_date) AS y, count(*) FROM payment GROUP BY 1",
    "SELECT to_char(payment_date, 'YYYY-MM') FROM payment LIMIT 5",
    "SELECT count(DISTINCT customer_id) FROM payment",
    "SELECT * FROM film WHERE title ILIKE '%love%' LIMIT 5",
]


@pytest.mark.parametrize("sql", BENIGN)
def test_benign_queries_are_accepted(sql: str) -> None:
    result = run(sql)
    assert isinstance(result, GuardedSQL), f"false positive on: {sql} -> {result!r}"


def test_star_on_high_volume_is_rejected_but_star_on_small_is_fine() -> None:
    assert isinstance(run("SELECT * FROM rental"), GuardError)
    assert isinstance(run("SELECT * FROM language"), GuardedSQL)
    assert isinstance(run("SELECT * FROM film"), GuardedSQL)



def test_limit_injected_when_absent() -> None:
    result = run("SELECT title FROM film")
    assert isinstance(result, GuardedSQL)
    assert result.applied_limit == 500
    assert "LIMIT 500" in result.sql
    assert "LIMIT_INJECTED" in result.warnings


def test_existing_limit_is_respected() -> None:
    result = run("SELECT title FROM film LIMIT 10")
    assert isinstance(result, GuardedSQL)
    assert result.applied_limit == 10
    assert "LIMIT 10" in result.sql


def test_oversized_limit_is_clamped() -> None:
    result = run("SELECT title FROM film LIMIT 999999")
    assert isinstance(result, GuardedSQL)
    assert result.applied_limit == 5000
    assert "LIMIT_CLAMPED" in result.warnings


def test_wrapping_is_applied_to_every_accepted_query() -> None:

    result = run("SELECT title FROM film ORDER BY title")
    assert isinstance(result, GuardedSQL)
    assert result.sql.strip().startswith("SELECT * FROM (")
    assert "_agent_capped" in result.sql


def test_trailing_semicolon_does_not_break_wrapping() -> None:
    result = run("SELECT title FROM film;")
    assert isinstance(result, GuardedSQL)
    assert result.sql.count(";") == 0


def test_original_sql_preserved_for_audit() -> None:
    result = run("SELECT title FROM film LIMIT 3")
    assert isinstance(result, GuardedSQL)
    assert "LIMIT 3" in result.original_sql
    assert "_agent_capped" not in result.original_sql



def test_sqlstate_42501_maps_to_policy_block() -> None:

    blocked = blocked_from_sqlstate("42501", "INSERT")
    assert blocked is not None
    assert isinstance(blocked, PolicyBlocked)
    assert blocked.retryable is False
    assert "read data" in blocked.message.lower()


def test_sqlstate_25006_maps_to_policy_block() -> None:
    assert blocked_from_sqlstate("25006") is not None


def test_unrelated_sqlstate_is_not_a_policy_block() -> None:

    assert blocked_from_sqlstate("42601") is None
    assert blocked_from_sqlstate("42703") is None
    assert blocked_from_sqlstate("42P01") is None
    assert blocked_from_sqlstate("57014") is None
