from collections.abc import AsyncIterator

from .base import LLMProvider, Usage


class Anthropic(LLMProvider):
    async def stream(
        self, system: str, prompt: str, usage: Usage
    ) -> AsyncIterator[str]:
        body = {
            "model": self.model,
            "system": system,
            "messages": [{"role": "user", "content": prompt}],
            "stream": True,
            "max_tokens": 900,
        }
        headers = {"x-api-key": self.key, "anthropic-version": "2023-06-01"}
        async for event in self.events(
            "https://api.anthropic.com/v1/messages", headers, body
        ):
            if event["type"] == "message_start":
                usage.tokens += event["message"]["usage"]["input_tokens"]
            if event["type"] == "message_delta":
                usage.tokens += event["usage"]["output_tokens"]
            if event["type"] == "content_block_delta" and "text" in event["delta"]:
                yield event["delta"]["text"]
