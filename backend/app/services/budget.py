"""Serialize global and per-user spend before every model call."""

import asyncio
import math
from contextlib import asynccontextmanager
from uuid import UUID, uuid4

from fastapi import HTTPException

from ..core.config import settings
from ..core.database import db
from ..llm.base import LLMProvider, Usage
from .usage_service import meter, usage


def ceiling(system: str, prompt: str) -> int:
    # One token per UTF-8 byte, message framing and maximum generated tokens.
    total = len(system.encode()) + len(prompt.encode()) + 512 + 900
    if total > 100000:
        raise HTTPException(413, "Model input too long.")
    return total


def price(tokens: int) -> int:
    if settings.llm_provider == "local":
        return 0
    if settings.usd_per_million_tokens <= 0:
        raise HTTPException(
            503, "Configure the model price ceiling before enabling cloud AI."
        )
    return math.ceil(tokens * settings.usd_per_million_tokens)


class Budget(LLMProvider):
    def __init__(self, inner, uid: UUID, operation: str):
        super().__init__(inner.model)
        self.inner = inner
        self.extractive_chat = getattr(inner, "extractive_chat", False)
        self.extractive_guides = getattr(inner, "extractive_guides", False)
        self.uid = uid
        self.operation = operation
        self.id = uuid4()
        self.uncertain = False

    async def start(self):
        async with db(self.uid) as s:
            plan = await usage(s, self.uid)
            row = await s.one(
                """SELECT count(*) FILTER(WHERE state='reserved' AND expires_at>now()) busy,
            count(*) FILTER(WHERE operation=:op AND state='reserved' AND expires_at>now()) duplicate,
            count(*) FILTER(WHERE operation LIKE 'summary%' AND created_at>=date_trunc('day',now(),'UTC')) daily
            FROM ai_charges WHERE user_id=:uid AND (expires_at>now() OR created_at>=date_trunc('day',now(),'UTC'))""",
                op=self.operation,
                uid=self.uid,
            )
            if row["busy"] >= plan["generation_slots"]:
                raise HTTPException(
                    429, "Another answer is running. Try again shortly."
                )
            if self.operation.startswith("summary"):
                if row["duplicate"]:
                    raise HTTPException(409, "This summary is already being generated.")
                if row["daily"] >= plan["summaries_daily"]:
                    raise HTTPException(429, "Daily summary limit reached.")
            self.rid = plan["id"]
            await s.rows(
                """INSERT INTO ai_charges(id,user_id,usage_id,operation,model,tokens,micros,state,expires_at)
            VALUES(:id,:uid,:rid,:op,:model,0,0,'reserved',now()+interval '5 minutes')""",
                id=self.id,
                uid=self.uid,
                rid=self.rid,
                op=self.operation,
                model=self.model,
            )

    async def reserve(self, n: int):
        cost = price(n)
        async with db(self.uid) as s:
            plan = await usage(s, self.uid)
            if plan["id"] != self.rid:
                raise HTTPException(409, "A new billing month started. Try again.")
            await s.rows("SELECT pg_advisory_xact_lock(740061)")
            row = await s.one(
                """SELECT coalesce(sum(tokens),0) + coalesce((SELECT tokens FROM erased_usage WHERE month=date_trunc('month',now() AT TIME ZONE 'UTC')::date),0) total,
            coalesce(sum(micros),0) + coalesce((SELECT micros FROM erased_usage WHERE month=date_trunc('month',now() AT TIME ZONE 'UTC')::date),0) spend,
            coalesce(sum(tokens) FILTER(WHERE user_id=:uid),0) personal,
            coalesce(sum(micros) FILTER(WHERE user_id=:uid),0) cost FROM ai_charges
            WHERE created_at>=date_trunc('month',now(),'UTC')""",
                uid=self.uid,
            )
            if (
                row["personal"] + n > plan["monthly_tokens"]
                or row["cost"] + cost > plan["monthly_cents"] * 10000
            ):
                raise HTTPException(
                    402,
                    "Monthly AI budget reached. Try a shorter document or upgrade your plan.",
                )
            if (
                row["total"] + n > settings.global_monthly_tokens
                or row["spend"] + cost > settings.global_monthly_cents * 10000
            ):
                raise HTTPException(429, "Service AI budget reached.")
            if not await s.one(
                """UPDATE ai_charges SET tokens=tokens+:n,micros=micros+:cost
            WHERE id=:id AND user_id=:uid AND state='reserved' AND expires_at>now() RETURNING id""",
                n=n,
                cost=cost,
                id=self.id,
                uid=self.uid,
            ):
                raise HTTPException(429, "Generation expired.")

    async def stream(self, system, prompt, usage):
        n = ceiling(system, prompt)
        await self.reserve(n)
        self.uncertain = True
        stats = Usage()
        async for value in self.inner.stream(system, prompt, stats):
            yield value
        # Keep the full reservation for absent provider usage, disconnects and hard stops.
        actual = stats.tokens or n
        usage.tokens += actual
        async with db(self.uid) as s:
            await s.rows(
                """UPDATE ai_charges SET tokens=tokens+:diff,micros=micros+:cost
            WHERE id=:id AND user_id=:uid""",
                diff=actual - n,
                cost=price(actual) - price(n),
                id=self.id,
                uid=self.uid,
            )
            await meter(s, self.uid, self.rid, tokens=actual)
        self.uncertain = not stats.tokens

    async def finish(self):
        async with db(self.uid) as s:
            await s.rows(
                """UPDATE ai_charges SET state=:state,expires_at=now() WHERE id=:id AND user_id=:uid""",
                state="uncertain" if self.uncertain else "complete",
                id=self.id,
                uid=self.uid,
            )


@asynccontextmanager
async def generation(inner, uid, operation):
    budget = Budget(inner, uid, operation)
    await budget.start()
    try:
        async with asyncio.timeout(240):
            yield budget
    finally:
        await budget.finish()
