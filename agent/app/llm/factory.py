# SPDX-License-Identifier: LicenseRef-B-Query-Source-Available-1.0
# Copyright (c) 2026 Shahril Kamaruzzaman
from __future__ import annotations

import logging
from dataclasses import dataclass

from app.config import Settings
from app.llm.base import LLMProvider, ProviderUnavailable
from app.llm.bedrock import BedrockProvider
from app.llm.deepseek import DeepSeekProvider

log = logging.getLogger(__name__)


@dataclass
class ProviderStatus:






    name: str
    available: bool
    reason: str


class ProviderFactory:


    def __init__(self, settings: Settings) -> None:

        self._settings = settings
        self._cache: dict[str, LLMProvider] = {}
        self._status: dict[str, ProviderStatus] = {}

    def get(self, name: str) -> LLMProvider:






        name = (name or "").strip().lower()
        if name in self._cache:
            return self._cache[name]

        if name == "deepseek":
            if not self._settings.deepseek_enabled:
                raise ProviderUnavailable("DEEPSEEK_API_KEY is not configured")
            provider: LLMProvider = DeepSeekProvider(self._settings)
        elif name == "bedrock":
            provider = BedrockProvider(self._settings)
        else:
            raise ProviderUnavailable(f"unknown provider {name!r}")

        self._cache[name] = provider
        return provider

    async def probe_all(self) -> list[ProviderStatus]:

        statuses: list[ProviderStatus] = []

        if not self._settings.deepseek_enabled:
            statuses.append(
                ProviderStatus("deepseek", False, "DEEPSEEK_API_KEY is not set")
            )
        else:
            try:
                self.get("deepseek")
                statuses.append(ProviderStatus("deepseek", True, "configured"))
            except ProviderUnavailable as exc:
                statuses.append(ProviderStatus("deepseek", False, str(exc)))

        try:
            self.get("bedrock")
            statuses.append(
                ProviderStatus("bedrock", True, f"will use {self._settings.bedrock_region}")
            )
        except Exception as exc:
            statuses.append(ProviderStatus("bedrock", False, str(exc)))

        for status in statuses:
            log.info(
                "provider probe",
                extra={"fields": {"provider": status.name, "available": status.available,
                                  "reason": status.reason}},
            )
        self._status = {s.name: s for s in statuses}
        return statuses
