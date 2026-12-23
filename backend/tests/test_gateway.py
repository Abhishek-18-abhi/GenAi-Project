"""Synthetic, offline coverage for the serverless chat path."""

import asyncio
import json
import logging
from contextlib import asynccontextmanager
from time import perf_counter
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import httpx
import pytest
from app.api.v1 import chat
from app.core.config import settings
from app.llm import factory, local
from app.llm.base import Usage
from app.llm.openai_provider import Gateway
from app.schemas.requests import Question
from app.services import embeddings
from app.services import rag_pipeline as rag
from app.services.budget import Budget
from app.services.summarizer import summarize
from fastapi import HTTPException
from pydantic import SecretStr

QUESTION = Question(question="How long is the loan?")
ROWS = [
    dict(content=f"Loan period is {n} days [9].", filename="library.pdf", page=n)
    for n in range(1, 6)
]


async def collect(model, stats, rows=ROWS):
    return "".join([p async for p in rag.answer(model, QUESTION, rows, [], stats)])


def test_factory_and_no_runtime_download(monkeypatch):
    import huggingface_hub
    import onnxruntime
    import tokenizers

    monkeypatch.setattr(settings, "llm_provider", "local")
    monkeypatch.delenv("VERCEL", raising=False)
    assert isinstance(factory.provider(), local.Local)
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.setattr(settings, "ai_gateway_api_key", SecretStr("test-key"))
    monkeypatch.setattr(settings, "llm_model", "custom/model")
    model = factory.provider()
    assert isinstance(model, Gateway)
    assert model.key == "test-key" and model.model == "custom/model"
    monkeypatch.setattr(
        huggingface_hub, "snapshot_download", Mock(side_effect=AssertionError)
    )
    monkeypatch.setattr(httpx, "get", Mock(side_effect=AssertionError))
    monkeypatch.setattr(tokenizers, "Tokenizer", Mock())
    session = Mock()
    monkeypatch.setattr(onnxruntime, "InferenceSession", session)
    embeddings.provider.cache_clear()
    try:
        assert embeddings.provider() is embeddings.provider()
        session.assert_called_once()
        assert session.call_args.args[0].endswith("model_quantized.onnx")
        with pytest.raises(RuntimeError):
            local.load()
    finally:
        embeddings.provider.cache_clear()


def test_missing_credentials_quotes_without_reserving(monkeypatch):
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.delenv("VERCEL_OIDC_TOKEN", raising=False)
    monkeypatch.setattr(settings, "ai_gateway_api_key", SecretStr(""))
    monkeypatch.setattr(settings, "llm_model", "")
    monkeypatch.setattr(settings, "usd_per_million_tokens", 1.5)
    monkeypatch.setattr(factory, "gateway_token", Mock(get=lambda: ""))
    model = Budget(factory.provider(), uuid4(), "chat")
    assert model.model == Gateway.default_model
    model.reserve = AsyncMock(side_effect=AssertionError)
    stats = Usage()
    start = perf_counter()
    reply = asyncio.run(collect(model, stats))
    assert perf_counter() - start < 2
    assert stats.extractive and reply.startswith(rag.QUOTE_NOTE)
    assert "1 days ［9］. [1]" in reply and "4 days" not in reply
    assert len(rag.sources(ROWS, reply)) == 3
    assert asyncio.run(collect(model, Usage(), [])) == rag.MISSING
    pages = [{"page_number": 1, "content": ROWS[0]["content"]}]
    assert "unavailable" in asyncio.run(summarize(pages, "short", model, Usage()))
    model.reserve.assert_not_awaited()


def test_stream_cites_before_end_and_caps_prompt(monkeypatch):
    async def events(self, url, headers, body):
        assert url == "https://ai-gateway.vercel.sh/v1/chat/completions"
        assert body["stream"] and body["max_completion_tokens"] == 400
        assert len(json.loads(body["messages"][1]["content"])["excerpts"]) == 3
        for piece in ("[", "1] Loan", " period [", "7] is one day."):
            yield {"choices": [{"delta": {"content": piece}}]}
        yield {"usage": {"total_tokens": 37}}

    monkeypatch.setattr(Gateway, "events", events)

    async def run():
        model, stats = Gateway("test", "key"), Usage()
        stream = rag.answer(model, QUESTION, ROWS, [], stats)
        assert await anext(stream) == "[1] Loan"
        assert stats.tokens == 0
        tail = "".join([p async for p in stream])
        assert "one day" in tail and "[7]" not in tail and stats.tokens == 37

    asyncio.run(run())


@pytest.mark.parametrize("status,attempts", [(401, 1), (429, 2), (503, 2), (None, 2)])
def test_failure_deadline_and_retry_reservation(monkeypatch, status, attempts):
    async def events(self, url, headers, body):
        if status is None:
            await asyncio.sleep(60)
        else:
            httpx.Response(
                status, request=httpx.Request("POST", url)
            ).raise_for_status()
        yield {}

    monkeypatch.setattr(Gateway, "events", events)
    monkeypatch.setattr(settings, "usd_per_million_tokens", 1.50)
    model = Budget(Gateway("test", "key"), uuid4(), "chat")
    model.reserve = AsyncMock()
    start = perf_counter()
    assert asyncio.run(collect(model, Usage())).startswith(rag.QUOTE_NOTE)
    assert perf_counter() - start < 2
    assert model.reserve.await_count == attempts
    assert model.uncertain
    model.reserve = AsyncMock(side_effect=HTTPException(402))
    with pytest.raises(HTTPException) as error:
        asyncio.run(collect(model, Usage()))
    assert error.value.status_code == 402


@pytest.mark.parametrize("role", ["admin", "user"])
def test_timing_fields_private(monkeypatch, caplog, role):
    @asynccontextmanager
    async def database():
        yield AsyncMock()

    @asynccontextmanager
    async def generation(model, uid, op):
        yield Budget(model, uid, op)

    monkeypatch.setattr(chat, "db", database)
    monkeypatch.setattr(chat, "provider", lambda: Gateway("test", ""))
    monkeypatch.setattr(chat, "generation", generation)
    monkeypatch.setattr(chat, "usage", AsyncMock(return_value={"id": uuid4()}))
    monkeypatch.setattr(chat, "meter", AsyncMock())
    monkeypatch.setattr(chat, "check", Mock())
    monkeypatch.setattr(rag, "embed", lambda *args: [[1.0]])
    monkeypatch.setattr(rag, "search", AsyncMock(return_value=([], [])))
    monkeypatch.setattr(rag, "rerank", lambda *args: ROWS)

    async def run():
        state = SimpleNamespace(
            started=perf_counter(), auth_ms=4, request_id="synthetic"
        )
        user = {"id": uuid4(), "role": role}
        response = await chat.chat(QUESTION, user, SimpleNamespace(state=state))
        return [json.loads(line) async for line in response.body_iterator]

    with caplog.at_level(logging.INFO, logger="uvicorn.error"):
        events = asyncio.run(run())
    assert events[1]["delta"].startswith(rag.QUOTE_NOTE)
    assert events[-1]["citations"]
    assert ("debug" in events[-1]) == (role == "admin")
    log = json.loads(caplog.records[-1].getMessage())
    assert log.pop("event") == "chat_timing" and log["request_id"] == "synthetic"
    assert 0 < log["first_token_ms"] <= log["total_ms"]
    assert {"auth_ms", "embedding_ms", "retrieval_ms", "rerank_ms"} <= log.keys()
    assert QUESTION.question not in caplog.text and "Loan period" not in caplog.text
    if role == "admin":
        assert events[-1]["debug"] == log
