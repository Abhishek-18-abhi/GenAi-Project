"""Opt-in sharing. API credentials never authorize ordinary account routes."""

import hmac
import re
import secrets
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Path, Query, Request
from pydantic import BaseModel, Field

from ...core.config import settings
from ...core.database import db
from ...core.security import CurrentUser
from ...schemas.requests import Address
from ...services.limits import limit

router = APIRouter()


class Space(BaseModel):
    name: str = Field(min_length=1, max_length=80)


class Key(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    scope: Literal["metadata", "pages"] = "metadata"
    days: Literal[7, 30, 90] = 30


def required(row):
    if not row:
        raise HTTPException(404, "Resource unavailable.")
    return row


def label(value):
    if not value.strip() or not value.isprintable():
        raise HTTPException(422, "Choose a readable name.")
    return value.strip()


async def owned(s, wid, uid):
    # Serialize member and document caps, including concurrent requests.
    await s.one("SELECT id FROM users WHERE id=:u FOR UPDATE", u=uid)
    required(
        await s.one(
            "SELECT id FROM workspaces WHERE id=:w AND owner_id=:u", w=wid, u=uid
        )
    )


@router.get("/workspaces")
async def spaces(u: CurrentUser):
    async with db() as s:
        return await s.rows(
            """SELECT w.id,w.name, w.owner_id=:u AS owned,
            (w.owner_id=:u OR coalesce(m.accepted,false)) AS accepted, a.name AS owner
            FROM workspaces w JOIN users a ON a.id=w.owner_id
            LEFT JOIN workspace_members m ON m.workspace_id=w.id AND m.user_id=:u
            WHERE w.owner_id=:u OR m.user_id=:u ORDER BY w.name,w.id""",
            u=u["id"],
        )


@router.post("/workspaces", status_code=201)
async def create_space(body: Space, u: CurrentUser):
    uid = u["id"]
    async with db() as s:
        await s.one("SELECT id FROM users WHERE id=:u FOR UPDATE", u=uid)
        row = await s.one(
            """INSERT INTO workspaces(owner_id,name) SELECT :u,:name
            WHERE (SELECT count(*) FROM workspaces WHERE owner_id=:u)<10 RETURNING id""",
            u=uid,
            name=label(body.name),
        )
        if not row:
            raise HTTPException(409, "Limit of ten owned workspaces reached.")
        return row


@router.get("/workspaces/{wid}")
async def workspace(wid: UUID, u: CurrentUser):
    async with db() as s:
        space = required(
            await s.one(
                """SELECT w.name,w.owner_id=:u AS owned FROM workspaces w
            WHERE w.id=:w AND (w.owner_id=:u OR EXISTS(SELECT FROM workspace_members m
            WHERE m.workspace_id=w.id AND m.user_id=:u AND m.accepted))""",
                w=wid,
                u=u["id"],
            )
        )
        space["documents"] = await s.rows(
            "SELECT id,filename,page_count FROM dm_shared(:w,NULL,NULL)", w=wid
        )
        if space["owned"]:
            space["members"] = await s.rows(
                """SELECT m.user_id,a.email,m.accepted FROM workspace_members m
            JOIN users a ON m.user_id=a.id WHERE m.workspace_id=:w AND m.owner_id=:u ORDER BY a.email""",
                w=wid,
                u=u["id"],
            )
        return space


@router.delete("/workspaces/{wid}")
async def remove_space(wid: UUID, u: CurrentUser):
    async with db() as s:
        return required(
            await s.one(
                "DELETE FROM workspaces WHERE id=:w AND owner_id=:u RETURNING id",
                w=wid,
                u=u["id"],
            )
        )


@router.post("/workspaces/{wid}/members")
async def invite(wid: UUID, body: Address, u: CurrentUser):
    uid = u["id"]
    await limit("invite", str(uid), 8)
    async with db() as s:
        await owned(s, wid, uid)
        row = await s.one(
            """INSERT INTO workspace_members(workspace_id,owner_id,user_id)
          SELECT :w,:u,a.id FROM users a WHERE lower(a.email)=:email AND a.id<>:u
          AND (NOT :managed OR (a.neon_id IS NOT NULL AND a.verified_at IS NOT NULL))
          AND (SELECT count(*) FROM workspace_members WHERE workspace_id=:w)<20
          ON CONFLICT DO NOTHING RETURNING user_id""",
            u=uid,
            w=wid,
            email=body.email.lower(),
            managed=bool(settings.neon_auth_base_url),
        )
        if not row:
            raise HTTPException(
                409,
                "Choose another registered account. Limit 20 readers per workspace.",
            )
        return row


@router.post("/workspaces/{wid}/accept")
async def accept(wid: UUID, u: CurrentUser):
    async with db() as s:
        return required(
            await s.one(
                """UPDATE workspace_members SET accepted=true
          WHERE workspace_id=:w AND user_id=:u RETURNING workspace_id""",
                w=wid,
                u=u["id"],
            )
        )


@router.delete("/workspaces/{wid}/members/{member}")
async def leave(wid: UUID, member: UUID, u: CurrentUser):
    async with db() as s:
        return required(
            await s.one(
                """DELETE FROM workspace_members WHERE workspace_id=:w
          AND user_id=:m AND (owner_id=:u OR user_id=:u) RETURNING user_id""",
                w=wid,
                u=u["id"],
                m=member,
            )
        )


@router.post("/workspaces/{wid}/documents/{did}")
async def share(wid: UUID, did: UUID, u: CurrentUser):
    uid = u["id"]
    async with db() as s:
        await owned(s, wid, uid)
        return required(
            await s.one(
                """INSERT INTO workspace_docs(workspace_id,owner_id,document_id)
         SELECT :w,:u,d.id FROM documents d WHERE d.user_id=:u AND d.id=:d AND d.status='ready'
         AND (SELECT count(*) FROM workspace_docs WHERE workspace_id=:w)<100
         ON CONFLICT DO NOTHING RETURNING document_id""",
                w=wid,
                u=uid,
                d=did,
            )
        )


@router.delete("/workspaces/{wid}/documents/{did}")
async def unshare(wid: UUID, did: UUID, u: CurrentUser):
    async with db() as s:
        return required(
            await s.one(
                """DELETE FROM workspace_docs WHERE workspace_id=:w
          AND document_id=:d AND owner_id=:u RETURNING document_id""",
                w=wid,
                u=u["id"],
                d=did,
            )
        )


@router.get("/workspaces/{wid}/documents/{did}/pages/{number}")
async def shared_page(
    wid: UUID, did: UUID, u: CurrentUser, number: int = Path(ge=1, le=300)
):
    async with db() as s:
        return required(
            await s.one("SELECT * FROM dm_shared(:w,:d,:n)", w=wid, d=did, n=number)
        )


def digest(raw):
    return hmac.digest(
        settings.jwt_secret.get_secret_value().encode(),
        ("developer:" + raw).encode(),
        "sha256",
    ).hex()


@router.get("/keys")
async def keys(u: CurrentUser):
    async with db() as s:
        return await s.rows(
            """SELECT id,name,scope,created_at,expires_at,last_used,calls,expires_at<=now() AS expired
            FROM developer_keys WHERE owner_id=:u ORDER BY created_at DESC""",
            u=u["id"],
        )


@router.post("/keys", status_code=201)
async def create_key(body: Key, u: CurrentUser):
    uid = u["id"]
    await limit("create-key", str(uid), 5)
    raw = "dm_" + secrets.token_urlsafe(32)
    async with db() as s:
        await s.one("SELECT id FROM users WHERE id=:u FOR UPDATE", u=uid)
        row = await s.one(
            """INSERT INTO developer_keys(owner_id,name,digest,scope,expires_at)
            SELECT :u,:name,:digest,:scope,now()+make_interval(days=>:days)
            WHERE (SELECT count(*) FROM developer_keys WHERE owner_id=:u)<10 RETURNING id,expires_at""",
            u=uid,
            name=label(body.name),
            digest=digest(raw),
            scope=body.scope,
            days=body.days,
        )
        if not row:
            raise HTTPException(409, "Revoke an existing key first. Limit ten keys.")
        return dict(row, key=raw)


@router.delete("/keys/{kid}")
async def revoke(kid: UUID, u: CurrentUser):
    async with db() as s:
        return required(
            await s.one(
                "DELETE FROM developer_keys WHERE id=:k AND owner_id=:u RETURNING id",
                k=kid,
                u=u["id"],
            )
        )


async def authorize(request, pages):
    token = request.headers.get("x-api-key", "")
    if not re.fullmatch(r"dm_[A-Za-z0-9_-]{43}", token):
        raise HTTPException(401, "A valid developer key is required.")
    async with db() as s:
        row = await s.one(
            "SELECT dm_key(:digest,:pages) AS uid", digest=digest(token), pages=pages
        )
    if not row.get("uid"):
        raise HTTPException(401, "Invalid, expired or insufficient key.")
    await limit("developer", str(row["uid"]), 30)
    return row["uid"]


@router.get("/developer/documents")
async def documents(request: Request, offset: int = Query(0, ge=0, le=1000000)):
    uid = await authorize(request, False)
    async with db(uid) as s:
        rows = await s.rows(
            """SELECT id,filename,page_count,created_at FROM documents
          WHERE user_id=:u AND status='ready' ORDER BY created_at DESC,id LIMIT 51 OFFSET :offset""",
            u=uid,
            offset=offset,
        )
        return {"items": rows[:50], "more": len(rows) > 50}


@router.get("/developer/documents/{did}/pages/{number}")
async def page(request: Request, did: UUID, number: int = Path(ge=1, le=300)):
    uid = await authorize(request, True)
    async with db(uid) as s:
        return required(
            await s.one(
                """SELECT p.page_number,p.content FROM document_pages p
          JOIN documents d ON d.id=p.document_id AND d.user_id=p.user_id
          WHERE p.user_id=:u AND d.id=:d AND d.status='ready' AND p.page_number=:n""",
                u=uid,
                d=did,
                n=number,
            )
        )
