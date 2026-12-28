"""Exercise role checks and subscription changes only on disposable accounts."""

import os
from datetime import timedelta

import pytest
import test_admin_users

accounts = test_admin_users.accounts

pytestmark = pytest.mark.skipif(
    not os.getenv("TEST_NEON"), reason="Disposable Docker only"
)
ADMIN = "/api/v1/admin"


def test_business_conversion_and_extension(accounts):
    client, db, create, aid, auth = accounts
    uid, _ = create()
    iid = db.execute(
        "INSERT INTO team_inquiries(user_id,team_size,message) VALUES (%s,5,'Example inquiry') RETURNING id",
        (uid,),
    ).fetchone()[0]
    url = f"{ADMIN}/inquiries/{iid}"
    assert (
        client.patch(
            url + "/workflow", headers=auth, json={"workflow_status": "in_review"}
        ).status_code
        == 200
    )
    grant = {"seats": 5, "days": 30}
    assert (
        client.post(url + "/approve-grant", headers=auth, json=grant).status_code == 403
    )
    db.execute("UPDATE sessions SET admin_step_up_at=now() WHERE user_id=%s", (aid,))
    assert (
        client.post(url + "/approve-grant", headers=auth, json=grant).status_code == 200
    )

    def expiry():
        return db.execute(
            "SELECT period_end FROM subscriptions WHERE user_id=%s AND status='active'",
            (uid,),
        ).fetchone()[0]

    initial = expiry()
    too_long = {"expected": "Business", "days": 365}
    assert (
        client.post(
            f"{ADMIN}/subscriptions/{uid}/extend", headers=auth, json=too_long
        ).status_code
        == 409
    )
    assert expiry() == initial
    sub = f"{ADMIN}/subscriptions/{uid}"
    body = {"expected": "Business", "days": 7}
    assert client.post(sub + "/extend", headers=auth, json=body).status_code == 200
    assert expiry() == initial + timedelta(days=7)
    assert (
        client.post(url + "/approve-grant", headers=auth, json=grant).status_code == 409
    )
    assert (
        client.post(sub + "/revoke", headers=auth, json={"expected": "Pro"}).status_code
        == 409
    )
    assert (
        client.post(
            sub + "/revoke", headers=auth, json={"expected": "Business"}
        ).status_code
        == 200
    )
    other, _ = create("admin")
    assert (
        client.post(
            f"{ADMIN}/subscriptions/{other}/extend", headers=auth, json=body
        ).status_code
        == 403
    )


def test_ticket_public_reply_and_private_note(accounts):
    client, db, create, aid, auth = accounts
    uid, user = create()
    tid = db.execute(
        "INSERT INTO support_tickets(user_id,subject,message) VALUES (%s,'Question','Help') RETURNING id",
        (uid,),
    ).fetchone()[0]
    url = f"{ADMIN}/tickets/{tid}/workflow"
    body = {
        "status": "awaiting_user",
        "priority": "high",
        "assigned_to": str(aid),
        "reply": "Public reply",
        "internal_note": "Private note",
    }
    assert client.patch(url, headers=user, json=body).status_code == 403
    assert client.patch(url, headers=auth, json=body).status_code == 200
    replies = client.get(f"/api/v1/tickets/{tid}/replies", headers=user)
    assert "Public reply" in replies.text and "Private note" not in replies.text
    for status in ("closed", "open"):
        assert (
            client.patch(url, headers=auth, json={"status": status}).status_code == 200
        )
