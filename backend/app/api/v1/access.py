"""Opt-in sharing. API credentials never authorize ordinary account routes."""

from asyncio import to_thread
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Path
from pydantic import BaseModel, Field

from ...core.config import settings
from ...core.database import db
from ...core.security import CurrentUser
from ...schemas.requests import Address
from ...services.limits import limit
from .collaboration import _log_ws_activity, _workspace_access

router = APIRouter()


class Invitation(Address):
    expires_days: int = Field(default=7, ge=1, le=30)


class AccessPolicy(BaseModel):
    minimum_role: Literal["viewer", "editor", "admin"] = "viewer"
    department: str | None = Field(default=None, max_length=120, pattern=r"^[^\x00]*$")


class Sharing(AccessPolicy):
    approval_status: Literal["approved", "pending"] = "approved"


class Space(BaseModel):
    name: str = Field(min_length=1, max_length=80)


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
            "SELECT id FROM workspaces WHERE id=:w AND owner_id=:u FOR UPDATE",
            w=wid,
            u=uid,
        )
    )


@router.get("/workspaces")
async def spaces(u: CurrentUser):
    async with db() as s:
        return await s.rows(
            """SELECT w.id,w.name, w.owner_id=:u AS owned,
            (w.owner_id=:u OR coalesce(m.accepted,false)) AS accepted,m.expires_at, a.name AS owner
            FROM workspaces w JOIN users a ON a.id=w.owner_id
            LEFT JOIN workspace_members m ON m.workspace_id=w.id AND m.user_id=:u
            WHERE w.owner_id=:u OR (m.user_id=:u AND (m.expires_at IS NULL OR m.expires_at>now())) ORDER BY w.name,w.id""",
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
                """SELECT w.name,w.owner_id=:u AS owned,w.brand_name,w.department,w.brand_color,
            CASE WHEN w.owner_id=:u THEN 'owner' ELSE
              (SELECT role FROM workspace_members WHERE workspace_id=w.id AND user_id=:u) END role FROM workspaces w
            WHERE w.id=:w AND (w.owner_id=:u OR EXISTS(SELECT FROM workspace_members m
            WHERE m.workspace_id=w.id AND m.user_id=:u AND m.accepted AND (m.expires_at IS NULL OR m.expires_at>now())))""",
                w=wid,
                u=u["id"],
            )
        )
        space["documents"] = await s.rows(
            """SELECT f.id,f.filename,f.page_count,d.minimum_role,d.department,d.approval_status
            FROM dm_shared(:w,NULL,NULL) f JOIN workspace_docs d
            ON d.workspace_id=:w AND d.document_id=f.id ORDER BY f.filename,f.id""",
            w=wid,
        )
        if space["owned"]:
            space["members"] = await s.rows(
                """SELECT m.user_id,a.email,m.accepted,m.role,m.expires_at FROM workspace_members m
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
async def invite(wid: UUID, body: Invitation, u: CurrentUser):
    uid = u["id"]
    await limit("invite", str(uid), 8)
    async with db() as s:
        await owned(s, wid, uid)
        row = await s.one(
            """INSERT INTO workspace_members(workspace_id,owner_id,user_id,expires_at)
          SELECT :w,:u,a.id,now()+make_interval(days=>:days) FROM users a WHERE lower(a.email)=:email AND a.id<>:u
          AND (NOT :managed OR (a.neon_id IS NOT NULL AND a.verified_at IS NOT NULL))
          AND (SELECT count(*) FROM workspace_members WHERE workspace_id=:w)<20
          ON CONFLICT DO NOTHING RETURNING user_id""",
            u=uid,
            w=wid,
            email=body.email.lower(),
            days=body.expires_days,
            managed=bool(settings.neon_auth_base_url),
        )
        if not row:
            raise HTTPException(
                409,
                "Choose another registered account. Limit 20 readers per workspace.",
            )
        await _log_ws_activity(s, wid, uid, "member.invited")
        return row


@router.post("/workspaces/{wid}/accept")
async def accept(wid: UUID, u: CurrentUser):
    async with db() as s:
        row = required(
            await s.one(
                """UPDATE workspace_members SET accepted=true, expires_at=NULL
            WHERE workspace_id=:w AND user_id=:u AND NOT accepted
            AND (expires_at IS NULL OR expires_at>now()) RETURNING workspace_id""",
                w=wid,
                u=u["id"],
            )
        )
        await _log_ws_activity(s, wid, u["id"], "member.accepted")
        return row


@router.delete("/workspaces/{wid}/members/{member}")
async def leave(wid: UUID, member: UUID, u: CurrentUser):
    async with db() as s:
        row = required(
            await s.one(
                """DELETE FROM workspace_members WHERE workspace_id=:w
          AND user_id=:m AND (owner_id=:u OR user_id=:u) RETURNING user_id""",
                w=wid,
                u=u["id"],
                m=member,
            )
        )
        if member != u["id"]:
            await _log_ws_activity(s, wid, u["id"], "member.removed")
        return row


@router.post("/workspaces/{wid}/documents/{did}")
async def share(wid: UUID, did: UUID, u: CurrentUser, body: Sharing | None = None):
    body = body or Sharing()
    uid = u["id"]
    async with db() as s:
        await owned(s, wid, uid)
        row = required(
            await s.one(
                """INSERT INTO workspace_docs(workspace_id,owner_id,document_id,minimum_role,department,approval_status)
         SELECT :w,:u,d.id,:role,:dept,:status FROM documents d WHERE d.user_id=:u AND d.id=:d AND d.status='ready' AND d.deleted_at IS NULL
         AND (SELECT count(*) FROM workspace_docs WHERE workspace_id=:w)<100
         ON CONFLICT DO NOTHING RETURNING document_id""",
                w=wid,
                u=uid,
                d=did,
                role=body.minimum_role,
                dept=body.department,
                status=body.approval_status,
            )
        )
        await _log_ws_activity(s, wid, u["id"], "document.shared")
        return row


@router.delete("/workspaces/{wid}/documents/{did}")
async def unshare(wid: UUID, did: UUID, u: CurrentUser):
    async with db() as s:
        row = required(
            await s.one(
                """DELETE FROM workspace_docs WHERE workspace_id=:w
          AND document_id=:d AND owner_id=:u RETURNING document_id""",
                w=wid,
                u=u["id"],
                d=did,
            )
        )
        await _log_ws_activity(s, wid, u["id"], "document.unshared")
        return row


@router.get("/workspaces/{wid}/documents/{did}/pages/{number}")
async def shared_page(
    wid: UUID, did: UUID, u: CurrentUser, number: int = Path(ge=1, le=300)
):
    async with db() as s:
        row = required(
            await s.one("SELECT * FROM dm_shared(:w,:d,:n)", w=wid, d=did, n=number)
        )
        await _log_ws_activity(s, wid, u["id"], "document.read")
        return row


def rank_passages(q: str, hits: list[dict]) -> list[dict]:
    """Rerank only permission-filtered passages on the local model."""
    from ...services.embeddings import embed

    if len(hits) < 2:
        return hits
    try:
        query = embed([q], query=True)[0]
        passages = embed([row["excerpt"][:1400] for row in hits])
    except (OSError, RuntimeError, ImportError):
        # A deployment without local weights still has ranked PostgreSQL excerpts.
        return hits

    def score(pair):
        return sum(a*b for a,b in zip(query,pair[1],strict=True))

    return [hit for hit,_ in sorted(zip(hits,passages,strict=True),key=score,reverse=True)]


@router.get("/workspaces/{wid}/knowledge")
async def knowledge(wid: UUID, u: CurrentUser, q: str, department: str | None = None):
    from ...services.ranking import terms

    if not 2 <= len(q.strip()) <= 300:
        raise HTTPException(422, "Enter a question of 2 to 300 characters.")
    await limit("workspace_search", str(u["id"]), 30)
    async with db() as s:
        await _workspace_access(s, wid, u["id"])
        hits = await s.rows(
            "SELECT * FROM dm_workspace_search(:w,:q,:dept)",
            w=wid,
            q=" OR ".join(terms(q)),
            dept=department or None,
        )
        keywords = set(terms(q))
        hits.sort(
            key=lambda hit: len(keywords.intersection(terms(hit["excerpt"]))),
            reverse=True,
        )
        await _log_ws_activity(s, wid, u["id"], "knowledge.searched")
    for hit in hits:
        hit["excerpt"] = hit["excerpt"].replace("<b>", "").replace("</b>", "")
    return {"items": await to_thread(rank_passages, q, hits)}


@router.get("/workspaces/{wid}/usage")
async def usage(wid: UUID, u: CurrentUser):
    async with db() as s:
        access = await _workspace_access(s, wid, u["id"])
        if access["role"] not in ("owner", "admin"):
            raise HTTPException(403, "Manager access required.")
        return await s.one(
            """SELECT count(DISTINCT actor_id) AS active_members,
            count(*) FILTER(WHERE action='document.read') AS reads,
            count(*) FILTER(WHERE action='knowledge.searched') AS searches,
            count(*) FILTER(WHERE action='comment.created') AS posts
            FROM workspace_activity WHERE workspace_id=:w AND created_at>=now()-interval '30 days'""",
            w=wid,
        )


@router.patch("/workspaces/{wid}/documents/{did}/permissions")
async def permissions(wid: UUID, did: UUID, u: CurrentUser, body: AccessPolicy):
    async with db() as s:
        await owned(s, wid, u["id"])
        row = required(
            await s.one(
                """UPDATE workspace_docs SET minimum_role=:role, department=:department
            WHERE workspace_id=:w AND document_id=:d AND owner_id=:u RETURNING document_id""",
                w=wid,
                d=did,
                u=u["id"],
                role=body.minimum_role,
                department=body.department,
            )
        )
        await _log_ws_activity(s, wid, u["id"], "document.permissions.updated")
        return row
