"""Google GenAI SDK wrapper with batching, timeouts, retries, circuit breaker, and model checks."""

import asyncio
from collections.abc import AsyncIterator
import hashlib
import logging
import math
import re
import time
from typing import Any, Literal

from google import genai
from google.genai import types

from app.config import Settings
from app.services.retrieval import l2_normalize, tokenize

logger = logging.getLogger(__name__)


class CircuitOpenError(RuntimeError):
    """Raised when the Gemini circuit breaker is open after repeated failures."""


class CircuitBreaker:
    """Thread-safe / async-safe circuit breaker guarding outbound Gemini API calls."""

    def __init__(self, failure_threshold: int = 4, cooldown_seconds: float = 60.0) -> None:
        self.failure_threshold = max(1, failure_threshold)
        self.cooldown_seconds = max(1.0, cooldown_seconds)
        self._failures = 0
        self._opened_at: float | None = None
        self._last_error: str = ""

    @property
    def state(self) -> Literal["closed", "open", "half_open"]:
        if self._opened_at is None:
            return "closed"
        if (time.monotonic() - self._opened_at) >= self.cooldown_seconds:
            return "half_open"
        return "open"

    @property
    def retry_after_seconds(self) -> int:
        if self._opened_at is None:
            return 0
        remaining = self.cooldown_seconds - (time.monotonic() - self._opened_at)
        return max(0, int(math.ceil(remaining)))

    def before_call(self) -> None:
        cur_state = self.state
        if cur_state == "open":
            raise CircuitOpenError(
                f"AI circuit breaker open ({self._last_error or 'repeated failures'}); retry in {self.retry_after_seconds}s."
            )

    def record_success(self) -> None:
        self._failures = 0
        self._opened_at = None
        self._last_error = ""

    def record_failure(self, exc: Exception) -> None:
        self._failures += 1
        self._last_error = f"{type(exc).__name__}: {str(exc)[:160]}"
        if self._failures >= self.failure_threshold or self._opened_at is not None:
            self._opened_at = time.monotonic()

    def snapshot(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "consecutive_failures": self._failures,
            "retry_after_seconds": self.retry_after_seconds,
            "last_error": self._last_error,
        }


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

    provider_name = "gemini"

    def __init__(self, settings: Settings, retry_base_delay: float = 1.0) -> None:
        self.settings = settings
        self.retry_base_delay = retry_base_delay
        raw_key = settings.gemini_api_key.strip()
        is_placeholder = raw_key.lower().startswith("your_")
        self._client: genai.Client | None = (
            genai.Client(api_key=raw_key)
            if raw_key and not is_placeholder
            else None
        )
        self._circuit = CircuitBreaker(
            failure_threshold=settings.gemini_circuit_failure_threshold,
            cooldown_seconds=settings.gemini_circuit_cooldown_seconds,
        )
        self._model_health_cache: dict[str, Any] | None = None
        self._model_health_checked_at: float = 0.0

    @property
    def is_configured(self) -> bool:
        """Return True if a Gemini API key is configured."""
        return self._client is not None

    @property
    def circuit_state(self) -> dict[str, Any]:
        """Expose current circuit-breaker telemetry."""
        return self._circuit.snapshot()

    async def validate_models(self, force: bool = False) -> dict[str, Any]:
        """Validate configured LLM, fast, and embedding model IDs against Gemini API."""
        if self._client is None:
            return {
                "provider": self.provider_name,
                "checked": False,
                "valid": False,
                "status": "unconfigured",
                "issues": ["Gemini API key is not configured; local fallback model is active."],
                "models": {
                    "llm_model": {"id": self.settings.gemini_model, "ok": False},
                    "fast_model": {"id": self.settings.gemini_fast_model, "ok": False},
                    "embedding_model": {"id": self.settings.gemini_embedding_model, "ok": False},
                },
                "circuit": self.circuit_state,
            }

        now = time.monotonic()
        if (
            not force
            and self._model_health_cache is not None
            and (now - self._model_health_checked_at) < 120.0
        ):
            cached = dict(self._model_health_cache)
            cached["circuit"] = self.circuit_state
            return cached

        checks = [
            ("llm_model", self.settings.gemini_model),
            ("fast_model", self.settings.gemini_fast_model),
            ("embedding_model", self.settings.gemini_embedding_model),
        ]
        results: dict[str, Any] = {}
        issues: list[str] = []

        async def _probe(role: str, model_id: str) -> None:
            try:
                info = await asyncio.wait_for(
                    asyncio.to_thread(self._client.models.get, model=model_id),  # type: ignore[union-attr]
                    timeout=min(8.0, self.settings.gemini_request_timeout_seconds),
                )
                resolved_name = str(getattr(info, "name", None) or model_id)
                results[role] = {"id": model_id, "resolved": resolved_name, "ok": True}
            except Exception as exc:
                err_msg = str(exc)[:180]
                logger.warning("Gemini model validation failed for %s=%s: %s", role, model_id, exc)
                results[role] = {"id": model_id, "ok": False, "error": err_msg}
                issues.append(f"{role} ({model_id}): {err_msg}")

        await asyncio.gather(*(_probe(role, mid) for role, mid in checks))
        report = {
            "checked": True,
            "valid": len(issues) == 0,
            "status": "ok" if not issues else "invalid_models",
            "issues": issues,
            "models": results,
            "circuit": self.circuit_state,
        }
        self._model_health_cache = report
        self._model_health_checked_at = now
        return report

    async def _with_retry(self, fn, *args, max_attempts: int = 4, **kwargs):
        """Run blocking SDK call in a worker thread with timeout, retries, backoff, and circuit breaker."""
        self._circuit.before_call()
        delay = max(0.01, self.retry_base_delay)
        last_exc: Exception | None = None
        timeout = max(0.1, self.settings.gemini_request_timeout_seconds)

        for attempt in range(1, max_attempts + 1):
            try:
                res = await asyncio.wait_for(asyncio.to_thread(fn, *args, **kwargs), timeout=timeout)
                self._circuit.record_success()
                return res
            except Exception as exc:
                last_exc = exc
                msg = str(exc).lower()
                is_timeout = isinstance(exc, (TimeoutError, asyncio.TimeoutError))
                retryable = is_timeout or any(
                    marker in msg
                    for marker in (
                        "429",
                        "502",
                        "503",
                        "504",
                        "rate",
                        "resource_exhausted",
                        "temporarily",
                        "timeout",
                        "timed out",
                        "unavailable",
                    )
                )
                if not retryable or attempt == max_attempts:
                    self._circuit.record_failure(exc)
                    raise
                logger.warning(
                    "Gemini API retry %d/%d after error (%s): %s",
                    attempt,
                    max_attempts,
                    type(exc).__name__,
                    exc,
                )
                await asyncio.sleep(delay)
                delay *= 2.0
        if last_exc is not None:
            self._circuit.record_failure(last_exc)
            raise last_exc
        raise RuntimeError("Unexpected retry exit without result")

    async def embed_texts_with_status(
        self,
        texts: list[str],
        task_type: Literal["RETRIEVAL_DOCUMENT", "RETRIEVAL_QUERY"] = "RETRIEVAL_DOCUMENT",
    ) -> tuple[list[list[float]], bool, str]:
        """Embed texts and explicitly report (vectors, degraded, reason) if local fallback ran."""
        if not texts:
            return [], False, ""

        if self._client is None:
            return (
                [
                    _deterministic_fallback_embedding(text, self.settings.embedding_dimension)
                    for text in texts
                ],
                True,
                "AI embeddings unconfigured; using deterministic local projection vectors.",
            )

        vectors: list[list[float]] = []
        batch_size = 24
        try:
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
            return vectors, False, ""
        except Exception as exc:
            logger.warning(
                "Gemini embed_content failed (%s); falling back to local projection vectors: %s",
                type(exc).__name__,
                exc,
                exc_info=True,
            )
            return (
                [
                    _deterministic_fallback_embedding(text, self.settings.embedding_dimension)
                    for text in texts
                ],
                True,
                f"Embedding service failed ({type(exc).__name__}); using local fallback vectors.",
            )

    async def embed_texts(
        self,
        texts: list[str],
        task_type: Literal["RETRIEVAL_DOCUMENT", "RETRIEVAL_QUERY"] = "RETRIEVAL_DOCUMENT",
    ) -> list[list[float]]:
        """Embed a batch of texts using gemini-embedding-001 with MRL L2 normalization."""
        vectors, _, _ = await self.embed_texts_with_status(texts, task_type=task_type)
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
            raise RuntimeError("Gemini AI service is not configured.")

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
        """Stream incremental text deltas via the Interactions API with timeout & circuit guard."""
        chosen_model = model or self.settings.gemini_model
        if self._client is None:
            raise RuntimeError("Gemini AI service is not configured.")
        self._circuit.before_call()

        q: asyncio.Queue[str | Exception | None] = asyncio.Queue()
        loop = asyncio.get_running_loop()
        timeout = max(0.1, self.settings.gemini_request_timeout_seconds)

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
                        delta_text = getattr(delta, "text", None)
                        if getattr(delta, "type", None) == "text" and isinstance(delta_text, str) and delta_text:
                            loop.call_soon_threadsafe(q.put_nowait, delta_text)
            except Exception as exc:
                loop.call_soon_threadsafe(q.put_nowait, exc)
            finally:
                loop.call_soon_threadsafe(q.put_nowait, None)

        task = asyncio.create_task(asyncio.to_thread(_consume_stream))
        try:
            while True:
                item = await asyncio.wait_for(q.get(), timeout=timeout)
                if item is None:
                    self._circuit.record_success()
                    break
                if isinstance(item, Exception):
                    self._circuit.record_failure(item)
                    raise item
                yield item
        except TimeoutError as exc:
            self._circuit.record_failure(exc)
            raise TimeoutError(f"Gemini stream timed out after {timeout}s.") from exc
        except CircuitOpenError:
            raise
        except Exception as exc:
            self._circuit.record_failure(exc)
            raise
        finally:
            try:
                await asyncio.wait_for(task, timeout=2.0)
            except Exception as cleanup_exc:
                logger.debug("Stream worker cleanup wait: %s", cleanup_exc)
                task.cancel()

    async def ocr_page_image(self, image_bytes: bytes, mime_type: str = "image/png") -> str:
        """Transcribe text from a scanned PDF page image using Gemini Vision."""
        if self._client is None:
            raise RuntimeError("Gemini AI service is not configured.")
        part = types.Part.from_bytes(data=image_bytes, mime_type=mime_type)
        response = await self._with_retry(
            self._client.models.generate_content,
            model=self.settings.gemini_fast_model,
            contents=[
                part,
                "Transcribe all legible text, tables, and headings from this page image verbatim. "
                "Format tables using Markdown pipe syntax and preserve headings.",
            ],
        )
        return (getattr(response, "text", None) or "").strip()
