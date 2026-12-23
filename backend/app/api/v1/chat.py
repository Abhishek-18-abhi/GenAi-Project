"""Persist complete chat turns and deliver newline-delimited JSON events."""

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from time import perf_counter
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse

from ...core.database import db
from ...core.security import CurrentUser
from ...llm.base import Usage
from ...llm.factory import provider
from ...schemas.requests import ChatRename, Question
from ...services.budget import generation
from ...services.rag_pipeline import answer, followups, retrieve, search_text, sources
from ...services.usage_service import check, meter, usage

router = APIRouter(prefix="/chat")


@router.get("")
async def chats(u: CurrentUser) -> list[dict]:
    async with db() as s:
        return await s.rows(
            "SELECT id,document_id,title FROM conversations WHERE user_id=:uid ORDER BY updated_at DESC",
            uid=u["id"],
        )


@router.get("/{cid}", response_model=list[dict])
async def history(cid: UUID, u: CurrentUser) -> list[dict] | JSONResponse:
    async with db() as s:
        if not await s.one(
            "SELECT id FROM conversations WHERE id=:cid AND user_id=:uid",
            cid=cid,
            uid=u["id"],
        ):
            # Keep the per-request trace in X-Request-ID only for indistinguishable 404 bodies.
            return JSONResponse({"detail": "Chat unavailable."}, status_code=404)
        return await s.rows(
            """SELECT role,content,citations FROM messages WHERE user_id=:uid
            AND conversation_id=:cid ORDER BY created_at,role DESC""",
            uid=u["id"],
            cid=cid,
        )


@router.patch("/{cid}")
async def rename_chat(cid: UUID, body: ChatRename, u: CurrentUser) -> dict:
    async with db() as s:
        row = await s.one(
            "UPDATE conversations SET title=:title WHERE id=:cid AND user_id=:uid RETURNING title",
            title=body.title,
            cid=cid,
            uid=u["id"],
        )
        if not row:
            raise HTTPException(404, "Chat unavailable.")
        return row


@router.delete("/{cid}")
async def delete_chat(cid: UUID, u: CurrentUser) -> dict:
    # messages.conversation_id cascades in the same transaction.
    async with db() as s:
        deleted = await s.one(
            "DELETE FROM conversations WHERE id=:cid AND user_id=:uid RETURNING id",
            cid=cid,
            uid=u["id"],
        )
        if not deleted:
            raise HTTPException(404, "Chat unavailable.")
    return {"ok": True}


def event(**data) -> str:
    return json.dumps(data, default=str) + "\n"


@router.post("")
async def chat(body: Question, u: CurrentUser, request: Request) -> StreamingResponse:
    started = request.state.started
    timings = dict(
        request_id=request.state.request_id,
        auth_ms=request.state.auth_ms,
        embedding_ms=0.0,
        retrieval_ms=0.0,
        rerank_ms=0.0,
        first_token_ms=None,
    )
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
        previous = (
            await s.rows(
                """SELECT role,left(content,400) AS content FROM messages WHERE user_id=:uid
            AND conversation_id=:cid ORDER BY created_at DESC,role LIMIT 4""",
                uid=uid,
                cid=cid,
            )
            if cid
            else []
        )
    query = body
    stats = Usage()
    if body.question_language != "Original":
        try:
            async with generation(llm, uid, "translate") as model:
                english = await search_text(body, model, stats)
        except HTTPException:
            raise
        except ValueError:
            raise HTTPException(
                422,
                "Could not translate the question. Supply a one-line English translation with the same numbers or search in the original language.",
            ) from None
        except Exception:  # noqa: BLE001 - avoid exposing provider credentials
            raise HTTPException(
                502,
                "Translation service unavailable. Retry or supply an English translation.",
            ) from None
        query = body.model_copy(update={"question": english})
    rows = await retrieve(uid, query, previous, timings)
    async with db() as s:
        plan = await usage(s, uid)
        check(plan)
        await meter(s, uid, plan["id"], questions=1)
    cid = cid or uuid4()

    async def generate() -> AsyncIterator[str]:
        reply = ""
        try:
            yield event(conversation_id=cid)
            async with generation(llm, uid, "chat") as model:
                answer_request = query if model.extractive_chat else body
                async for piece in answer(
                    model, answer_request, rows, previous[::-1], stats
                ):
                    if timings["first_token_ms"] is None:
                        timings["first_token_ms"] = (perf_counter() - started) * 1000
                    reply += piece
                    yield event(delta=piece)
            if not reply.strip():
                raise ValueError
            refs = sources(rows, reply)
            async with db() as s:
                if body.conversation_id is None:
                    await s.rows(
                        """INSERT INTO conversations(id,user_id,document_id,title)
                        VALUES(:cid,:uid,:did,:title)""",
                        cid=cid,
                        uid=uid,
                        did=did,
                        title=body.question[:70],
                    )
                await s.rows(
                    """INSERT INTO messages(user_id,conversation_id,role,content,citations,tokens,model)
                    VALUES(:uid,:cid,'user',:question,'[]',0,NULL),(:uid,:cid,'assistant',:reply,CAST(:refs AS jsonb),:tokens,:model)""",
                    uid=uid,
                    cid=cid,
                    question=body.question,
                    reply=reply,
                    refs=json.dumps(refs),
                    tokens=stats.tokens,
                    model="extractive" if stats.extractive else llm.model,
                )
                await s.rows(
                    "UPDATE conversations SET updated_at=now() WHERE id=:cid AND user_id=:uid",
                    uid=uid,
                    cid=cid,
                )
        except (Exception, asyncio.CancelledError, GeneratorExit) as exc:
            async with db() as s:
                await meter(s, uid, plan["id"], questions=-1)
            if isinstance(exc, (asyncio.CancelledError, GeneratorExit)):
                raise
            yield event(
                status=exc.status_code if isinstance(exc, HTTPException) else 502,
                error=exc.detail
                if isinstance(exc, HTTPException)
                else "Generation failed. Check model availability and retry.",
            )
            return
        finally:
            timings["total_ms"] = (perf_counter() - started) * 1000
            for key, value in timings.items():
                if isinstance(value, float):
                    timings[key] = round(value, 2)
            logging.getLogger("uvicorn.error").info(
                "%s", json.dumps({"event": "chat_timing", **timings})
            )
        yield event(
            **({"debug": timings} if u["role"] == "admin" else {}),
            translate_from="en"
            if refs
            and body.language != "English"
            and (stats.extractive or getattr(llm, "extractive_chat", False))
            else None,
            conversation_id=cid,
            title=body.question[:70] if body.conversation_id is None else None,
            citations=refs,
            followups=followups(refs),
        )

    return StreamingResponse(
        generate(),
        media_type="application/x-ndjson",
        headers={"X-Accel-Buffering": "no"},
    )
