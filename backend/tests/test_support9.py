"""Phase 9 support, targeting and private receipts."""

import asyncio
import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from app.api.v1 import collaboration as api
from app.core.database import engine
from app.main import app
from conftest import install_managed_auth, managed_signup
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError


def test_ticket_input_and_authority():
    for args in (
        {"category": "Unknown"},
        {"priority": "high"},
        {"user_id": str(uuid4())},
    ):
        with pytest.raises(ValidationError):
            api.TicketCreateBody(subject="A", message="B", **args)
    for message in (" ", "a" * 4001, "\x00"):
        with pytest.raises(ValidationError):
            api.TicketReply(message=message)
    for endpoint in (api.announcements, api.admin_list_tickets):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(endpoint({"role": "user", "workspace_role": "admin"}))
        assert exc.value.status_code == 403


@pytest.mark.skipif(os.getenv("TEST_NEON") != "1", reason="Disposable Docker only")
def test_support_live(monkeypatch, test_owner_connection):
    owner = test_owner_connection
    identities = install_managed_auth(monkeypatch)
    emails = tuple(f"{uuid4().hex}@example.org" for _ in range(3))
    title = uuid4().hex
    with TestClient(
        app, base_url="https://testserver", client=("192.0.2.72", 50000)
    ) as client:
        try:
            me, other, admin = (
                managed_signup(client, email, identities) for email in emails
            )
            owner.execute("UPDATE users SET role='admin' WHERE email=%s", (emails[2],))

            def call(method, path, headers=me, expected=200, **body):
                res = client.request(
                    method, "/api/v1/" + path, headers=headers, json=body or None
                )
                assert res.status_code == expected, (
                    method,
                    path,
                    res.status_code,
                    res.text[:150],
                )
                return res.json()

            call("GET", "admin/tickets", expected=403)
            call("GET", "admin/announcements", expected=403)
            ticket = call(
                "POST",
                "tickets",
                expected=201,
                subject=title,
                category="PDF upload",
                message="Stalled",
            )["ticket"]
            path = "tickets/" + ticket["id"]
            call("POST", path + "/replies", other, 404, message="hidden")
            call("POST", path + "/close", other, 404)
            call("GET", path + "/replies", other, 404)
            call("PATCH", "admin/" + path, other, 403, status="closed")
            call(
                "PATCH",
                "admin/" + path,
                admin,
                status="awaiting_user",
                priority="high",
                admin_note="Retry",
            )
            assert (
                call(
                    "GET",
                    "admin/tickets?priority=high&status=awaiting_user&q=" + title,
                    admin,
                )["items"][0]["id"]
                == ticket["id"]
            )
            assert any(
                n["title"] == "Support ticket updated"
                for n in call("GET", "notifications")
            )
            call("POST", path + "/replies", expected=201, message="Done")
            assert [
                i["message"] for i in call("GET", path + "/replies", admin)["items"]
            ] == ["Retry", "Done"]
            call("POST", path + "/close")
            call("POST", path + "/replies", expected=404, message="Too late")
            call("PATCH", "admin/" + path, admin, status="open")
            assert call("GET", "tickets")["items"][0]["status"] == "open"
            news = "admin/announcements"
            data = {
                "title": title,
                "body": "News",
                "audience": "Pro",
                "kind": "feature",
                "action": "draft",
            }
            future = (datetime.now(UTC) + timedelta(days=1)).isoformat()
            aid = call("POST", news, admin, 201, **data)["id"]
            post = news + "/" + aid
            read = "notifications/" + aid + "/read"
            call("PATCH", read, expected=404)
            data.update(action="publish")
            call("PATCH", post, admin, **data)
            call("PATCH", read, expected=404)
            data.update(audience="Free", action="schedule")
            call(
                "PATCH", post, admin, 422, publish_at=future, expires_at=future, **data
            )
            call("PATCH", post, admin, publish_at=future, **data)
            call("PATCH", read, expected=404)
            owner.execute(
                "UPDATE announcements SET publish_at=now() WHERE id=%s", (aid,)
            )
            assert call("PATCH", read)["read_at"]
            assert not next(
                n for n in call("GET", "notifications", other) if n["id"] == aid
            )["read_at"]
            assert call("POST", "notifications/read-all", other)["updated"] >= 1
            assert call("POST", "notifications/read-all", other)["updated"] == 0
            owner.execute(
                "UPDATE announcements SET publish_at=now()-interval '1 day',expires_at=now() WHERE id=%s",
                (aid,),
            )
            call("PATCH", read, expected=404)
            call("POST", post + "/archive", admin)
            call("PATCH", post, admin, 404, publish_at=future, **data)
        finally:
            client.portal.call(engine.dispose)
            owner.execute("DELETE FROM announcements WHERE title=%s", (title,))
            owner.execute("DELETE FROM users WHERE email IN (%s,%s,%s)", emails)
            owner.execute(
                'DELETE FROM neon_auth."user" WHERE email IN (%s,%s,%s)', emails
            )
