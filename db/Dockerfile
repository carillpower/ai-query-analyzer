# SPDX-License-Identifier: LicenseRef-B-Query-Source-Available-1.0
# Copyright (c) 2026 Shahril Kamaruzzaman
ARG PG_VERSION=18

FROM postgres:${PG_VERSION}-alpine AS pgvector-build

ARG PGVECTOR_VERSION=v1.0.0

RUN set -eu; \
    LLVM_MAJOR="$(pg_config --configure | tr ' ' '\n' | grep -o 'llvm[0-9][0-9]*' | head -1 | sed 's/^llvm//')"; \
    test -n "${LLVM_MAJOR}"; \
    echo "building pgvector against LLVM ${LLVM_MAJOR}"; \
    apk add --no-cache --virtual .build-deps git build-base "clang${LLVM_MAJOR}" "llvm${LLVM_MAJOR}" "llvm${LLVM_MAJOR}-dev"; \
    git clone --depth 1 --branch ${PGVECTOR_VERSION} https://github.com/pgvector/pgvector.git /tmp/pgvector; \
    cd /tmp/pgvector; \
    make -j"$(nproc)"; \
    make install DESTDIR=/pgvector-out

FROM postgres:${PG_VERSION}-alpine

ARG PAGILA_REPO=xzilla/pagila
ARG PAGILA_COMMIT=fc7a86771a7ff213597139942f1f57c36125d37d

COPY --from=pgvector-build /pgvector-out/ /

RUN apk add --no-cache curl \
 && curl -fsSL -o /docker-entrypoint-initdb.d/10-pagila-schema.sql \
      "https://raw.githubusercontent.com/${PAGILA_REPO}/${PAGILA_COMMIT}/pagila-schema.sql" \
 && curl -fsSL -o /docker-entrypoint-initdb.d/11-pagila-data.sql \
      "https://raw.githubusercontent.com/${PAGILA_REPO}/${PAGILA_COMMIT}/pagila-data.sql" \
 && test -s /docker-entrypoint-initdb.d/10-pagila-schema.sql \
 && test -s /docker-entrypoint-initdb.d/11-pagila-data.sql \
 && grep -q 'Dumped by pg_dump version 18' /docker-entrypoint-initdb.d/10-pagila-schema.sql

COPY initdb/20-roles.sh       /docker-entrypoint-initdb.d/20-roles.sh
COPY initdb/30-app-schema.sql /docker-entrypoint-initdb.d/30-app-schema.sql
COPY initdb/40-rag.sql        /docker-entrypoint-initdb.d/40-rag.sql

RUN chmod +x /docker-entrypoint-initdb.d/20-roles.sh \
 && sed -i 's/\r$//' /docker-entrypoint-initdb.d/20-roles.sh

HEALTHCHECK --interval=10s --timeout=5s --start-period=40s --retries=10 \
  CMD pg_isready -U "${POSTGRES_USER:-postgres}" -d "${POSTGRES_DB:-pagila}" || exit 1
