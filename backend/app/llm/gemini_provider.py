from collections.abc import AsyncIterator

from .base import LLMProvider, Usage


class Gemini(LLMProvider):
    async def stream(
        self, system: str, prompt: str, usage: Usage
    ) -> AsyncIterator[str]:
        body = {
            "generationConfig": {"maxOutputTokens": 900},
            "system_instruction": {"parts": [{"text": system}]},
            "contents": [{"parts": [{"text": prompt}]}],
        }
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:streamGenerateContent?alt=sse"
        count = 0
        async for event in self.events(url, {"x-goog-api-key": self.key}, body):
            count = event.get("usageMetadata", {}).get("totalTokenCount", count)
            for candidate in event.get("candidates", []):
                for part in candidate.get("content", {}).get("parts", []):
                    if "text" in part and not part.get("thought"):
                        yield part["text"]
        usage.tokens += count
