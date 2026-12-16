"""Google GenAI SDK wrapper with batching, exponential backoff, and fallback."""

import asyncio
from collections.abc import AsyncIterator
import hashlib
import logging
import math
import re
from typing import Literal

from google import genai
from google.genai import types

from app.config import Settings
from app.services.retrieval import l2_normalize, tokenize

logger = logging.getLogger(__name__)


def _hash_feature(feature: str, vec: list[float], dim: int, weight: float) -> None:
    digest = hashlib.sha256(feature.encode("utf-8")).digest()
    bucket = int.from_bytes(digest[:4], "big") % dim
    sign = 1.0 if digest[4] % 2 == 0 else -1.0
    vec[bucket] += sign * weight


def _deterministic_fallback_embedding(text: str, dim: int) -> list[float]:
    """Produce a subword + stem + bigram semantic projection vector when Gemini API key is unset."""
    vec = [0.0] * dim
    terms = tokenize(text)
    for idx, token in enumerate(terms):
        rarity_boost = 1.0 + 0.35 * math.log1p(len(token))
        _hash_feature(f"w:{token}", vec, dim, 1.5 * rarity_boost)
        if len(token) >= 5:
            _hash_feature(f"s:{token[:5]}", vec, dim, 1.05)
        if len(token) >= 4:
            padded = f"<{token}>"
            for i in range(len(padded) - 2):
                _hash_feature(f"c:{padded[i : i + 3]}", vec, dim, 0.35)
        if idx + 1 < len(terms):
            _hash_feature(f"b:{token}_{terms[idx + 1]}", vec, dim, 1.15)
    # Also retain numeric/equation fragments like "k=60" or "768"
    for num in re.findall(r"[a-z]{1,4}=\d+|\d+(?:\.\d+)?", text.lower()):
        _hash_feature(f"n:{num}", vec, dim, 1.6)
    return l2_normalize(vec)


class GeminiAIClient:
    """Thin resilient wrapper over google-genai Interactions and Embeddings APIs."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        raw_key = settings.gemini_api_key.strip()
        is_placeholder = raw_key.lower().startswith("your_")
        self._client: genai.Client | None = (
            genai.Client(api_key=raw_key)
            if raw_key and not is_placeholder
            else None
        )

    @property
    def is_configured(self) -> bool:
        """Return True if a Gemini API key is configured."""
        return self._client is not None

    async def _with_retry(self, fn, *args, max_attempts: int = 4, **kwargs):
        """Run blocking SDK call in a worker thread with exponential backoff."""
        delay = 1.5
        last_exc: Exception | None = None
        for attempt in range(1, max_attempts + 1):
            try:
                return await asyncio.to_thread(fn, *args, **kwargs)
            except Exception as exc:  # pragma: no cover - network error path
                last_exc = exc
                msg = str(exc).lower()
                retryable = any(
                    marker in msg
                    for marker in ("429", "rate", "resource_exhausted", "temporarily", "timeout")
                )
                if not retryable or attempt == max_attempts:
                    raise
                logger.warning("Gemini API retry %d/%d after error: %s", attempt, max_attempts, exc)
                await asyncio.sleep(delay)
                delay *= 2.0
        raise last_exc  # type: ignore[misc]

    async def embed_texts(
        self,
        texts: list[str],
        task_type: Literal["RETRIEVAL_DOCUMENT", "RETRIEVAL_QUERY"] = "RETRIEVAL_DOCUMENT",
    ) -> list[list[float]]:
        """Embed a batch of texts using gemini-embedding-001 with MRL L2 normalization."""
        if not texts:
            return []

        if self._client is None:
            return [
                _deterministic_fallback_embedding(text, self.settings.embedding_dimension)
                for text in texts
            ]

        vectors: list[list[float]] = []
        batch_size = 24
        for start in range(0, len(texts), batch_size):
            batch = texts[start : start + batch_size]
            response = await self._with_retry(
                self._client.models.embed_content,
                model=self.settings.gemini_embedding_model,
                contents=batch,
                config=types.EmbedContentConfig(
                    task_type=task_type,
                    output_dimensionality=self.settings.embedding_dimension,
                ),
            )
            for item in response.embeddings:
                vectors.append(l2_normalize(list(item.values)))

        return vectors

    async def generate_text(
        self,
        prompt: str,
        system_instruction: str,
        model: str | None = None,
        temperature: float = 0.2,
    ) -> tuple[str, str]:
        """Generate a complete response via the Interactions API."""
        chosen_model = model or self.settings.gemini_model
        if self._client is None:
            raise RuntimeError("GEMINI_API_KEY is not configured.")

        interaction = await self._with_retry(
            self._client.interactions.create,
            model=chosen_model,
            system_instruction=system_instruction,
            generation_config={"temperature": temperature},
            input=prompt,
        )
        return (interaction.output_text or "").strip(), chosen_model

    async def stream_text(
        self,
        prompt: str,
        system_instruction: str,
        model: str | None = None,
        temperature: float = 0.2,
    ) -> AsyncIterator[str]:
        """Stream incremental text deltas via the Interactions API."""
        chosen_model = model or self.settings.gemini_model
        if self._client is None:
            raise RuntimeError("GEMINI_API_KEY is not configured.")

        queue: asyncio.Queue[str | Exception | None] = asyncio.Queue()
        loop = asyncio.get_running_loop()

        def _consume_stream() -> None:
            try:
                assert self._client is not None
                stream = self._client.interactions.create(
                    model=chosen_model,
                    system_instruction=system_instruction,
                    generation_config={"temperature": temperature},
                    input=prompt,
                    stream=True,
                )
                for event in stream:
                    if getattr(event, "event_type", None) == "step.delta":
                        delta = getattr(event, "delta", None)
                        if getattr(delta, "type", None) == "text" and getattr(delta, "text", None):
                            loop.call_soon_threadsafe(queue.put_nowait, delta.text)
            except Exception as exc:  # pragma: no cover
                loop.call_soon_threadsafe(queue.put_nowait, exc)
            finally:
                loop.call_soon_threadsafe(queue.put_nowait, None)

        task = asyncio.create_task(asyncio.to_thread(_consume_stream))
        try:
            while True:
                item = await queue.get()
                if item is None:
                    break
                if isinstance(item, Exception):
                    raise item
                yield item
        finally:
            await task
