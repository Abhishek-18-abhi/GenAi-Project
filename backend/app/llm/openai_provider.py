from collections.abc import AsyncIterator

from .base import LLMProvider, Usage


class OpenAI(LLMProvider):
    endpoint = "https://api.openai.com/v1/chat/completions"

    async def stream(
        self, system: str, prompt: str, usage: Usage
    ) -> AsyncIterator[str]:
        body = {
            "model": self.model,
            "stream": True,
            "stream_options": {"include_usage": True},
            "max_completion_tokens": 900,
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
