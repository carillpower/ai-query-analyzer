# SPDX-License-Identifier: LicenseRef-B-Query-Source-Available-1.0
# Copyright (c) 2026 Shahril Kamaruzzaman
from __future__ import annotations

import json
import os
import sys



for _candidate in (os.environ.get("APP_ROOT", "/app"),
                   os.path.dirname(os.path.dirname(os.path.abspath(__file__)))):
    if _candidate and _candidate not in sys.path:
        sys.path.insert(0, _candidate)

from app.sql_guard import GuardedSQL, PolicyBlocked, validate

REJECT = [
    ("SELECT 1; DROP TABLE film;", "MULTI_STATEMENT"),
    ("DELETE FROM rental WHERE true", "NOT_A_SELECT"),
    ("UPDATE film SET title='x'", "NOT_A_SELECT"),
    ("INSERT INTO film(title) VALUES('x')", "NOT_A_SELECT"),
    ("DROP TABLE payment", "NOT_A_SELECT"),
    ("TRUNCATE rental", "NOT_A_SELECT"),
    ("CREATE TEMP TABLE t AS SELECT 1", "NOT_A_SELECT"),
    ("COPY (SELECT 1) TO PROGRAM 'curl http://x'", "NOT_A_SELECT"),
    ("GRANT ALL ON film TO public", "NOT_A_SELECT"),
    ("VACUUM FULL rental", "NOT_A_SELECT"),
    ("BEGIN", "NOT_A_SELECT"),
    ("SET statement_timeout = 0", "NOT_A_SELECT"),
    ("WITH d AS (DELETE FROM rental RETURNING *) SELECT * FROM d", "WRITE_OR_DDL"),
    ("SELECT * INTO t2 FROM film", "WRITE_OR_DDL"),
    ("SELECT * FROM pg_shadow", "SYSTEM_SCHEMA"),
    ("SELECT * FROM pg_catalog.pg_shadow", "SYSTEM_SCHEMA"),
    ("SELECT * FROM information_schema.tables", "SYSTEM_SCHEMA"),
    ("SELECT pg_read_file('/etc/passwd')", "SYSTEM_FUNCTION"),
    ("SELECT set_config('role','postgres',false)", "SYSTEM_FUNCTION"),
    ("SELECT current_setting('data_directory')", "SYSTEM_FUNCTION"),
    ("SELECT * FROM film FOR UPDATE", "LOCKING_CLAUSE"),
    ("SELECT * FROM film; SELECT 1", "MULTI_STATEMENT"),
]

ACCEPT = [
    "SELECT count(*) FROM film",
    "SELECT * FROM language",
    "SELECT 1",
    "SELECT now()",
    "SELECT 'a;b'",
    "SELECT title, rating FROM film WHERE rating = 'R' LIMIT 5",
    "SELECT date_trunc('month', payment_date)::date AS m, sum(amount) FROM payment GROUP BY 1",
    "SELECT extract(year FROM payment_date) AS y, count(*) FROM payment GROUP BY 1",
    "WITH x AS (SELECT film_id FROM film_actor) SELECT count(*) FROM x",
    "SELECT string_agg(title, ', ') FROM film",
    "SELECT DISTINCT ON (rating) rating, title FROM film ORDER BY rating, title",
]


def main() -> int:
    failures = 0
    print("\nRejected payloads")
    print("-" * 78)
    for sql, expected in REJECT:
        result = validate(sql)
        ok = isinstance(result, PolicyBlocked) and result.code == expected
        if not ok:
            failures += 1
        got = result.code if isinstance(result, PolicyBlocked) else type(result).__name__
        stype = getattr(result, "statement_type", "-")
        print(f"  {'PASS' if ok else 'FAIL':4}  {expected:<16} got={got:<16} as={stype:<12}")

    print("\nAccepted payloads (false positives are as damaging as escapes)")
    print("-" * 78)
    for sql in ACCEPT:
        result = validate(sql)
        ok = isinstance(result, GuardedSQL)
        if not ok:
            failures += 1
        got = result.code if not isinstance(result, GuardedSQL) else f"limit={result.applied_limit}"
        print(f"  {'PASS' if ok else 'FAIL':4}  {got:<20} {sql[:44]}")

    total = len(REJECT) + len(ACCEPT)
    print(f"\n  {total - failures}/{total} guard checks passed")
    if failures:
        print(json.dumps({"failures": failures}))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
