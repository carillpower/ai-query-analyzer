# SPDX-License-Identifier: LicenseRef-B-Query-Source-Available-1.0
# Copyright (c) 2026 Shahril Kamaruzzaman
from __future__ import annotations

import logging

from openai import APIConnectionError, APIStatusError, APITimeoutError, AsyncOpenAI

from app.config import Settings
from app.llm.base import LLMResponse, ProviderUnavailable

log = logging.getLogger(__name__)


class DeepSeekProvider:


    name = "deepseek"

    def __init__(self, settings: Settings) -> None:





        if not settings.deepseek_api_key:
            raise ProviderUnavailable("DEEPSEEK_API_KEY is not set")
        self.model = settings.deepseek_model
        self._timeout = settings.llm_timeout_seconds
        self._client = AsyncOpenAI(
            api_key=settings.deepseek_api_key,
            base_url=settings.deepseek_base_url,
            timeout=self._timeout,
            max_retries=1,
        )

    async def complete(
        self, messages: list[dict[str, str]], *, max_tokens: int = 1024
    ) -> LLMResponse:






        try:
            response = await self._client.chat.completions.create(
                model=self.model,
                messages=messages,
                max_tokens=max_tokens,
                temperature=0.0,
            )
        except APITimeoutError as exc:
            raise ProviderUnavailable("DeepSeek timed out") from exc
        except APIConnectionError as exc:
            raise ProviderUnavailable(f"DeepSeek unreachable: {exc}") from exc
        except APIStatusError as exc:
            raise ProviderUnavailable(f"DeepSeek returned {exc.status_code}") from exc

        choice = response.choices[0] if response.choices else None
        text = (choice.message.content if choice and choice.message else "") or ""
        usage = response.usage
        return LLMResponse(
            text=text,
            provider=self.name,
            model=self.model,
            input_tokens=getattr(usage, "prompt_tokens", 0) or 0,
            output_tokens=getattr(usage, "completion_tokens", 0) or 0,
        )

    async def health(self) -> bool:

        try:
            await self.complete([{"role": "user", "content": "ping"}], max_tokens=1)
            return True
        except Exception:
            return False
