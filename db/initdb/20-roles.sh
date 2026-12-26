#!/bin/bash
# SPDX-License-Identifier: LicenseRef-B-Query-Source-Available-1.0
# Copyright (c) 2026 Shahril Kamaruzzaman

set -euo pipefail

: "${PAGILA_RO_PASSWORD:?PAGILA_RO_PASSWORD is required}"
: "${PAGILA_APP_PASSWORD:?PAGILA_APP_PASSWORD is required}"

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<EOSQL
CREATE ROLE pagila_ro LOGIN PASSWORD '${PAGILA_RO_PASSWORD}'
    NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;

ALTER ROLE pagila_ro SET default_transaction_read_only = on;
ALTER ROLE pagila_ro SET statement_timeout = '15s';
ALTER ROLE pagila_ro SET idle_in_transaction_session_timeout = '30s';
ALTER ROLE pagila_ro SET lock_timeout = '5s';
ALTER ROLE pagila_ro SET search_path = public;

GRANT USAGE  ON SCHEMA public TO pagila_ro;
GRANT SELECT ON ALL TABLES    IN SCHEMA public TO pagila_ro;
GRANT SELECT ON ALL SEQUENCES IN SCHEMA public TO pagila_ro;

CREATE ROLE pagila_app LOGIN PASSWORD '${PAGILA_APP_PASSWORD}'
    NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;

ALTER ROLE pagila_app SET default_transaction_read_only = off;
ALTER ROLE pagila_app SET statement_timeout = '15s';
ALTER ROLE pagila_app SET idle_in_transaction_session_timeout = '30s';
ALTER ROLE pagila_app SET lock_timeout = '5s';

ALTER ROLE pagila_app SET search_path = app;

REVOKE ALL ON DATABASE ${POSTGRES_DB} FROM PUBLIC;
GRANT CONNECT ON DATABASE ${POSTGRES_DB} TO pagila_ro, pagila_app;
EOSQL

echo "20-roles.sh: role grants applied"
