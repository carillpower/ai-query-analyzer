# SPDX-License-Identifier: LicenseRef-B-Query-Source-Available-1.0
# Copyright (c) 2026 Shahril Kamaruzzaman
from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_FAIL_MODES = ("closed", "open")


class Settings(BaseSettings):














    model_config = SettingsConfigDict(env_prefix="", extra="ignore")

    env: str = Field(default="dev", alias="ENV")
    log_level: str = Field(default="INFO", alias="LOG_LEVEL")


    db_host: str = Field(default="db", alias="DB_HOST")
    db_port: int = Field(default=5432, alias="DB_PORT")
    db_name: str = Field(default="pagila", alias="DB_NAME")
    db_user: str = Field(default="pagila_app", alias="DB_USER")
    db_password: str = Field(alias="DB_PASSWORD")
    db_pool_min: int = Field(default=1, alias="DB_POOL_MIN")
    db_pool_max: int = Field(default=8, alias="DB_POOL_MAX")


    mcp_url: str = Field(default="http://mcp:8000/mcp", alias="MCP_URL")
    mcp_bearer_token: str = Field(alias="MCP_BEARER_TOKEN")
    mcp_timeout_seconds: float = Field(default=40.0, alias="MCP_TIMEOUT_SECONDS")


    agent_host: str = Field(default="0.0.0.0", alias="AGENT_HOST")
    agent_port: int = Field(default=8080, alias="AGENT_PORT")
    session_secret: str = Field(alias="SESSION_SECRET")
    session_ttl_hours: int = Field(default=8, alias="SESSION_TTL_HOURS")
    cookie_secure: bool = Field(default=False, alias="COOKIE_SECURE")
    magic_link_ttl_minutes: int = Field(default=10, alias="MAGIC_LINK_TTL_MINUTES")
    public_base_url: str = Field(default="http://127.0.0.1:8080", alias="PUBLIC_BASE_URL")


    access_config_path: str = Field(default="/etc/agent/access.yaml", alias="ACCESS_CONFIG_PATH")
    access_reload_seconds: int = Field(default=30, alias="ACCESS_RELOAD_SECONDS")
    access_fail_mode: Literal["closed", "open"] = Field(default="closed", alias="ACCESS_FAIL_MODE")


    smtp_host: str = Field(default="", alias="SMTP_HOST")
    smtp_port: int = Field(default=587, alias="SMTP_PORT")
    smtp_user: str = Field(default="", alias="SMTP_USER")
    smtp_pass: str = Field(default="", alias="SMTP_PASS")
    smtp_from: str = Field(default="", alias="SMTP_FROM")
    smtp_timeout_seconds: float = Field(default=20.0, alias="SMTP_TIMEOUT_SECONDS")


    deepseek_api_key: str = Field(default="", alias="DEEPSEEK_API_KEY")
    deepseek_model: str = Field(default="deepseek-flash", alias="DEEPSEEK_MODEL")
    deepseek_base_url: str = Field(default="https://api.deepseek.com/v1", alias="DEEPSEEK_BASE_URL")
    bedrock_region: str = Field(default="ap-southeast-1", alias="BEDROCK_REGION")
    bedrock_model: str = Field(
        default="anthropic.claude-3-5-sonnet-20240620-v1:0", alias="BEDROCK_MODEL"
    )
    bedrock_max_tokens: int = Field(default=2048, alias="BEDROCK_MAX_TOKENS")
    llm_timeout_seconds: float = Field(default=60.0, alias="LLM_TIMEOUT_SECONDS")


    max_iterations: int = Field(default=8, alias="AGENT_MAX_ITERATIONS")
    max_wall_seconds: int = Field(default=90, alias="AGENT_MAX_WALL_SECONDS")
    rate_limit_ask_per_min: int = Field(default=10, alias="RATE_LIMIT_ASK_PER_MIN")
    daily_asks_default: int = Field(default=200, alias="DAILY_ASKS_DEFAULT")


    result_cache_ttl_seconds: int = Field(default=60, alias="RESULT_CACHE_TTL_SECONDS")
    schema_cache_ttl_seconds: int = Field(default=300, alias="SCHEMA_CACHE_TTL_SECONDS")


    use_rag: Literal["Y", "N"] = Field(default="N", alias="USE_RAG")
    rag_memory_enabled: Literal["Y", "N"] = Field(default="N", alias="RAG_MEMORY_ENABLED")
    embedding_provider: Literal["bedrock", "deterministic"] = Field(
        default="bedrock", alias="EMBEDDING_PROVIDER"
    )
    embedding_model: str = Field(default="amazon.titan-embed-text-v2:0", alias="EMBEDDING_MODEL")
    embedding_dim: int = Field(default=1024, alias="EMBEDDING_DIM")
    embedding_timeout_ms: int = Field(default=3000, alias="EMBEDDING_TIMEOUT_MS")
    rag_top_k: int = Field(default=8, alias="RAG_TOP_K")
    rag_min_results: int = Field(default=3, alias="RAG_MIN_RESULTS")
    rag_min_score: float = Field(default=0.30, alias="RAG_MIN_SCORE")
    rag_hybrid_alpha: float = Field(default=0.6, alias="RAG_HYBRID_ALPHA")


    @field_validator("db_password", "session_secret", "mcp_bearer_token")
    @classmethod
    def _required_secret(cls, v: str) -> str:

        if not v or not v.strip():
            raise ValueError("must be non-empty; run scripts/Kubernetes deployment")
        return v

    @field_validator("use_rag", "rag_memory_enabled", mode="before")
    @classmethod
    def _strict_yn(cls, v: object, info) -> str:





        text = str(v).strip().upper() if v is not None else ""
        if text not in ("Y", "N"):
            raise ValueError(
                f"{info.field_name} must be exactly 'Y' or 'N' (got {v!r}). "
                "This is strict on purpose: a wrong mode should fail at startup."
            )
        return text

    @model_validator(mode="after")
    def _smtp_consistency(self) -> "Settings":










        if not self.email_enabled:
            return self
        if self.smtp_from and self.smtp_user and self.smtp_from.lower() != self.smtp_user.lower():
            raise ValueError(
                f"SMTP_FROM ({self.smtp_from}) must equal SMTP_USER ({self.smtp_user}). "
                "Gmail will otherwise rewrite or reject the message."
            )
        return self

    @property
    def rag_enabled(self) -> bool:

        return self.use_rag == "Y"

    @property
    def email_enabled(self) -> bool:





        return bool(self.smtp_host and self.smtp_user and self.smtp_pass)

    @property
    def deepseek_enabled(self) -> bool:

        return bool(self.deepseek_api_key)


@lru_cache
def get_settings() -> Settings:

    return Settings()
