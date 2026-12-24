"""Private Team inbox tests. Database checks use only the disposable Docker fixture."""

import os
from uuid import uuid4

import psycopg
import pytest
from app.api.v1.admin import Inquiry, InquiryStatus
from app.core.config import settings
from app.core.database import engine
from app.core.security import tokens
from app.main import app
from conftest import app_connection, owner_connection
from fastapi.testclient import TestClient
from pydantic import ValidationError

CONTACT = "/api/v1/contact"
INBOX = "/api/v1/admin/inquiries"
BODY = {"team_size": 12, "message": "   Private Team question   "}


def test_inquiry_validation():
    assert Inquiry(**BODY).organization is None
    assert Inquiry(team_size=100000, message="x" * 2000, organization="a" * 120)
    for change in (
        {"message": " " * 12},
        {"message": " 123456789 "},
        {"message": "x" * 2001},
        {"message": "bad\x00message"},
        {"organization": "x" * 121},
        {"team_size": 0},
        {"team_size": 100001},
        {"team_size": True},
        {"team_size": "12"},
        {"email": "other@example.org"},
        {"user_id": str(uuid4())},
        {"handled": True},
    ):
        with pytest.raises(ValidationError):
            Inquiry(**(BODY | change))
    with pytest.raises(ValidationError):
        InquiryStatus(handled="false")


@pytest.mark.skipif(not os.getenv("TEST_NEON"), reason="Disposable Docker only")
def test_inbox(monkeypatch, caplog):
    monkeypatch.setattr(settings, "neon_auth_base_url", "")
    with TestClient(app) as c, owner_connection() as owner, app_connection() as runtime:
        ids = []

        def account(role="user", verified=True):
            uid, sid, nonce = uuid4(), uuid4(), uuid4()
            ids.append(uid)
            owner.execute(
                """INSERT INTO users(id,email,password_hash,role,verified_at)
                   VALUES(%s,%s,'fixture',%s,CASE WHEN %s THEN now() END)""",
                (uid, f"{uid}@example.org", role, verified),
            )
            owner.execute(
                """INSERT INTO sessions(id,user_id,nonce,expires_at)
                   VALUES(%s,%s,%s,now()+interval '1 hour')""",
                (sid, uid, nonce),
            )
            return uid, {
                "Authorization": "Bearer " + tokens(uid, sid, nonce)["access_token"]
            }

        try:
            uid, user = account()
            aid, admin = account("admin")
            _, unverified = account(verified=False)
            assert c.post(CONTACT, json=BODY).status_code == 401
            assert c.post(CONTACT, headers=unverified, json=BODY).status_code == 403
            assert (
                c.post(CONTACT, headers=user, json=BODY | {"email": "fake"}).status_code
                == 422
            )
            response = c.post(
                CONTACT, headers=user, json=BODY | {"organization": "  Example  "}
            )
            assert response.json() == {"ok": True}
            assert c.get(INBOX, headers=user).status_code == 403
            assert c.get(INBOX, headers=admin, params={"offset": -1}).status_code == 422
            page = c.get(INBOX, headers=admin)
            assert "no-store" in page.headers["cache-control"]
            row = page.json()["items"][0]
            assert row == dict(
                id=row["id"],
                created_at=row["created_at"],
                email=f"{uid}@example.org",
                organization="Example",
                team_size=12,
                message=BODY["message"].strip(),
                handled=False,
            )
            path = f"{INBOX}/{row['id']}"
            assert (
                c.patch(path, headers=user, json={"handled": True}).status_code == 403
            )
            assert c.patch(path, headers=admin, json={"handled": True}).json() == {
                "ok": True
            }

            assert (
                runtime.execute("SELECT current_user").fetchone()[0] == "documind_app"
            )
            for actor in ("", "malformed", str(uid)):
                runtime.execute("SELECT set_config('documind.uid',%s,false)", (actor,))
                assert not runtime.execute("SELECT id FROM team_inquiries").fetchall()
                assert not runtime.execute(
                    "UPDATE team_inquiries SET handled=false"
                ).rowcount
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    runtime.execute(
                        """INSERT INTO team_inquiries(user_id,team_size,message)
                           VALUES(%s,2,'Forged submission')""",
                        (aid,),
                    )
            for _ in range(2):
                assert c.post(CONTACT, headers=user, json=BODY).json() == {"ok": True}
            assert c.post(CONTACT, headers=user, json=BODY).status_code == 429
            runtime.execute(
                """INSERT INTO team_inquiries(user_id,team_size,message)
                               SELECT %s,3,'Example question' FROM generate_series(1,18)""",
                (uid,),
            )
            first = c.get(INBOX, headers=admin).json()
            second = c.get(INBOX, headers=admin, params={"offset": 20}).json()
            assert first["more"] and len(first["items"]) == 20
            assert all(not item["handled"] for item in first["items"])
            assert second["items"][0] == row | {"handled": True}
            assert c.patch(path, headers=admin, json={"handled": False}).json() == {
                "ok": True
            }
            owner.execute("DELETE FROM users WHERE id=%s", (uid,))
            runtime.execute("SELECT set_config('documind.uid',%s,false)", (str(aid),))
            assert not runtime.execute(
                "SELECT id FROM team_inquiries WHERE user_id=%s", (uid,)
            ).fetchall()
            assert (
                c.patch(path, headers=admin, json={"handled": True}).status_code == 404
            )
            assert BODY["message"].strip() not in caplog.text
            assert row["email"] not in caplog.text
        finally:
            c.portal.call(engine.dispose)
            owner.execute("DELETE FROM users WHERE id=ANY(%s)", (ids,))
