"""Opt-in test with ephemeral accounts on the configured database."""

import os
from uuid import uuid4

import psycopg
import pytest
from app.core.config import settings
from app.main import app
from fastapi.testclient import TestClient


@pytest.mark.skipif(not os.getenv("TEST_NEON"), reason="Requires Neon")
def test_live(monkeypatch) -> None:
    monkeypatch.setattr(settings, "neon_auth_base_url", "")
    import json

    import pymupdf
    from app.api.v1 import chat, summaries

    class Mock:
        model = "test"

        async def stream(self, system, prompt, usage):
            assert "Orchid" in prompt
            usage.tokens += 12
            yield "Orchid is in Jaipur [1]."

    if not os.getenv("TEST_MODEL"):
        for module in (chat, summaries):
            monkeypatch.setattr(module, "provider", Mock)
    email = f"{uuid4().hex}@example.org"
    other = f"{uuid4().hex}@example.org"
    account = {"email": email, "name": "QA", "password": uuid4().hex}
    with TestClient(app) as client:

        def req(method, path, status=200, **kw):
            res = client.request(method, "/api/v1/" + path, **kw)
            assert res.status_code == status, (
                path,
                res.status_code,
                res.headers.get("x-request-id"),
            )
            return res.json()

        def headers(pair):
            return {"Authorization": "Bearer " + pair["access_token"]}

        try:
            pair = req("POST", "auth/signup", 201, json=account)
            assert req("GET", "auth/me", headers=headers(pair))["email"] == email
            token = {"refresh_token": pair["refresh_token"]}
            fresh = req("POST", "auth/refresh", json=token)
            req("POST", "auth/refresh", 401, json=token)
            req("POST", "auth/logout", headers=headers(fresh))
            req("GET", "auth/me", 401, headers=headers(fresh))
            h = headers(req("POST", "auth/login", json=account))
            b = headers(
                req("POST", "auth/signup", 201, json=dict(account, email=other))
            )
            pdf = pymupdf.open()
            pdf.new_page().insert_text(
                (72, 72), "The Orchid research centre is in Jaipur, Rajasthan."
            )
            did = req(
                "POST",
                "documents",
                202,
                headers=h,
                files={"file": ("sample.pdf", pdf.tobytes(), "application/pdf")},
            )["id"]
            path = "documents/" + did
            assert req("GET", "documents", headers=h)[0]["status"] == "pending"
            req("POST", path + "/cancel", headers=h)
            req("POST", path + "/retry", headers=b, status=409)
            req("POST", path + "/retry", headers=h, status=202)
            req("POST", path + "/resume", headers=h)
            assert req("GET", "documents", headers=h)[0]["status"] == "ready"
            assert req("GET", "documents", headers=b) == []
            req("PATCH", path, 404, json={"filename": "wrong"}, headers=b)
            req("DELETE", path, 404, headers=b)
            question = {
                "question": "Where is the Orchid research centre?",
                "document_id": did,
            }
            req("POST", "chat", 404, json=question, headers=b)
            events = [
                json.loads(line)
                for line in client.post(
                    "/api/v1/chat", headers=h, json=question
                ).iter_lines()
            ]
            assert events[-1].get("citations"), events[-1]
            cid = events[0]["conversation_id"]
            assert not req("GET", "chat/" + cid, headers=b)
            assert "Jaipur" in req("GET", "chat/" + cid, headers=h)[1]["content"]
            assert (
                "Jaipur"
                in req("POST", "summaries/" + did, headers=h, json={"mode": "short"})[
                    "text"
                ]
            )
            req("DELETE", path, headers=h)
            assert not req("GET", "chat/" + cid, headers=h)
        finally:
            from app.core.database import engine

            client.portal.call(engine.dispose)
            with psycopg.connect(settings.database_url.get_secret_value()) as conn:
                for (doc,) in conn.execute(
                    "SELECT id FROM documents WHERE user_id IN (SELECT id FROM users WHERE email IN (%s,%s))",
                    (email, other),
                ):
                    (settings.storage / f"{doc}.pdf").unlink(missing_ok=True)
                conn.execute("DELETE FROM users WHERE email IN (%s,%s)", (email, other))
