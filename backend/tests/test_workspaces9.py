"""Regression tests for workspace isolation and collaboration."""

import os
from uuid import uuid4

import pytest
from app.api.v1.access import Invitation, Sharing
from app.api.v1.collaboration import CommentCreateBody, WorkspaceTransferBody
from app.core.database import engine
from app.main import app
from conftest import (
    app_connection,
    install_managed_auth,
    managed_signup,
    owner_connection,
)
from fastapi.testclient import TestClient
from pydantic import ValidationError


def test_workspace_inputs():
    target = uuid4()
    assert (
        WorkspaceTransferBody(new_owner_id=str(target), confirm="TRANSFER").new_owner_id
        == target
    )
    assert CommentCreateBody(body="Reply", parent_id=str(target)).parent_id == target
    with pytest.raises(ValidationError):
        Invitation(email="qa@example.org", expires_days=0)
    with pytest.raises(ValidationError):
        Sharing(minimum_role="unknown")


def test_local_passage_ranking(monkeypatch):
    from app.api.v1.access import rank_passages
    from app.services import embeddings

    def fake_embed(texts, query=False):
        if query:
            assert texts == ["quartz"]
            return [[1,0]]
        assert texts == ["guide","mineral"]
        return [[0,1],[1,0]]

    monkeypatch.setattr(embeddings,"embed",fake_embed)
    hits = [{"excerpt":"guide"},{"excerpt":"mineral"}]
    assert rank_passages("quartz",hits) == hits[::-1]


@pytest.mark.skipif(not os.getenv("TEST_PHASE_A"), reason="Disposable database only")
def test_workspace_isolation(monkeypatch):
    accounts = [uuid4().hex + "@example.org" for _ in range(3)]
    with (
        TestClient(app, base_url="https://testserver") as client,
        owner_connection() as conn,
    ):

        def api(user, path, method="GET", status_code=200, **payload):
            response = client.request(
                method, "/api/v1/" + path, headers=user, json=payload or None
            )
            assert response.status_code == status_code, (path, response.text[:300])
            return response.json()

        try:
            identities = install_managed_auth(monkeypatch)
            a, b, c = [managed_signup(client, email, identities) for email in accounts]
            uid, bid, cid = [api(user, "auth/me")["id"] for user in (a, b, c)]
            did = str(uuid4())
            conn.execute(
                "INSERT INTO documents(id,user_id,filename,storage_key,status,size_bytes,page_count) VALUES(%s,%s,'guide.pdf',%s,'ready',10,1)",
                (did, uid, did),
            )
            conn.execute(
                "INSERT INTO document_pages(user_id,document_id,page_number,content) VALUES(%s,%s,1,'quartz guide')",
                (uid, did),
            )
            wid, other = [
                api(a, "workspaces", "POST", 201, name=name)["id"]
                for name in ("A", "B")
            ]
            ws = "workspaces/" + wid
            foreign = "workspaces/" + other
            doc = ws + "/documents/" + did
            page = doc + "/pages/1"
            api(a, foreign + "/comments", "POST", 201, body="Secret")
            api(a, ws + "/members", "POST", email=accounts[1])
            api(b, ws + "/accept", "POST")
            with app_connection() as runtime, runtime.transaction():
                runtime.execute("SELECT set_config('documind.uid',%s,true)", (bid,))
                for table in ("workspace_comments", "workspace_activity"):
                    assert not runtime.execute(
                        f"SELECT FROM {table} WHERE workspace_id=%s", (other,)
                    ).fetchall()
            api(a, ws + "/members", "POST", email=accounts[2])
            conn.execute(
                "UPDATE workspace_members SET expires_at=now()-interval '1 day' WHERE user_id=%s AND workspace_id=%s",
                (cid, wid),
            )
            api(c, ws + "/accept", "POST", 404)
            api(a, ws + "/members/" + cid, "DELETE")
            api(c, ws + "/accept", "POST", 404)
            api(
                a,
                doc,
                "POST",
                minimum_role="editor",
                department="Sales",
                approval_status="pending",
            )
            api(b, page, status_code=404)
            api(b, doc + "/approval", "PATCH", 403, status="approved")
            api(a, doc + "/approval", "PATCH", status="approved")
            assert not api(b, ws)["documents"]
            api(b, ws + "/comments", "POST", 404, body="test", document_id=did)
            assert not api(b, ws + "/knowledge?q=quartz")["items"]
            api(b, ws + "/comments", "POST", 403, body="Note", kind="note")
            role = ws + "/members/" + bid + "/role"
            api(a, role, "PATCH", role="editor")
            assert api(b, page)["content"] == "quartz guide"
            assert (
                api(b, ws + "/knowledge?q=quartz&department=Sales")["items"][0][
                    "document_id"
                ]
                == did
            )
            assert not api(b, ws + "/knowledge?q=quartz&department=Other")["items"]
            post = ws + "/comments"
            root = api(
                b,
                post,
                "POST",
                201,
                body="@" + accounts[0] + " review",
                kind="annotation",
                document_id=did,
                page_number=1,
            )["comment"]
            assert (
                conn.execute(
                    "SELECT FROM notifications WHERE user_id=%s AND title='Workspace mention'",
                    (uid,),
                ).fetchone()
                is not None
            )
            api(
                a,
                post,
                "POST",
                201,
                body="Reply",
                document_id=did,
                parent_id=root["id"],
            )
            api(
                a,
                foreign + "/comments",
                "POST",
                404,
                body="Reply",
                parent_id=root["id"],
            )
            api(a, post, "POST", 422, body="@" + accounts[2])
            api(b,doc+"/permissions","PATCH",404,minimum_role="viewer")
            api(a,doc+"/permissions","PATCH",minimum_role="admin")
            assert not api(b,post)["items"]
            api(b,page,status_code=404)
            api(a, role, "PATCH", role="admin")
            api(b, ws + "/settings", "PATCH", brand_name="Team")
            api(b, doc + "/approval", "PATCH", status="rejected")
            assert api(b, ws + "/usage")["reads"] == 1
            api(b, "admin/analytics", status_code=403)
            api(a, ws + "/transfer", "POST", 409, new_owner_id=bid, confirm="TRANSFER")
            api(a, doc, "DELETE")
            assert not api(b, post)["items"]
            api(a, ws + "/transfer", "POST", new_owner_id=bid, confirm="TRANSFER")
            assert api(b, ws)["owned"] and api(a, ws)["role"] == "admin"
        finally:
            conn.execute("DELETE FROM users WHERE email=ANY(%s)", (accounts,))
            conn.execute(
                'DELETE FROM neon_auth."user" WHERE email=ANY(%s)', (accounts,)
            )
            client.portal.call(engine.dispose)
