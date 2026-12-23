"""Streaming model interface with usage reporting."""

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass

import httpx
from fastapi import HTTPException
from httpx_sse import aconnect_sse


@dataclass
class Usage:
    tokens: int = 0
    extractive: bool = False
    reserve_retry: Callable[[], Awaitable[None]] | None = None


class GatewayUnavailable(Exception):
    """Safe to answer with screened quotations instead."""


class LLMProvider(ABC):
    cite_first = False
    max_tokens = 900

    def __init__(self, model: str, key: str = "") -> None:
        self.model = model
        self.key = key

    @abstractmethod
    def stream(self, system: str, prompt: str, usage: Usage) -> AsyncIterator[str]: ...

    async def events(
        self, url: str, headers: dict, payload: dict
    ) -> AsyncIterator[dict]:
        if not self.key:
            raise HTTPException(503, "Model credentials missing.")
        async with (
            httpx.AsyncClient(timeout=120) as client,
            aconnect_sse(client, "POST", url, headers=headers, json=payload) as source,
        ):
            source.response.raise_for_status()
            async for event in source.aiter_sse():
                if event.data == "[DONE]":
                    break
                data = event.json()
                if "error" in data:
                    raise RuntimeError("Generation failed")
                yield data
