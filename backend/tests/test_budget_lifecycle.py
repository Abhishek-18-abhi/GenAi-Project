"""Offline lifecycle regression tests for Budget accounting and ai_charges states."""

import asyncio
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from app.core.config import settings
from app.llm.base import GatewayUnavailable, LLMProvider, Usage
from app.llm.local import Hosted, Local
from app.llm.openai_provider import Gateway
from app.services import budget as budget_mod
from app.services.budget import Budget, generation
from fastapi import HTTPException
from pydantic import SecretStr


class FakeDB:
    """In-memory ai_charges table tracking every reserve, adjust, and finish."""

    def __init__(self):
        self.charges: dict = {}
        self.metered_tokens = 0
        self.finish_updates = 0

    def apply(self, sql: str, params: dict):
        if "INSERT INTO ai_charges" in sql:
            self.charges[params["id"]] = {
                "tokens": 0,
                "micros": 0,
                "state": "reserved",
                "user_id": params["uid"],
            }
            return []
        if "UPDATE ai_charges SET tokens=tokens+:n" in sql:
            row = self.charges[params["id"]]
            if row["state"] != "reserved":
                return []
            row["tokens"] += params["n"]
            row["micros"] += params["cost"]
            return [{"id": params["id"]}]
        if "UPDATE ai_charges SET tokens=tokens+:diff" in sql:
            row = self.charges[params["id"]]
            row["tokens"] += params["diff"]
            row["micros"] += params["cost"]
            return []
        if "UPDATE ai_charges" in sql and "SET state=:state" in sql:
            row = self.charges[params["id"]]
            if row["state"] == "reserved":
                row["state"] = params["state"]
                if params.get("release_local"):
                    row["tokens"] = max(0, row["tokens"] - params["pending"])
                self.finish_updates += 1
            return []
        return []


def install_fake_db(monkeypatch):
    store = FakeDB()
    rid = uuid4()

    class Session:
        async def one(self, sql, **params):
            if "count(*) FILTER" in sql:
                return {"busy": 0, "duplicate": 0, "daily": 0}
            if "dm_budget" in sql:
                return {"personal": 0, "cost": 0, "total": 0, "spend": 0}
            rows = store.apply(sql, params)
            return rows[0] if rows else {}

        async def rows(self, sql, **params):
            return store.apply(sql, params)

    @asynccontextmanager
    async def fake_db(uid=None):
        yield Session()

    async def fake_usage(s, uid):
        return {
            "id": rid,
            "generation_slots": 2,
            "summaries_daily": 5,
            "monthly_tokens": 1_000_000,
            "monthly_cents": 1000,
        }

    async def fake_meter(s, uid, plan_rid, tokens=0, **_):
        store.metered_tokens += tokens

    monkeypatch.setattr(budget_mod, "db", fake_db)
    monkeypatch.setattr(budget_mod, "usage", fake_usage)
    monkeypatch.setattr(budget_mod, "meter", fake_meter)
    monkeypatch.setattr(settings, "global_monthly_tokens", 10_000_000)
    monkeypatch.setattr(settings, "global_monthly_cents", 100_000)
    return store


def test_local_zero_token_completion_is_complete(monkeypatch):
    store = install_fake_db(monkeypatch)
    monkeypatch.setattr(settings, "llm_provider", "local")
    monkeypatch.delenv("VERCEL", raising=False)

    class ZeroLocal(Hosted):
        async def stream(self, system, prompt, usage):
            yield "Fallback excerpt without decoder tokens."

    async def run():
        async with generation(ZeroLocal("test"), uuid4(), "chat") as model:
            parts = [p async for p in model.stream("sys", "prompt", Usage())]
            assert parts == ["Fallback excerpt without decoder tokens."]
            return model.id

    cid = asyncio.run(run())
    assert store.charges[cid] == {
        **store.charges[cid],
        "state": "complete",
        "tokens": 0,
        "micros": 0,
    }
    assert store.metered_tokens == 0


def test_local_stream_error_releases_reservation(monkeypatch):
    store = install_fake_db(monkeypatch)
    monkeypatch.setattr(settings, "llm_provider", "local")
    monkeypatch.delenv("VERCEL", raising=False)

    class BrokenLocal(Local):
        async def stream(self, system, prompt, usage):
            yield "partial"
            raise RuntimeError("boom")

    async def run():
        with pytest.raises(RuntimeError, match="boom"):
            async with generation(BrokenLocal("test"), uuid4(), "chat") as model:
                cid = model.id
                try:
                    async for _ in model.stream("sys", "prompt", Usage()):
                        pass
                finally:
                    run.cid = cid

    asyncio.run(run())
    row = store.charges[run.cid]
    assert row["state"] == "released"
    assert row["tokens"] == 0
    assert row["micros"] == 0
    assert store.metered_tokens == 0


def test_gateway_unavailable_before_dispatch_releases_row(monkeypatch):
    store = install_fake_db(monkeypatch)
    monkeypatch.setattr(settings, "llm_provider", "gateway")
    monkeypatch.setattr(settings, "usd_per_million_tokens", 1.50)

    async def run():
        async with generation(Gateway("test", ""), uuid4(), "chat") as model:
            with pytest.raises(GatewayUnavailable):
                async for _ in model.stream("sys", "prompt", Usage()):
                    pass
            return model.id

    cid = asyncio.run(run())
    row = store.charges[cid]
    assert row["state"] == "released"
    assert row["tokens"] == 0
    assert row["micros"] == 0


