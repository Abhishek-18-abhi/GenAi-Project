"""Persist complete chat turns and deliver newline-delimited JSON events."""

import asyncio
import json
from collections.abc import AsyncIterator
from uuid import UUID

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse

from ...core.database import db
from ...core.security import CurrentUser
from ...llm.base import Usage
from ...llm.factory import provider
from ...schemas.requests import Question
from ...services.budget import generation
from ...services.rag_pipeline import answer, retrieve, sources
from ...services.usage_service import check, meter, usage

router = APIRouter(prefix="/chat")


@router.get("")
async def chats(u: CurrentUser) -> list[dict]:
    async with db() as s:
        return await s.rows(
            "SELECT id,document_id,title FROM conversations WHERE user_id=:uid ORDER BY updated_at DESC",
            uid=u["id"],
        )


@router.get("/{cid}")
async def history(cid: UUID, u: CurrentUser) -> list[dict]:
    async with db() as s:
        return await s.rows(
            """SELECT role,content,citations FROM messages WHERE user_id=:uid
            AND conversation_id=:cid ORDER BY created_at,role DESC""",
            uid=u["id"],
            cid=cid,
        )


def event(**data) -> str:
    return json.dumps(data, default=str) + "\n"


@router.post("")
async def chat(body: Question, u: CurrentUser) -> StreamingResponse:
    llm = provider()
    uid, did, cid = u["id"], body.document_id, body.conversation_id
    async with db() as s:
        if did and not await s.one(
            "SELECT id FROM documents WHERE id=:did AND user_id=:uid AND status='ready'",
            uid=uid,
            did=did,
        ):
            raise HTTPException(404, "Document unavailable.")
        if cid and not await s.one(
            """SELECT id FROM conversations WHERE id=:cid AND user_id=:uid
            AND document_id IS NOT DISTINCT FROM CAST(:did AS uuid)""",
            uid=uid,
            did=did,
            cid=cid,
        ):
            raise HTTPException(404, "Chat unavailable.")
        check(await usage(s, uid))
    rows = await retrieve(uid, body)
    async with db() as s:
        plan = await usage(s, uid)
        check(plan)
        await meter(s, uid, plan["id"], questions=1)
        if not cid:
            cid = (
                await s.one(
                    """INSERT INTO conversations(user_id,document_id,title)
                VALUES(:uid,:did,:title) RETURNING id""",
                    uid=uid,
                    did=did,
                    title=body.question[:70],
                )
            )["id"]
        previous = await s.rows(
            """SELECT role,left(content,400) AS content FROM messages WHERE user_id=:uid
            AND conversation_id=:cid ORDER BY created_at DESC,role LIMIT 4""",
            uid=uid,
            cid=cid,
        )

    async def generate() -> AsyncIterator[str]:
        stats = Usage()
        reply = ""
        try:
            yield event(conversation_id=cid)
            async with generation(llm, uid, "chat") as model:
                async for piece in answer(model, body, rows, previous[::-1], stats):
                    reply += piece
                    yield event(delta=piece)
            if not reply.strip():
                raise ValueError
            refs = sources(rows, reply)
            async with db() as s:
                await s.rows(
                    """INSERT INTO messages(user_id,conversation_id,role,content,citations,tokens,model)
                    VALUES(:uid,:cid,'user',:question,'[]',0,NULL),(:uid,:cid,'assistant',:reply,CAST(:refs AS jsonb),:tokens,:model)""",
                    uid=uid,
                    cid=cid,
                    question=body.question,
                    reply=reply,
                    refs=json.dumps(refs),
                    tokens=stats.tokens,
                    model=llm.model,
                )
                await s.rows(
                    "UPDATE conversations SET updated_at=now() WHERE id=:cid AND user_id=:uid",
                    uid=uid,
                    cid=cid,
                )
        except (Exception, asyncio.CancelledError) as exc:
            async with db() as s:
                await meter(s, uid, plan["id"], questions=-1)
            if isinstance(exc, asyncio.CancelledError):
                raise
            yield event(
                status=exc.status_code if isinstance(exc, HTTPException) else 502,
                error=exc.detail
                if isinstance(exc, HTTPException)
                else "Generation failed. Check model availability and retry.",
            )
            return
        yield event(
            translate_from="en"
            if rows
            and body.language != "English"
            and getattr(llm, "extractive_chat", False)
            else None,
            citations=refs,
            followups=[
                "What evidence supports this answer?",
                "Explain the main idea in simpler terms.",
            ]
            if refs
            else ["What is the main topic of this document?"],
        )

    return StreamingResponse(
        generate(),
        media_type="application/x-ndjson",
        headers={"X-Accel-Buffering": "no"},
    )
