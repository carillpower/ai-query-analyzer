-- SPDX-License-Identifier: LicenseRef-B-Query-Source-Available-1.0
-- Copyright (c) 2026 Shahril Kamaruzzaman
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE app.rag_corpus_version (
    id              serial PRIMARY KEY,
    schema_version  text        NOT NULL,
    embedding_model text        NOT NULL,
    embedding_dim   integer     NOT NULL,
    content_hash    bytea       NOT NULL,
    built_at        timestamptz NOT NULL DEFAULT now(),
    is_active       boolean     NOT NULL DEFAULT false
);


CREATE UNIQUE INDEX rag_corpus_one_active ON app.rag_corpus_version (is_active)
    WHERE is_active;

CREATE TABLE app.rag_document (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    corpus_version_id integer NOT NULL REFERENCES app.rag_corpus_version (id) ON DELETE CASCADE,
    source_path       text    NOT NULL,
    kind              text    NOT NULL,
    title             text    NOT NULL,
    content_hash      bytea   NOT NULL,
    created_at        timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX rag_document_version_idx ON app.rag_document (corpus_version_id);
CREATE UNIQUE INDEX rag_document_path_key ON app.rag_document (corpus_version_id, source_path);

CREATE TABLE app.rag_chunk (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id uuid    NOT NULL REFERENCES app.rag_document (id) ON DELETE CASCADE,
    ordinal     integer NOT NULL,
    text        text    NOT NULL,
    token_count integer NOT NULL,
    embedding   vector(1024) NOT NULL,


    tsv         tsvector GENERATED ALWAYS AS (to_tsvector('english', text)) STORED
);
CREATE INDEX rag_chunk_document_idx ON app.rag_chunk (document_id);
CREATE INDEX rag_chunk_tsv_idx      ON app.rag_chunk USING gin (tsv);



CREATE TABLE app.query_memory (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    question        text    NOT NULL,
    question_hash   bytea   NOT NULL,
    sql             text    NOT NULL,
    sql_hash        bytea   NOT NULL,
    embedding       vector(1024) NOT NULL,
    schema_version  text    NOT NULL,
    provenance_user uuid REFERENCES app.app_user (user_id) ON DELETE SET NULL,



    reviewed        boolean NOT NULL DEFAULT false,
    use_count       integer NOT NULL DEFAULT 0,
    last_used_at    timestamptz,
    created_at      timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX query_memory_question_hash_key ON app.query_memory (question_hash);
CREATE INDEX query_memory_reviewed_idx ON app.query_memory (reviewed) WHERE reviewed;


GRANT SELECT, INSERT, UPDATE, DELETE ON app.rag_corpus_version TO pagila_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON app.rag_document       TO pagila_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON app.rag_chunk          TO pagila_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON app.query_memory       TO pagila_app;
GRANT USAGE, SELECT ON SEQUENCE app.rag_corpus_version_id_seq  TO pagila_app;

REVOKE ALL ON ALL TABLES IN SCHEMA app FROM pagila_ro;
