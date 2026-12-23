import asyncio
from collections.abc import AsyncIterator
from contextlib import aclosing

import httpx

from .base import GatewayUnavailable, LLMProvider, Usage


class OpenAI(LLMProvider):
    endpoint = "https://api.openai.com/v1/chat/completions"

    async def stream(
        self, system: str, prompt: str, usage: Usage
    ) -> AsyncIterator[str]:
        body = {
            "model": self.model,
            "stream": True,
            "stream_options": {"include_usage": True},
            "max_completion_tokens": self.max_tokens,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
        }
        async for event in self.events(
            self.endpoint,
            {"Authorization": "Bearer " + self.key},
            body,
        ):
            if event.get("usage"):
                usage.tokens += event["usage"]["total_tokens"]
            for choice in event.get("choices", []):
                if value := choice["delta"].get("content"):
                    yield value


class Gateway(OpenAI):
    endpoint = "https://ai-gateway.vercel.sh/v1/chat/completions"
    default_model = "google/gemini-3.1-flash-lite"
    max_tokens = 400
    cite_first = True
    first_timeout = 0.8
    total_timeout = 20

    async def stream(
        self, system: str, prompt: str, usage: Usage
    ) -> AsyncIterator[str]:
        if not self.key:
            raise GatewayUnavailable
        clock = asyncio.get_running_loop().time
        deadline = clock() + self.total_timeout
        for attempt in range(2):
            emitted = False
            try:
                async with aclosing(super().stream(system, prompt, usage)) as stream:
                    while True:
                        remaining = deadline - clock()
                        timeout = (
                            remaining if emitted else min(self.first_timeout, remaining)
                        )
                        async with asyncio.timeout(timeout):
                            part = await anext(stream, None)
                        if part is None:
                            if not emitted:
                                raise GatewayUnavailable
                            return
                        emitted = True
                        yield part
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                if status not in (408, 429) and status < 500:
                    raise GatewayUnavailable from None
            except (httpx.TransportError, TimeoutError):
                pass
            except (ValueError, RuntimeError, KeyError, TypeError, AttributeError):
                # Malformed response or an error event. Never forward provider text.
                raise GatewayUnavailable from None
            if emitted or attempt or clock() >= deadline:
                raise GatewayUnavailable
            if usage.reserve_retry:
                await usage.reserve_retry()
