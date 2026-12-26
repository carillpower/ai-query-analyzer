# SPDX-License-Identifier: LicenseRef-B-Query-Source-Available-1.0
# Copyright (c) 2026 Shahril Kamaruzzaman
from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import (
    BotoCoreError,
    ClientError,
    NoCredentialsError,
    PartialCredentialsError,
)

from app.config import Settings
from app.llm.base import LLMResponse, ProviderUnavailable

log = logging.getLogger(__name__)


class BedrockProvider:






    name = "bedrock"

    def __init__(self, settings: Settings) -> None:





        self.model = settings.bedrock_model
        self._region = settings.bedrock_region
        self._max_tokens = settings.bedrock_max_tokens
        self._client = boto3.client(
            "bedrock-runtime",
            region_name=settings.bedrock_region,

            config=Config(
                region_name=settings.bedrock_region,
                retries={"max_attempts": 3, "mode": "adaptive"},
                read_timeout=settings.llm_timeout_seconds,
                connect_timeout=10,
            ),
        )

    async def complete(
        self, messages: list[dict[str, str]], *, max_tokens: int = 1024
    ) -> LLMResponse:






        system, conversation = _split_system(messages)


        try:
            return await asyncio.to_thread(
                self._converse, system, conversation, max_tokens
            )
        except (NoCredentialsError, PartialCredentialsError) as exc:
            raise ProviderUnavailable(
                "AWS credentials are unavailable. Bedrock needs the container's service "
                "role, or AWS_PROFILE for local runs."
            ) from exc

    def _converse(
        self, system: str, conversation: list[dict[str, Any]], max_tokens: int
    ) -> LLMResponse:







        kwargs: dict[str, Any] = {
            "modelId": self.model,
            "messages": conversation,
            "inferenceConfig": {"maxTokens": max_tokens, "temperature": 0.0},
        }
        if system:
            kwargs["system"] = [{"text": system}]

        try:
            response = self._client.converse(**kwargs)
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "")
            if code in ("AccessDeniedException", "UnrecognizedClientException"):
                raise ProviderUnavailable(
                    f"Bedrock access denied in {self._region} for {self.model}. "
                    "Check the service role's bedrock:InvokeModel permission and the "
                    "model's region availability."
                ) from exc
            if code == "ThrottlingException":
                raise ProviderUnavailable("Bedrock is throttling; try again shortly.") from exc
            if code in ("ValidationException", "ResourceNotFoundException"):
                raise ProviderUnavailable(
                    f"Bedrock rejected model {self.model} in {self._region} ({code}). "
                    "The model may not be enabled for this account or region."
                ) from exc
            raise ProviderUnavailable(f"Bedrock error {code}") from exc
        except BotoCoreError as exc:
            raise ProviderUnavailable(f"Bedrock transport error: {exc}") from exc

        blocks = response.get("output", {}).get("message", {}).get("content", [])
        text = "".join(b.get("text", "") for b in blocks if isinstance(b, dict))
        usage = response.get("usage", {})
        return LLMResponse(
            text=text,
            provider=self.name,
            model=self.model,
            input_tokens=int(usage.get("inputTokens", 0) or 0),
            output_tokens=int(usage.get("outputTokens", 0) or 0),
            raw={"stopReason": response.get("stopReason")},
        )

    async def health(self) -> bool:





        try:
            await self.complete([{"role": "user", "content": "ping"}], max_tokens=8)
            return True
        except Exception:
            return False


def _split_system(messages: list[dict[str, str]]) -> tuple[str, list[dict[str, Any]]]:

    system_parts: list[str] = []
    conversation: list[dict[str, Any]] = []
    for message in messages:
        role = message.get("role")
        content = message.get("content", "")
        if role == "system":
            system_parts.append(content)
            continue
        if role not in ("user", "assistant"):
            continue
        conversation.append({"role": role, "content": [{"text": content}]})
    if not conversation:
        conversation = [{"role": "user", "content": [{"text": "ping"}]}]
    return "\n\n".join(system_parts), conversation
