"""Use disposable users and records on an isolated migration 011 database."""

import asyncio
import os
import secrets
from uuid import uuid4

import psycopg
import pytest
from app import main as main_module
from app.api.v1 import auth
from app.core.config import settings
from app.core.database import engine
from app.main import app
from conftest import (
    app_connection,
    install_managed_auth,
    managed_signup,
    owner_connection,
)
from fastapi import HTTPException, Response
from fastapi.testclient import TestClient
from starlette.requests import Request


def test_developer_key_routes_are_removed(monkeypatch):
    async def no_rate_limit(_request):
        return None

    monkeypatch.setattr(main_module, "by_ip", no_rate_limit)
    client = TestClient(app, raise_server_exceptions=False)
    routes = [
        ("GET", "/api/v1/keys"),
        ("POST", "/api/v1/keys"),
        ("DELETE", "/api/v1/keys/00000000-0000-0000-0000-000000000001"),
        ("GET", "/api/v1/developer/documents"),
        (
            "GET",
            "/api/v1/developer/documents/00000000-0000-0000-0000-000000000001/pages/1",
        ),
    ]
    for method, path in routes:
        assert client.request(method, path).status_code == 404
        assert (
            client.request(
                method, path, headers={"X-API-Key": "dm_" + "a" * 43}
            ).status_code
            == 404
        )


def test_google_binding(monkeypatch):
    monkeypatch.setattr(settings, "neon_auth_base_url", "https://auth.example.org")
    monkeypatch.setattr(settings, "auth_origin", "https://example.org")
    response = Response()
    monkeypatch.setattr(
        auth, "exchange", lambda *_: {"url": "https://evil.example.org/"}
    )
    with pytest.raises(HTTPException):
        asyncio.run(auth.google_start(response))
    monkeypatch.setattr(
        auth,
        "exchange",
        lambda *_: {
            "url": "https://auth.example.org/init",
            "challenge": {"test": "fixture"},
        },
    )
    result = asyncio.run(auth.google_start(response))
    assert set(result) == {"url", "state"}
    state = result["state"]
    cookie = response.headers["set-cookie"].split(";")[0].split("=", 1)[1]
    assert "HttpOnly" in response.headers["set-cookie"]
    proof = auth.GoogleProof(state=state, verifier=secrets.token_urlsafe())

    def finish(value):
        request = Request(
            {"type": "http", "headers": [(b"cookie", ("dm_oauth=" + value).encode())]}
        )
        return asyncio.run(auth.google_identity(proof, request, response))

    identity = dict(id=str(uuid4()), email="qa@example.org", emailVerified=False)

    def checked(action, body):
        assert body["challenge"] == {"test": "fixture"}
        return identity

    monkeypatch.setattr(auth, "exchange", checked)
    with pytest.raises(HTTPException):
        finish(cookie)
    identity["emailVerified"] = True
    with pytest.raises(HTTPException):
        finish("wrong")
    with pytest.raises(HTTPException):
        finish(auth.oauth_cookie("wrong", {"test": "fixture"}))
    assert finish(cookie) == identity


