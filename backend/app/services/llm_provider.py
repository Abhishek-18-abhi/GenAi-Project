"""Selectable multi-provider LLM interface (Gemini, Claude, Ollama)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
import json
import logging
from typing import Any, Literal, Protocol, runtime_checkable

import httpx

from app.config import Settings
from app.services.llm_client import (
    CircuitBreaker,
    CircuitOpenError,
    GeminiAIClient,
    _deterministic_fallback_embedding,
)

logger = logging.getLogger(__name__)


@runtime_checkable
class BaseLLMProvider(Protocol):
    """Unified async LLM + embedding interface across providers."""

    provider_name: str
    settings: Settings

    @property
    def is_configured(self) -> bool: ...

    @property
    def circuit_state(self) -> dict[str, Any]: ...

    async def validate_models(self, force: bool = False) -> dict[str, Any]: ...

    async def generate_text(
        self,
        prompt: str,
        system_instruction: str,
        model: str | None = None,
        temperature: float = 0.2,
    ) -> tuple[str, str]: ...

    def stream_text(
        self,
        prompt: str,
        system_instruction: str,
        model: str | None = None,
        temperature: float = 0.2,
    ) -> AsyncIterator[str]: ...

    async def embed_texts(
        self,
        texts: list[str],
        task_type: Literal["RETRIEVAL_DOCUMENT", "RETRIEVAL_QUERY"] = "RETRIEVAL_DOCUMENT",
    ) -> list[list[float]]: ...

    async def embed_texts_with_status(
        self,
        texts: list[str],
        task_type: Literal["RETRIEVAL_DOCUMENT", "RETRIEVAL_QUERY"] = "RETRIEVAL_DOCUMENT",
    ) -> tuple[list[list[float]], bool, str]: ...

    async def ocr_page_image(self, image_bytes: bytes, mime_type: str = "image/png") -> str: ...


def _default_fallback_embeddings(texts: list[str], dim: int, reason: str) -> tuple[list[list[float]], bool, str]:
    return (
        [_deterministic_fallback_embedding(t, dim) for t in texts],
        True,
        reason,
    )


class ClaudeLLMProvider:
    """Anthropic Claude Messages API provider behind BaseLLMProvider."""

    provider_name = "claude"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._breaker = CircuitBreaker(
            failure_threshold=settings.gemini_circuit_failure_threshold,
            cooldown_seconds=settings.gemini_circuit_cooldown_seconds,
        )
        self._embedding_delegate = GeminiAIClient(settings) if settings.gemini_api_key.strip() else None

    @property
    def is_configured(self) -> bool:
        return bool(self.settings.anthropic_api_key.strip())

    @property
    def circuit_state(self) -> dict[str, Any]:
        return self._breaker.snapshot()

    async def validate_models(self, force: bool = False) -> dict[str, Any]:
        return {
            "provider": self.provider_name,
            "configured": self.is_configured,
            "ok": self.is_configured,
            "status": "configured" if self.is_configured else "missing_anthropic_api_key",
            "llm_model": {"id": self.settings.anthropic_model, "ok": self.is_configured},
            "circuit": self.circuit_state,
        }

    async def generate_text(
        self,
        prompt: str,
        system_instruction: str,
        model: str | None = None,
        temperature: float = 0.2,
    ) -> tuple[str, str]:
        if not self.is_configured:
            raise RuntimeError("ANTHROPIC_API_KEY is not configured.")
        self._breaker.before_call()
        chosen_model = model or self.settings.anthropic_model
        payload = {
            "model": chosen_model,
            "max_tokens": 2048,
            "temperature": temperature,
            "system": system_instruction,
            "messages": [{"role": "user", "content": prompt}],
        }
        headers = {
            "x-api-key": self.settings.anthropic_api_key.strip(),
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }
        try:
            async with httpx.AsyncClient(timeout=self.settings.gemini_request_timeout_seconds) as client:
                resp = await client.post("https://api.anthropic.com/v1/messages", json=payload, headers=headers)
                resp.raise_for_status()
                data = resp.json()
        except Exception as exc:
            self._breaker.record_failure(exc)
            raise
        self._breaker.record_success()
        parts = [
            block.get("text", "")
            for block in (data.get("content") or [])
            if isinstance(block, dict) and block.get("type") == "text"
        ]
        return "\n".join(parts).strip(), f"claude:{chosen_model}"

    async def stream_text(
        self,
        prompt: str,
        system_instruction: str,
        model: str | None = None,
        temperature: float = 0.2,
    ) -> AsyncIterator[str]:
        text, _ = await self.generate_text(
            prompt=prompt,
            system_instruction=system_instruction,
            model=model,
            temperature=temperature,
        )
        # Emit balanced semantic chunks so SSE consumers stream smoothly.
        words = text.split(" ")
        for idx in range(0, len(words), 6):
            chunk = " ".join(words[idx : idx + 6])
            if idx + 6 < len(words):
                chunk += " "
            yield chunk
            await asyncio.sleep(0)

    async def embed_texts_with_status(
        self,
        texts: list[str],
        task_type: Literal["RETRIEVAL_DOCUMENT", "RETRIEVAL_QUERY"] = "RETRIEVAL_DOCUMENT",
    ) -> tuple[list[list[float]], bool, str]:
        if not texts:
            return [], False, ""
        if self._embedding_delegate and self._embedding_delegate.is_configured:
            return await self._embedding_delegate.embed_texts_with_status(texts, task_type=task_type)
        return _default_fallback_embeddings(
            texts,
            self.settings.embedding_dimension,
            "Anthropic Messages API has no native embedding endpoint; using deterministic hashing vectors.",
        )

    async def embed_texts(
        self,
        texts: list[str],
        task_type: Literal["RETRIEVAL_DOCUMENT", "RETRIEVAL_QUERY"] = "RETRIEVAL_DOCUMENT",
    ) -> list[list[float]]:
        vectors, _, _ = await self.embed_texts_with_status(texts, task_type=task_type)
        return vectors

    async def ocr_page_image(self, image_bytes: bytes, mime_type: str = "image/png") -> str:
        if self._embedding_delegate and self._embedding_delegate.is_configured:
            return await self._embedding_delegate.ocr_page_image(image_bytes, mime_type=mime_type)
        return ""


class OllamaLLMProvider:
    """Local or remote Ollama HTTP provider behind BaseLLMProvider."""

    provider_name = "ollama"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._breaker = CircuitBreaker(
            failure_threshold=settings.gemini_circuit_failure_threshold,
            cooldown_seconds=settings.gemini_circuit_cooldown_seconds,
        )

    @property
    def base_url(self) -> str:
        return self.settings.ollama_base_url.rstrip("/")

    @property
    def is_configured(self) -> bool:
        return bool(self.base_url and self.settings.ollama_model.strip())

    @property
    def circuit_state(self) -> dict[str, Any]:
        return self._breaker.snapshot()

    async def validate_models(self, force: bool = False) -> dict[str, Any]:
        if not self.is_configured:
            return {
                "provider": self.provider_name,
                "configured": False,
                "ok": False,
                "status": "not_configured",
                "circuit": self.circuit_state,
            }
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                resp = await client.get(f"{self.base_url}/api/tags")
                resp.raise_for_status()
                models = [m.get("name", "") for m in (resp.json().get("models") or [])]
            has_model = any(self.settings.ollama_model in name for name in models)
            return {
                "provider": self.provider_name,
                "configured": True,
                "ok": bool(models) and has_model,
                "status": "ok" if has_model else "model_missing",
                "llm_model": {"id": self.settings.ollama_model, "ok": has_model},
                "available_models": models[:20],
                "circuit": self.circuit_state,
            }
        except Exception as exc:
            logger.warning("Ollama health check failed: %s", exc)
            return {
                "provider": self.provider_name,
                "configured": True,
                "ok": False,
                "status": "unreachable",
                "error": f"{type(exc).__name__}",
                "circuit": self.circuit_state,
            }

    async def generate_text(
        self,
        prompt: str,
        system_instruction: str,
        model: str | None = None,
        temperature: float = 0.2,
    ) -> tuple[str, str]:
        if not self.is_configured:
            raise RuntimeError("Ollama URL/model is not configured.")
        self._breaker.before_call()
        chosen_model = model or self.settings.ollama_model
        payload = {
            "model": chosen_model,
            "stream": False,
            "options": {"temperature": temperature},
            "messages": [
                {"role": "system", "content": system_instruction},
                {"role": "user", "content": prompt},
            ],
        }
        try:
            async with httpx.AsyncClient(timeout=self.settings.gemini_request_timeout_seconds) as client:
                resp = await client.post(f"{self.base_url}/api/chat", json=payload)
                resp.raise_for_status()
                data = resp.json()
        except Exception as exc:
            self._breaker.record_failure(exc)
            raise
        self._breaker.record_success()
        msg = data.get("message") or {}
        return str(msg.get("content") or "").strip(), f"ollama:{chosen_model}"

    async def stream_text(
        self,
        prompt: str,
        system_instruction: str,
        model: str | None = None,
        temperature: float = 0.2,
    ) -> AsyncIterator[str]:
        if not self.is_configured:
            raise RuntimeError("Ollama URL/model is not configured.")
        self._breaker.before_call()
        chosen_model = model or self.settings.ollama_model
        payload = {
            "model": chosen_model,
            "stream": True,
            "options": {"temperature": temperature},
            "messages": [
                {"role": "system", "content": system_instruction},
                {"role": "user", "content": prompt},
            ],
        }
        try:
            async with httpx.AsyncClient(timeout=self.settings.gemini_request_timeout_seconds) as client:
                async with client.stream("POST", f"{self.base_url}/api/chat", json=payload) as resp:
                    resp.raise_for_status()
                    async for line in resp.aiter_lines():
                        if not line.strip():
                            continue
                        piece = json.loads(line)
                        content = (piece.get("message") or {}).get("content") or ""
                        if content:
                            yield content
                        if piece.get("done"):
                            break
        except Exception as exc:
            self._breaker.record_failure(exc)
            raise
        self._breaker.record_success()

    async def embed_texts_with_status(
        self,
        texts: list[str],
        task_type: Literal["RETRIEVAL_DOCUMENT", "RETRIEVAL_QUERY"] = "RETRIEVAL_DOCUMENT",
    ) -> tuple[list[list[float]], bool, str]:
        if not texts:
            return [], False, ""
        dim = self.settings.embedding_dimension
        if not self.is_configured:
            return _default_fallback_embeddings(texts, dim, "Ollama not configured")
        try:
            vectors: list[list[float]] = []
            async with httpx.AsyncClient(timeout=self.settings.gemini_request_timeout_seconds) as client:
                for text in texts:
                    resp = await client.post(
                        f"{self.base_url}/api/embeddings",
                        json={"model": self.settings.ollama_embedding_model, "prompt": text},
                    )
                    resp.raise_for_status()
                    emb = list(resp.json().get("embedding") or [])
                    if not emb:
                        raise ValueError("Empty Ollama embedding")
                    if len(emb) < dim:
                        emb.extend([0.0] * (dim - len(emb)))
                    elif len(emb) > dim:
                        emb = emb[:dim]
                    vectors.append(emb)
            return vectors, False, ""
        except Exception as exc:
            logger.warning("Ollama embeddings failed; falling back to local hashing: %s", exc)
            return _default_fallback_embeddings(texts, dim, f"Ollama embeddings unavailable ({type(exc).__name__})")

    async def embed_texts(
        self,
        texts: list[str],
        task_type: Literal["RETRIEVAL_DOCUMENT", "RETRIEVAL_QUERY"] = "RETRIEVAL_DOCUMENT",
    ) -> list[list[float]]:
        vectors, _, _ = await self.embed_texts_with_status(texts, task_type=task_type)
        return vectors

    async def ocr_page_image(self, image_bytes: bytes, mime_type: str = "image/png") -> str:
        return ""


def create_llm_provider(settings: Settings) -> BaseLLMProvider:
    """Instantiate the configured LLM provider from `settings.llm_provider`."""
    choice = (settings.llm_provider or "gemini").strip().lower()
    if choice == "claude":
        return ClaudeLLMProvider(settings)
    if choice == "ollama":
        return OllamaLLMProvider(settings)
    return GeminiAIClient(settings)


__all__ = [
    "BaseLLMProvider",
    "CircuitOpenError",
    "ClaudeLLMProvider",
    "GeminiAIClient",
    "OllamaLLMProvider",
    "create_llm_provider",
]
