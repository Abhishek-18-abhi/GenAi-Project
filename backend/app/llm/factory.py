"""Resolve model selection at request time."""

import os
from contextvars import ContextVar

from fastapi import HTTPException

from ..core.config import settings as cfg
from .anthropic_provider import Anthropic
from .base import LLMProvider
from .gemini_provider import Gemini
from .openai_provider import Gateway, OpenAI

gateway_token = ContextVar("gateway_token", default="")


def provider() -> LLMProvider:
    if os.getenv("VERCEL") or cfg.llm_provider == "gateway":
        token = (
            cfg.ai_gateway_api_key.get_secret_value()
            or gateway_token.get()
            or os.getenv("VERCEL_OIDC_TOKEN", "")
        )
        return Gateway(cfg.llm_model or Gateway.default_model, token)
    if cfg.llm_provider == "local":
        from .local import Local

        return Local("Qwen2.5-1.5B-Instruct")
    options = {
        "openai": (OpenAI, "gpt-4o-mini", cfg.openai_api_key),
        "anthropic": (Anthropic, "claude-sonnet-4-6", cfg.anthropic_api_key),
        "gemini": (Gemini, "gemini-2.5-flash", cfg.gemini_api_key),
    }
    if cfg.llm_provider not in options:
        raise HTTPException(503, "Unknown model provider.")
    cls, name, key = options[cfg.llm_provider]
    if not key.get_secret_value():
        raise HTTPException(503, "Configure an API key on the server.")
    return cls(cfg.llm_model or name, key.get_secret_value())
