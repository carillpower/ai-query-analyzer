-- SPDX-License-Identifier: LicenseRef-B-Query-Source-Available-1.0
-- Copyright (c) 2026 Shahril Kamaruzzaman
CREATE SCHEMA IF NOT EXISTS app;


CREATE TABLE app.app_user (
    user_id       uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    email         text        NOT NULL,
    created_at    timestamptz NOT NULL DEFAULT now(),
    last_login_at timestamptz,
    CONSTRAINT app_user_email_not_blank CHECK (length(btrim(email)) > 0)
);

CREATE UNIQUE INDEX app_user_email_lower_key ON app.app_user (lower(email));


CREATE TABLE app.auth_magic_link (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    email        text        NOT NULL,
    token_hash   bytea       NOT NULL,
    expires_at   timestamptz NOT NULL,
    used_at      timestamptz,
    requested_ip inet,
    created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX auth_magic_link_token_hash_key ON app.auth_magic_link (token_hash);
CREATE INDEX auth_magic_link_email_idx ON app.auth_magic_link (lower(email), created_at DESC);

CREATE INDEX auth_magic_link_live_idx ON app.auth_magic_link (expires_at) WHERE used_at IS NULL;


CREATE TABLE app.auth_session (
    sid          bytea PRIMARY KEY,
    user_id      uuid NOT NULL REFERENCES app.app_user (user_id) ON DELETE CASCADE,
    created_at   timestamptz NOT NULL DEFAULT now(),
    expires_at   timestamptz NOT NULL,
    last_seen_at timestamptz NOT NULL DEFAULT now(),
    revoked_at   timestamptz,
    user_agent   text
);
CREATE INDEX auth_session_user_idx ON app.auth_session (user_id);
CREATE INDEX auth_session_live_idx ON app.auth_session (expires_at) WHERE revoked_at IS NULL;



CREATE TABLE app.audit_log (
    id          bigserial PRIMARY KEY,
    request_id  text,
    user_id     uuid,
    provider    text,
    event       text        NOT NULL,
    sql         text,
    sql_hash    bytea,
    error_code  text,
    row_count   integer,
    duration_ms integer,
    detail      jsonb,
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX audit_log_created_idx ON app.audit_log (created_at DESC);
CREATE INDEX audit_log_user_idx    ON app.audit_log (user_id, created_at DESC);
CREATE INDEX audit_log_error_idx   ON app.audit_log (error_code, created_at DESC)
    WHERE error_code IS NOT NULL;
CREATE INDEX audit_log_request_idx ON app.audit_log (request_id);


CREATE TABLE app.query_cache (
    cache_key  text PRIMARY KEY,
    payload    jsonb       NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL
);
CREATE INDEX query_cache_expiry_idx ON app.query_cache (expires_at);




CREATE TABLE app.rate_counter (
    bucket_key  text        NOT NULL,
    window_start timestamptz NOT NULL,
    hits        integer     NOT NULL DEFAULT 0,
    PRIMARY KEY (bucket_key, window_start)
);
CREATE INDEX rate_counter_window_idx ON app.rate_counter (window_start);




CREATE TABLE app.dashboard (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id     uuid REFERENCES app.app_user (user_id) ON DELETE CASCADE,
    request_id  text,
    question    text        NOT NULL,
    html        text        NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now(),
    expires_at  timestamptz NOT NULL
);
CREATE INDEX dashboard_user_idx ON app.dashboard (user_id, created_at DESC);
CREATE INDEX dashboard_expiry_idx ON app.dashboard (expires_at);


GRANT USAGE ON SCHEMA app TO pagila_app;

GRANT SELECT, INSERT, UPDATE                 ON app.app_user        TO pagila_app;
GRANT SELECT, INSERT, UPDATE                 ON app.auth_magic_link TO pagila_app;
GRANT SELECT, INSERT, UPDATE                 ON app.auth_session    TO pagila_app;


GRANT SELECT, INSERT                         ON app.audit_log       TO pagila_app;
GRANT USAGE,  SELECT                         ON SEQUENCE app.audit_log_id_seq TO pagila_app;

GRANT SELECT, INSERT, UPDATE, DELETE         ON app.query_cache     TO pagila_app;
GRANT SELECT, INSERT, UPDATE, DELETE         ON app.rate_counter    TO pagila_app;
GRANT SELECT, INSERT, DELETE                 ON app.dashboard       TO pagila_app;


REVOKE ALL ON ALL TABLES IN SCHEMA app FROM pagila_ro;
