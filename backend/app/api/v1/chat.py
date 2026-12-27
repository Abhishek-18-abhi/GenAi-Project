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
from ...schemas.requests import ChatUpdate, Question
from ...services.budget import generation
from ...services.intelligence import evidence_status
from ...services.rag_pipeline import (
    QUOTE_NOTE,
    answer,
    followups,
    retrieve,
    search_text,
    sources,
)
from ...services.usage_service import check, meter, usage
from .productivity import _ensure_folder

router = APIRouter(prefix="/chat")


def _chat_evidence(citations, content):
    # Provider availability notices aren't claims about the document.
    return evidence_status(citations, content.removeprefix(QUOTE_NOTE + "\n"))


@router.get("")
async def chats(u: CurrentUser) -> list[dict]:
    async with db(u["id"]) as s:
        return await s.rows(
            """SELECT id,document_id,title,folder_id,is_pinned,updated_at
            FROM conversations WHERE user_id=:uid
            ORDER BY is_pinned DESC, updated_at DESC""",
            uid=u["id"],
        )


@router.get("/{cid}", response_model=list[dict])
async def history(cid: UUID, u: CurrentUser) -> list[dict] | JSONResponse:
    async with db(u["id"]) as s:
        if not await s.one(
            "SELECT id FROM conversations WHERE id=:cid AND user_id=:uid",
            cid=cid,
            uid=u["id"],
        ):
            # Keep the per-request trace in X-Request-ID only for indistinguishable 404 bodies.
            return JSONResponse({"detail": "Chat unavailable."}, status_code=404)
        messages = await s.rows(
            """SELECT id,role,content,citations,is_saved,feedback,latency_ms,created_at
            FROM messages WHERE user_id=:uid
            AND conversation_id=:cid ORDER BY created_at,role DESC""",
            uid=u["id"],
            cid=cid,
        )
    for message in messages:
        if message["role"] == "assistant":
            message["evidence_status"] = _chat_evidence(message["citations"], message["content"])
    return messages


@router.patch("/{cid}")
async def rename_chat(cid: UUID, body: ChatUpdate, u: CurrentUser) -> dict:
    uid = u["id"]
    fields = body.model_fields_set
    if not fields:
        raise HTTPException(422, "No chat changes provided.")
    updates: list[str] = []
    params: dict = {"cid": cid, "uid": uid}
    async with db(uid) as s:
        if "title" in fields:
            if body.title is None:
                raise HTTPException(422, "Chat title cannot be empty.")
            updates.append("title=:title")
            params["title"] = body.title
        if "folder_id" in fields:
            if body.folder_id is not None:
                await _ensure_folder(s, uid, body.folder_id, "chat")
            updates.append("folder_id=:folder_id")
            params["folder_id"] = body.folder_id
        if "is_pinned" in fields:
            if body.is_pinned is None:
                raise HTTPException(422, "is_pinned must be a boolean.")
            updates.append("is_pinned=:is_pinned")
            params["is_pinned"] = body.is_pinned
        returning = ", ".join(sorted(fields))
        row = await s.one(
            f"UPDATE conversations SET {', '.join(updates)} WHERE id=:cid AND user_id=:uid "
            f"RETURNING {returning}",
            **params,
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
            "SELECT id FROM documents WHERE id=:did AND user_id=:uid AND status='ready' AND deleted_at IS NULL",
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
            assistant_mid = uuid4()
            latency_ms = max(0, int(round((perf_counter() - started) * 1000)))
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
                    """INSERT INTO messages(id,user_id,conversation_id,role,content,citations,tokens,model,latency_ms)
                    VALUES(:user_mid,:uid,:cid,'user',:question,'[]',0,NULL,NULL),
                          (:assistant_mid,:uid,:cid,'assistant',:reply,CAST(:refs AS jsonb),:tokens,:model,:latency_ms)""",
                    user_mid=uuid4(),
                    assistant_mid=assistant_mid,
                    uid=uid,
                    cid=cid,
                    question=body.question,
                    reply=reply,
                    refs=json.dumps(refs),
                    tokens=stats.tokens,
                    model="extractive" if stats.extractive else llm.model,
                    latency_ms=latency_ms,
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
            message_id=assistant_mid,
            latency_ms=latency_ms,
            title=body.question[:70] if body.conversation_id is None else None,
            citations=refs,
            evidence_status=_chat_evidence(refs, reply),
            followups=followups(refs),
        )

    return StreamingResponse(
        generate(),
        media_type="application/x-ndjson",
        headers={"X-Accel-Buffering": "no"},
    )