@pytest.mark.skipif(not os.getenv("TEST_PHASE_A"), reason="Isolated Neon only")
def test_access(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "storage", tmp_path)
    accounts = [uuid4().hex + "@example.org" for _ in range(3)]
    with (
        TestClient(
            app, base_url="https://testserver", raise_server_exceptions=False
        ) as c,
        owner_connection() as conn,
    ):

        def api(h, path, method="GET", status=200, **payload):
            res = c.request(method, "/api/v1/" + path, headers=h, json=payload or None)
            assert res.status_code == status, (method, path, res.status_code)
            return res.json()

        identities = install_managed_auth(monkeypatch)

        def signup(email):
            return managed_signup(c, email, identities)

        def doc(owner):
            did = uuid4()
            conn.execute(
                "INSERT INTO documents(id,user_id,filename,storage_key,status,size_bytes,page_count) VALUES(%s,%s,'demo.pdf',%s,'ready',10,1)",
                (did, owner, str(did)),
            )
            conn.execute(
                "INSERT INTO document_pages(user_id,document_id,page_number,content) VALUES(%s,%s,1,'sample')",
                (owner, did),
            )
            return str(did)

        try:
            a, b, c_user = map(signup, accounts)
            uid, bid = [api(h, "auth/me")["id"] for h in (a, b)]
            did, private, foreign = doc(uid), doc(uid), doc(bid)
            wid = api(a, "workspaces", "POST", 201, name="Readers")["id"]
            path = "workspaces/" + wid
            docs = path + "/documents/"
            page = docs + did + "/pages/1"
            api(a, docs + did, "POST")
            api(a, docs + foreign, "POST", 404)
            api(a, path + "/members", "POST", email=accounts[1])
            assert not api(b, "workspaces")[0]["accepted"]
            api(b, page, status=404)
            api(c_user, path + "/accept", "POST", 404)
            api(b, path + "/accept", "POST")
            assert api(b, page)["content"] == "sample"
            assert len(api(b, path)["documents"]) == 1
            api(b, docs + private + "/pages/1", status=404)
            api(b, docs + did, "DELETE", 404)
            api(b, path, "DELETE", 404)
            for method, route in (
                ("GET", "keys"),
                ("POST", "keys"),
                ("DELETE", "keys/00000000-0000-0000-0000-000000000001"),
                ("GET", "developer/documents"),
                (
                    "GET",
                    "developer/documents/" + did + "/pages/1",
                ),
            ):
                api(a, route, method, 404)
            legacy = {"X-API-Key": "dm_" + secrets.token_urlsafe(32)}
            api(legacy, "developer/documents", status=404)
            api(legacy, "developer/documents/" + did + "/pages/1", status=404)
            api(legacy, "auth/me", status=401)
            api(a, docs + did, "DELETE")
            api(b, page, status=404)
            api(a, docs + did, "POST")
            api(a, path + "/members/" + bid, "DELETE")
            api(b, page, status=404)
            for email, status in ((accounts[1], 403), (accounts[0], 200)):
                state = secrets.token_urlsafe(32)
                c.cookies.set("dm_oauth", auth.oauth_cookie(state, {"test": "fixture"}))
                api(
                    a,
                    "auth/delete-account",
                    "POST",
                    status,
                    google=dict(state=state, verifier=email),
                    confirmation="DELETE",
                )
            for name in ("workspaces", "workspace_docs"):
                assert not conn.execute(
                    "SELECT 1 FROM " + name + " WHERE owner_id=%s", (uid,)
                ).fetchone()
        finally:
            conn.execute(
                "DELETE FROM documents WHERE user_id IN (SELECT id FROM users WHERE email=ANY(%s))",
                (accounts,),
            )
            conn.execute("DELETE FROM users WHERE email=ANY(%s)", (accounts,))
            conn.execute(
                'DELETE FROM neon_auth."user" WHERE email=ANY(%s)', (accounts,)
            )
            c.portal.call(engine.dispose)


