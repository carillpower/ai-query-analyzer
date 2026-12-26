# SPDX-License-Identifier: LicenseRef-B-Query-Source-Available-1.0
# Copyright (c) 2026 Shahril Kamaruzzaman
from functools import lru_cache

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):







    model_config = SettingsConfigDict(env_prefix="", extra="ignore")



    db_host: str = Field(default="db", alias="DB_HOST")
    db_port: int = Field(default=5432, alias="DB_PORT")
    db_name: str = Field(default="pagila", alias="DB_NAME")
    db_user: str = Field(default="pagila_ro", alias="DB_USER")
    db_password: str = Field(alias="DB_PASSWORD")



    db_app_user: str = Field(default="pagila_app", alias="DB_APP_USER")
    db_app_password: str = Field(alias="DB_APP_PASSWORD")

    db_pool_min: int = Field(default=2, alias="DB_POOL_MIN")
    db_pool_max: int = Field(default=10, alias="DB_POOL_MAX")
    statement_timeout_ms: int = Field(default=15_000, alias="STATEMENT_TIMEOUT_MS")


    mcp_host: str = Field(default="0.0.0.0", alias="MCP_HOST")
    mcp_port: int = Field(default=8000, alias="MCP_PORT")

    mcp_bearer_token: str = Field(alias="MCP_BEARER_TOKEN")


    query_max_rows: int = Field(default=500, alias="QUERY_MAX_ROWS")
    query_hard_row_cap: int = Field(default=5000, alias="QUERY_HARD_ROW_CAP")
    query_max_sql_chars: int = Field(default=12_000, alias="QUERY_MAX_SQL_CHARS")
    query_max_depth: int = Field(default=12, alias="QUERY_MAX_DEPTH")


    rate_limit_per_min: int = Field(default=60, alias="RATE_LIMIT_MCP_PER_MIN")


    schema_version: str = Field(default="pagila-1", alias="SCHEMA_VERSION")
    log_level: str = Field(default="INFO", alias="LOG_LEVEL")
    env: str = Field(default="dev", alias="ENV")

    @field_validator("db_password", "mcp_bearer_token", "db_app_password")
    @classmethod
    def _non_empty(cls, v: str) -> str:





        if not v or not v.strip():
            raise ValueError("must be a non-empty secret; check Kubernetes Secret configuration")
        return v

    @field_validator("db_pool_max")
    @classmethod
    def _pool_sane(cls, v: int, info) -> int:

        if v < 1:
            raise ValueError("DB_POOL_MAX must be >= 1")
        return v


@lru_cache
def get_settings() -> Settings:

    return Settings()
