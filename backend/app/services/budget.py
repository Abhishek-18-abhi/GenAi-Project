"""Serialize global and per-user spend before every model call."""

import asyncio
import math
import os
from contextlib import asynccontextmanager
from uuid import UUID, uuid4

from fastapi import HTTPException

from ..core.config import settings
from ..core.database import db
from ..core.operations import alert, budget_warning
from ..llm.base import GatewayUnavailable, LLMProvider, Usage
from ..llm.openai_provider import Gateway
from .usage_service import meter, usage


def ceiling(system: str, prompt: str, max_tokens: int = 900) -> int:
    # One token per UTF-8 byte, message framing and maximum generated tokens.
    total = len(system.encode()) + len(prompt.encode()) + 512 + max_tokens
    if total > 100000:
        raise HTTPException(413, "Model input too long.")
    return total


def price(tokens: int) -> int:
    if settings.llm_provider == "local" and not os.getenv("VERCEL"):
        return 0
    if settings.usd_per_million_tokens <= 0:
        raise HTTPException(
            503, "Configure the model price ceiling before enabling cloud AI."
        )
    return math.ceil(tokens * settings.usd_per_million_tokens)


def _is_local(inner: LLMProvider) -> bool:
    from ..llm.local import Local

    return (
        settings.llm_provider == "local"
        and not os.getenv("VERCEL")
        and isinstance(inner, Local)
    )


class Budget(LLMProvider):
    def __init__(self, inner, uid: UUID, operation: str):
        super().__init__(inner.model)
        self.inner = inner
        self.cite_first = getattr(inner, "cite_first", False)
        self.extractive_chat = getattr(inner, "extractive_chat", False)
        self.extractive_guides = getattr(inner, "extractive_guides", False)
        self.uid = uid
        self.operation = operation
        self.id = uuid4()
        self.rid = None
        self.uncertain = False
        self.paid_dispatched = False
        self.completed = False
        self._pending_local_tokens = 0
        self._finished = False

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
            row = await s.one("SELECT * FROM public.dm_budget()")
            if not row:
                raise HTTPException(503, "Unable to verify AI budget.")
            if (
                row["personal"] + n > plan["monthly_tokens"]
                or row["cost"] + cost > plan["monthly_cents"] * 10000
            ):
                raise HTTPException(
                    402,
                    "Monthly AI budget reached. Try a shorter document or upgrade your plan.",
                )
            if budget_warning(row["total"] + n, row["spend"] + cost):
                alert("ai_budget_pressure")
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
        if isinstance(self.inner, Gateway) and (
            not self.inner.key
            or settings.usd_per_million_tokens <= 0
            or (
                self.model == Gateway.default_model
                and settings.usd_per_million_tokens < 1.50
            )
        ):
            raise GatewayUnavailable
        n = ceiling(system, prompt, getattr(self.inner, "max_tokens", 900))
        await self.reserve(n)
        local = _is_local(self.inner)
        prior_uncertain = self.uncertain
        if local:
            self._pending_local_tokens += n
        else:
            self.paid_dispatched = True
            self.uncertain = True

        # A timed-out paid call might have been billed. Keep its reservation and
        # authorize the second attempt separately, under the same generation slot.
        async def reserve_retry():
            nonlocal prior_uncertain
            await self.reserve(n)
            if local:
                self._pending_local_tokens += n
            else:
                prior_uncertain = True

        stats = Usage(reserve_retry=reserve_retry)
        async for value in self.inner.stream(system, prompt, stats):
            yield value
        # Keep the full reservation for absent paid provider usage, disconnects and hard stops.
        # Local inference is unbilled, so 0-token completions settle cleanly with actual=0.
        actual = stats.tokens if local else (stats.tokens or n)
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
        if local:
            self._pending_local_tokens -= n
        self.completed = True
        self.uncertain = prior_uncertain if local else (prior_uncertain or not stats.tokens)

    async def finish(self):
        if self._finished:
            return
        self._finished = True
        if self.uncertain:
            state = "uncertain"
        elif self.completed or self.paid_dispatched:
            state = "complete"
        else:
            state = "released"
        release_local = not self.uncertain and self._pending_local_tokens > 0
        pending = self._pending_local_tokens
        async with db(self.uid) as s:
            await s.rows(
                """UPDATE ai_charges
                   SET state=:state,
                       tokens=CASE WHEN :release_local THEN GREATEST(0, tokens-:pending) ELSE tokens END,
                       expires_at=now()
                   WHERE id=:id AND user_id=:uid AND state='reserved'""",
                state=state,
                release_local=release_local,
                pending=pending,
                id=self.id,
                uid=self.uid,
            )
        self._pending_local_tokens = 0


@asynccontextmanager
async def generation(inner, uid, operation):
    budget = Budget(inner, uid, operation)
    await budget.start()
    try:
        async with asyncio.timeout(240):
            yield budget
    finally:
        await budget.finish()