def test_unused_generation_slot_is_released(monkeypatch):
    store = install_fake_db(monkeypatch)
    monkeypatch.setattr(settings, "llm_provider", "local")
    monkeypatch.delenv("VERCEL", raising=False)

    async def run():
        async with generation(Local("test"), uuid4(), "summary:abc:executive") as model:
            return model.id

    cid = asyncio.run(run())
    assert store.charges[cid]["state"] == "released"
    assert store.charges[cid]["tokens"] == 0
    assert store.charges[cid]["micros"] == 0


def test_paid_provider_failure_after_dispatch_stays_uncertain(monkeypatch):
    store = install_fake_db(monkeypatch)
    monkeypatch.setattr(settings, "llm_provider", "gateway")
    monkeypatch.setattr(settings, "usd_per_million_tokens", 2.0)

    async def timeout_events(self, url, headers, body):
        await asyncio.sleep(60)
        yield {}

    monkeypatch.setattr(Gateway, "events", timeout_events)

    async def run():
        async with generation(Gateway("custom/model", "sk-test"), uuid4(), "chat") as model:
            with pytest.raises(GatewayUnavailable):
                async for _ in model.stream("sys", "prompt", Usage()):
                    pass
            return model.id

    cid = asyncio.run(run())
    row = store.charges[cid]
    assert row["state"] == "uncertain"
    assert row["tokens"] > 0
    assert row["micros"] > 0


def test_paid_provider_zero_usage_completion_stays_uncertain(monkeypatch):
    store = install_fake_db(monkeypatch)
    monkeypatch.setattr(settings, "llm_provider", "gateway")
    monkeypatch.setattr(settings, "usd_per_million_tokens", 2.0)

    class SilentPaid(LLMProvider):
        async def stream(self, system, prompt, usage):
            yield "ok"

    async def run():
        async with generation(SilentPaid("paid/model", "sk-test"), uuid4(), "chat") as model:
            async for _ in model.stream("sys", "prompt", Usage()):
                pass
            return model.id

    cid = asyncio.run(run())
    row = store.charges[cid]
    assert row["state"] == "uncertain"
    assert row["tokens"] > 0
    assert row["micros"] > 0


def test_paid_provider_normal_usage_completes_with_actual_cost(monkeypatch):
    store = install_fake_db(monkeypatch)
    monkeypatch.setattr(settings, "llm_provider", "gateway")
    monkeypatch.setattr(settings, "usd_per_million_tokens", 2.0)
    monkeypatch.setattr(settings, "ai_gateway_api_key", SecretStr("sk-test"))

    async def ok_events(self, url, headers, body):
        yield {"choices": [{"delta": {"content": "hello"}}]}
        yield {"usage": {"total_tokens": 37}}

    monkeypatch.setattr(Gateway, "events", ok_events)

    async def run():
        stats = Usage()
        async with generation(Gateway("custom/model", "sk-test"), uuid4(), "chat") as model:
            parts = [p async for p in model.stream("sys", "prompt", stats)]
            assert parts == ["hello"]
            assert stats.tokens == 37
            return model.id

    cid = asyncio.run(run())
    row = store.charges[cid]
    assert row["state"] == "complete"
    assert row["tokens"] == 37
    assert row["micros"] == budget_mod.price(37)
    assert store.metered_tokens == 37


def test_double_finish_is_idempotent(monkeypatch):
    store = install_fake_db(monkeypatch)
    monkeypatch.setattr(settings, "llm_provider", "gateway")
    monkeypatch.setattr(settings, "usd_per_million_tokens", 2.0)

    async def run():
        budget = Budget(Gateway("custom/model", ""), uuid4(), "chat")
        await budget.start()
        await budget.finish()
        await budget.finish()
        return budget.id

    cid = asyncio.run(run())
    assert store.charges[cid]["state"] == "released"
    assert store.finish_updates == 1


def test_paid_http_error_after_dispatch_stays_uncertain(monkeypatch):
    store = install_fake_db(monkeypatch)
    monkeypatch.setattr(settings, "llm_provider", "gateway")
    monkeypatch.setattr(settings, "usd_per_million_tokens", 2.0)

    async def error_events(self, url, headers, body):
        httpx.Response(
            401, request=httpx.Request("POST", url)
        ).raise_for_status()
        yield {}

    monkeypatch.setattr(Gateway, "events", error_events)

    async def run():
        async with generation(Gateway("custom/model", "sk-test"), uuid4(), "chat") as model:
            with pytest.raises(GatewayUnavailable):
                async for _ in model.stream("sys", "prompt", Usage()):
                    pass
            return model.id

    cid = asyncio.run(run())
    row = store.charges[cid]
    assert row["state"] == "uncertain"
    assert row["tokens"] > 0
    assert row["micros"] > 0


def test_reserve_failure_releases_without_double_charge(monkeypatch):
    store = install_fake_db(monkeypatch)
    monkeypatch.setattr(settings, "llm_provider", "gateway")
    monkeypatch.setattr(settings, "usd_per_million_tokens", 2.0)

    async def run():
        async with generation(Gateway("custom/model", "sk-test"), uuid4(), "chat") as model:
            model.reserve = AsyncMock(side_effect=HTTPException(402, "budget reached"))
            with pytest.raises(HTTPException) as exc:
                async for _ in model.stream("sys", "prompt", Usage()):
                    pass
            assert exc.value.status_code == 402
            return model.id

    cid = asyncio.run(run())
    row = store.charges[cid]
    assert row["state"] == "released"
    assert row["tokens"] == 0
    assert row["micros"] == 0
    assert store.metered_tokens == 0
