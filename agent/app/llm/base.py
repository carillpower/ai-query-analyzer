# SPDX-License-Identifier: LicenseRef-B-Query-Source-Available-1.0
# Copyright (c) 2026 Shahril Kamaruzzaman
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Protocol

log = logging.getLogger(__name__)


class ProviderUnavailable(RuntimeError):
    pass


@dataclass
class LLMResponse:






    text: str
    provider: str
    model: str


    input_tokens: int = 0
    output_tokens: int = 0
    raw: dict[str, Any] = field(default_factory=dict)


class LLMProvider(Protocol):







    name: str
    model: str

    async def complete(self, messages: list[dict[str, str]], *, max_tokens: int = 1024) -> LLMResponse:






        ...

    async def health(self) -> bool:

        ...


_JSON_BLOCK = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)


def extract_json(text: str) -> dict[str, Any] | None:





    if not text:
        return None
    candidates: list[str] = []

    fenced = _JSON_BLOCK.findall(text)
    candidates.extend(fenced)
    candidates.append(text)


    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        candidates.append(text[start : end + 1])

    for candidate in candidates:
        candidate = candidate.strip()
        if not candidate:
            continue
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            continue
    return None