@pytest.mark.skipif(not os.getenv("TEST_PHASE_A"), reason="Disposable database only")
def test_runtime_rls_boundaries():
    """The runtime role sees only its tenant, cannot forge rows, and cannot read secrets."""
    owner_id, other_id, document_id = uuid4(), uuid4(), uuid4()
    owner_email = f"{owner_id.hex}@example.org"
    other_email = f"{other_id.hex}@example.org"
    with owner_connection() as owner:
        owner.execute(
            "INSERT INTO users(id,email,password_hash,name) VALUES(%s,%s,'fixture-hash','QA'),(%s,%s,'fixture-hash','QA')",
            (owner_id, owner_email, other_id, other_email),
        )
        owner.execute(
            "INSERT INTO documents(id,user_id,filename,storage_key,status) VALUES(%s,%s,'rls.pdf',%s,'ready')",
            (document_id, owner_id, str(document_id)),
        )
        plan_id = owner.execute("SELECT id FROM plans WHERE name='Pro'").fetchone()[0]
        owner.execute(
            "INSERT INTO subscriptions(user_id,plan_id,provider,external_id,status) VALUES(%s,%s,'qa',%s,'active'),(%s,%s,'qa',%s,'active')",
            (owner_id, plan_id, str(owner_id), other_id, plan_id, str(other_id)),
        )
        owner.execute(
            "INSERT INTO payments(user_id,amount_minor,provider,external_id,status) VALUES(%s,100,'qa',%s,'captured'),(%s,100,'qa',%s,'captured')",
            (owner_id, str(owner_id), other_id, str(other_id)),
        )
        usage_ids = dict(
            owner.execute(
                "INSERT INTO usage_records(user_id,period_start,period_end) "
                "SELECT uid,date_trunc('month',now()),date_trunc('month',now())+interval '1 month' "
                "FROM unnest(%s::uuid[]) uid RETURNING user_id,id",
                ([owner_id, other_id],),
            ).fetchall()
        )
        for uid, usage_id in usage_ids.items():
            owner.execute(
                "INSERT INTO ai_charges(user_id,usage_id,operation,model,tokens,micros,state,expires_at) "
                "VALUES(%s,%s,'qa','qa',1,1,'complete',now())",
                (uid, usage_id),
            )
        foreign_subscription = owner.execute(
            "SELECT id FROM subscriptions WHERE user_id=%s", (other_id,)
        ).fetchone()[0]
    try:
        with app_connection() as runtime:
            assert runtime.execute("SELECT count(*) FROM documents").fetchone()[0] == 0
            assert (
                runtime.execute("SELECT count(*) FROM subscriptions").fetchone()[0] == 0
            )
            assert runtime.execute("SELECT count(*) FROM payments").fetchone()[0] == 0
            assert (
                runtime.execute("SELECT count(*) FROM usage_records").fetchone()[0] == 0
            )
            assert runtime.execute("SELECT count(*) FROM ai_charges").fetchone()[0] == 0
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                runtime.execute("SELECT password_hash FROM users LIMIT 1")
            runtime.rollback()
            with runtime.transaction():
                runtime.execute(
                    "SELECT set_config('documind.uid',%s,true)", (str(owner_id),)
                )
                assert runtime.execute(
                    "SELECT id FROM documents WHERE id=%s", (document_id,)
                ).fetchall() == [(document_id,)]
                for table in (
                    "subscriptions",
                    "payments",
                    "usage_records",
                    "ai_charges",
                ):
                    assert runtime.execute(
                        f"SELECT user_id FROM {table}"
                    ).fetchall() == [(owner_id,)]
            with runtime.transaction():
                runtime.execute(
                    "SELECT set_config('documind.uid',%s,true)", (str(other_id),)
                )
                assert (
                    runtime.execute(
                        "SELECT id FROM documents WHERE id=%s", (document_id,)
                    ).fetchall()
                    == []
                )
                for table in (
                    "subscriptions",
                    "payments",
                    "usage_records",
                    "ai_charges",
                ):
                    assert runtime.execute(
                        f"SELECT user_id FROM {table}"
                    ).fetchall() == [(other_id,)]
            with runtime.transaction():
                runtime.execute("SELECT set_config('documind.uid','not-a-uuid',true)")
                assert (
                    runtime.execute("SELECT count(*) FROM documents").fetchone()[0] == 0
                )
                for table in (
                    "subscriptions",
                    "payments",
                    "usage_records",
                    "ai_charges",
                ):
                    assert (
                        runtime.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                        == 0
                    )
            with runtime.transaction():
                runtime.execute(
                    "SELECT set_config('documind.uid',%s,true)", (str(owner_id),)
                )
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    runtime.execute(
                        "INSERT INTO documents(user_id,filename,storage_key) VALUES(%s,'forged.pdf','forged')",
                        (other_id,),
                    )
            with runtime.transaction():
                runtime.execute(
                    "SELECT set_config('documind.uid',%s,true)", (str(owner_id),)
                )
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    runtime.execute(
                        "INSERT INTO payments(user_id,amount_minor,provider,external_id,status) VALUES(%s,1,'qa',%s,'captured')",
                        (other_id, uuid4().hex),
                    )
            with runtime.transaction():
                runtime.execute(
                    "SELECT set_config('documind.uid',%s,true)", (str(owner_id),)
                )
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    runtime.execute(
                        "INSERT INTO payments(user_id,subscription_id,amount_minor,provider,external_id,status) "
                        "VALUES(%s,%s,1,'qa',%s,'captured')",
                        (owner_id, foreign_subscription, uuid4().hex),
                    )
    finally:
        with owner_connection() as owner:
            owner.execute("DELETE FROM users WHERE id IN (%s,%s)", (owner_id, other_id))
