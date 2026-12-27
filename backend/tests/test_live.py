"""Opt-in test with ephemeral accounts on the configured database."""

import os
from uuid import uuid4

import pytest
from app.core.config import settings
from app.main import app
from conftest import install_managed_auth, managed_pair, owner_connection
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
            assert any(term in prompt for term in ("Orchid", "7800"))
            usage.tokens += 12
            yield "Orchid is in Jaipur [1]."

    if not os.getenv("TEST_MODEL"):
        for module in (chat, summaries):
            monkeypatch.setattr(module, "provider", Mock)
    identities = install_managed_auth(monkeypatch)
    email = f"{uuid4().hex}@example.org"
    other = f"{uuid4().hex}@example.org"
    active_email = f"{uuid4().hex}@example.org"
    with TestClient(app, base_url="https://testserver", client=("192.0.2.4", 50000)) as client:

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
            pair = managed_pair(client, email, identities)
            assert req("GET", "auth/me", headers=headers(pair))["email"] == email
            token = {"refresh_token": pair["refresh_token"]}
            fresh = req("POST", "auth/refresh", json=token)
            req("POST", "auth/refresh", 401, json=token)
            req("POST", "auth/logout", headers=headers(fresh))
            req("GET", "auth/me", 401, headers=headers(fresh))
            h = headers(managed_pair(client, active_email, identities))
            b = headers(managed_pair(client, other, identities))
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
            task = {"action": "extract", "document_id": did}
            req("POST", "tools", 404, headers=h, json=task)
            req("POST", path + "/cancel", headers=h)
            req("POST", path + "/retry", headers=b, status=409)
            req("POST", path + "/retry", headers=h, status=202)
            req("POST", path + "/resume", headers=h)
            assert req("GET", "documents", headers=h)[0]["status"] == "ready"
            assert req("GET", "documents", headers=b) == []
            req("POST", "tools", 404, headers=b, json=task)
            assert "Orchid" in req("POST", "tools", headers=h, json=task)["csv"]
            assert not req(
                "POST", "tools", headers=h, json=dict(task, fields_only=True)
            )["items"]
            assert req("POST", "tools", headers=h, json=dict(task, action="study"))[
                "items"
            ]
            req("PATCH", path, 404, json={"filename": "wrong.pdf"}, headers=b)
            req("PATCH", path, 422, json={"filename": "wrong"}, headers=h)
            assert (
                req("PATCH", path, json={"filename": "  Orchid.pdf  "}, headers=h)[
                    "filename"
                ]
                == "Orchid.pdf"
            )
            req("DELETE", path, 404, headers=b)
            question = {
                "question": "Where is the Orchid research centre?",
                "document_id": did,
            }
            req("POST", "chat", 404, json=question, headers=b)
            if not os.getenv("TEST_MODEL"):

                class Failed(Mock):
                    async def stream(self, system, prompt, usage):
                        yield "partial"
                        raise RuntimeError("test failure")

                with monkeypatch.context() as scoped:
                    scoped.setattr(chat, "provider", Failed)
                    failed = client.post("/api/v1/chat", headers=h, json=question)
                    assert json.loads(failed.text.splitlines()[-1])["status"] == 502
                assert req("GET", "chat", headers=h) == []
                with owner_connection() as conn:
                    assert conn.execute(
                        """SELECT questions_asked,
                        (SELECT count(*) FROM ai_charges WHERE user_id=u.id AND state='reserved')
                        FROM usage_records r JOIN users u ON u.id=r.user_id WHERE u.email=%s""",
                        (active_email,),
                    ).fetchone() == (0, 0)
            overview = dict(question, question="What are the main ideas?")
            req("POST", "chat", 404, json=overview, headers=b)
            summary_events = [
                json.loads(line)
                for line in client.post(
                    "/api/v1/chat", headers=h, json=overview
                ).iter_lines()
            ]
            assert summary_events[-1]["citations"][0]["document_id"] == did
            req("DELETE", "chat/" + summary_events[0]["conversation_id"], headers=h)
            events = [
                json.loads(line)
                for line in client.post(
                    "/api/v1/chat", headers=h, json=question
                ).iter_lines()
            ]
            assert events[-1].get("citations"), events[-1]
            ref = events[-1]["citations"][0]
            assert ref["document_id"] == did and ref["page"] == 1
            page_url = "/api/v1/" + path + "/pages/1"
            params = {
                "chunk_id": ref["chunk_id"],
                "offset": ref["offset"],
                "length": len(ref["snippet"]),
            }
            assert client.get(page_url, params=params, headers=b).status_code == 404
            image = client.get(page_url, params=params, headers=h)
            assert (
                image.status_code == 200 and image.headers.get("x-highlighted") == "1"
            )
            preview = {"format": "thumbnail"}
            assert client.get(page_url, params=preview, headers=b).status_code == 404
            thumbnail = client.get(page_url, params=preview, headers=h)
            assert thumbnail.status_code == 200
            assert thumbnail.headers["content-type"] == "image/jpeg"
            assert thumbnail.headers["cache-control"] == "private, no-store"
            assert thumbnail.content.startswith(b"\xff\xd8")
            pixmap = pymupdf.Pixmap(thumbnail.content)
            assert max(pixmap.width, pixmap.height) <= 260
            assert (
                client.get(
                    page_url, params={"chunk_id": str(uuid4())}, headers=h
                ).status_code
                == 404
            )
            miss = client.post(
                "/api/v1/chat",
                headers=h,
                json={"question": "Where did the ZX-9184 biplane land?"},
            )
            skipped = [json.loads(line) for line in miss.iter_lines()]
            assert (
                skipped[-1]["citations"] == []
                and "could not find" in skipped[1]["delta"]
            )
            cid = events[0]["conversation_id"]
            req("PATCH", "chat/" + cid, 404, headers=b, json={"title": "Other"})
            for title in ("   ", "x" * 71):
                req("PATCH", "chat/" + cid, 422, headers=h, json={"title": title})
            assert req(
                "PATCH", "chat/" + cid, headers=h, json={"title": "  Revised  "}
            ) == {"title": "Revised"}
            hidden = req("GET", "chat/" + cid, 404, headers=b)
            assert hidden == req("GET", "chat/" + str(uuid4()), 404, headers=b)
            with owner_connection() as conn:
                empty = conn.execute(
                    """INSERT INTO conversations(user_id,title)
                SELECT id,'Empty' FROM users WHERE email=%s RETURNING id""",
                    (active_email,),
                ).fetchone()[0]
            assert req("GET", "chat/" + str(empty), headers=h) == []
            req("DELETE", "chat/" + str(empty), headers=h)
            assert "Jaipur" in req("GET", "chat/" + cid, headers=h)[1]["content"]
            assert (
                "Jaipur"
                in req("POST", "summaries/" + did, headers=h, json={"mode": "short"})[
                    "text"
                ]
            )
            if not os.getenv("TEST_MODEL"):
                # The normal read hits the cache even when the provider fails.
                class Offline(Mock):
                    def stream(self, system, prompt, usage):
                        raise RuntimeError("provider offline")

                monkeypatch.setattr(summaries, "provider", Offline)
                cached = req(
                    "POST", "summaries/" + did, headers=h, json={"mode": "short"}
                )
                req(
                    "POST",
                    "summaries/" + did,
                    502,
                    headers=h,
                    json={"mode": "short", "regenerate": True},
                )
                assert (
                    req("POST", "summaries/" + did, headers=h, json={"mode": "short"})
                    == cached
                )
                monkeypatch.setattr(summaries, "provider", Mock)
                assert (
                    req(
                        "POST",
                        "summaries/" + did,
                        headers=h,
                        json={"mode": "short", "regenerate": True},
                    )
                    == cached
                )
            req("DELETE", "chat/" + cid, 404, headers=b)
            assert req("GET", "chat/" + cid, headers=h)
            req("DELETE", "chat/" + cid, headers=h)
            req("GET", "chat/" + cid, 404, headers=h)
            assert any(d["id"] == did for d in req("GET", "documents", headers=h))
            # Leave a separate thread in place for the PDF cascade check below.
            second = client.post("/api/v1/chat", headers=h, json=question)
            cid = json.loads(next(second.iter_lines()))["conversation_id"]
            assert req("GET", "chat/" + cid, headers=h)
            # Whole-library search must find OCR and structured rows without joining other owners.
            from test_phase_b import scan, table

            for sample, prompt, expected, page_number in [
                (table(), "What is the revenue for Goa?", "7800", 1),
                (scan(), "What is the Orchid number?", "4900", 2),
            ]:
                added = req(
                    "POST",
                    "documents",
                    202,
                    headers=h,
                    files={"file": ("data.pdf", sample, "application/pdf")},
                )["id"]
                resource = "documents/" + added
                req("POST", resource + "/resume", headers=h)
                assert (
                    next(
                        d
                        for d in req("GET", "documents", headers=h)
                        if d["id"] == added
                    )["status"]
                    == "ready"
                )
                if not os.getenv("TEST_MODEL"):
                    response = client.post(
                        "/api/v1/chat", headers=h, json={"question": prompt}
                    )
                    events = [json.loads(line) for line in response.iter_lines()]
                    citation = events[-1]["citations"][0]
                    assert (
                        citation["document_id"] == added
                        and citation["page"] == page_number
                    )
                    assert expected in citation["snippet"]
                comparison = {
                    "action": "compare",
                    "document_id": did,
                    "other_id": added,
                }
                result = req("POST", "tools", headers=h, json=comparison)
                assert any(item["right"] for item in result["items"])
                req("POST", "tools", 404, headers=b, json=comparison)
                req("DELETE", resource, headers=h)
            req("DELETE", path, headers=h)
            req("GET", "chat/" + cid, 404, headers=h)
        finally:
            from app.core.database import engine

            client.portal.call(engine.dispose)
            with owner_connection() as conn:
                for (doc,) in conn.execute(
                    "SELECT id FROM documents WHERE user_id IN (SELECT id FROM users WHERE email IN (%s,%s,%s))",
                    (email, other, active_email),
                ):
                    (settings.storage / f"{doc}.pdf").unlink(missing_ok=True)
                conn.execute(
                    "DELETE FROM documents WHERE user_id IN (SELECT id FROM users WHERE email IN (%s,%s,%s))",
                    (email, other, active_email),
                )
                conn.execute(
                    "DELETE FROM users WHERE email IN (%s,%s,%s)",
                    (email, other, active_email),
                )
                conn.execute(
                    'DELETE FROM neon_auth."user" WHERE email IN (%s,%s,%s)',
                    (email, other, active_email),
                )
