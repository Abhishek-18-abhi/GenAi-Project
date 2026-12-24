"""Administrator directory and complimentary access on disposable Docker only."""

import asyncio
import os
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import AsyncMock
from uuid import uuid4

import psycopg
import pytest
from app.api.v1 import billing
from app.core.config import settings
from app.core.database import engine
from app.core.security import tokens
from app.main import app
from conftest import app_connection, owner_connection
from fastapi.testclient import TestClient
from pydantic import SecretStr

pytestmark = pytest.mark.skipif(
    not os.getenv("TEST_NEON"), reason="Disposable Docker only"
)
USERS = "/api/v1/admin/users"


@pytest.fixture
def accounts(monkeypatch):
    monkeypatch.setattr(settings, "neon_auth_base_url", "")
    monkeypatch.setattr(settings, "billing_enabled", True)
    monkeypatch.setattr(settings, "razorpay_amount_minor", 9900)
    monkeypatch.setattr(settings, "razorpay_plan_id", uuid4().hex)
    for key in ("razorpay_key_secret", "razorpay_webhook_secret"):
        monkeypatch.setattr(settings, key, SecretStr(uuid4().hex))
    monkeypatch.setattr(billing.gateway, "checkout", AsyncMock())
    monkeypatch.setattr(billing.gateway, "cancel", AsyncMock())
    ids = []
    with TestClient(app) as client, owner_connection() as owner:

        def create(role="user", name=None, verified=True):
            uid, sid, nonce = uuid4(), uuid4(), uuid4()
            ids.append(uid)
            owner.execute(
                """INSERT INTO users(id,email,name,password_hash,role,verified_at)
                   VALUES(%s,%s,%s,'fixture',%s,CASE WHEN %s THEN now() END)""",
                (uid, f"{uid}@example.org", name, role, verified),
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
            aid, admin = create("admin")
            yield client, owner, create, aid, admin
        finally:
            client.portal.call(engine.dispose)
            owner.execute("DELETE FROM users WHERE id=ANY(%s)", (ids,))


def test_directory_and_permissions(accounts):
    client, _, create, aid, admin = accounts
    uid, user = create()
    path = f"{USERS}/{uid}/pro"
    assert client.get(USERS).status_code == 401
    assert client.get(USERS, headers=user).status_code == 403
    assert client.patch(path, headers=user, json={"enabled": True}).status_code == 403
    assert client.get(USERS, headers=admin, params={"offset": -1}).status_code == 422
    for body in ({"enabled": "true"}, {"enabled": True, "role": "admin"}):
        assert client.patch(path, headers=admin, json=body).status_code == 422
    assert (
        client.patch(
            f"{USERS}/{uuid4()}/pro", headers=admin, json={"enabled": True}
        ).status_code
        == 404
    )
    with app_connection() as runtime:
        runtime.execute("SELECT set_config('documind.uid',%s,false)", (str(uid),))
        runtime.execute("SELECT set_config('documind.operation','admin_pro',false)")
        assert not runtime.execute("SELECT * FROM dm_admin_users(0,'')").fetchall()
        assert runtime.execute("SELECT dm_admin_pro(%s,true)", (aid,)).fetchone() == (
            "forbidden",
        )

    marker = "Tester_" + uuid4().hex
    pending, _ = create(name=marker, verified=False)
    for _ in range(20):
        create(name=marker)
    first = client.get(USERS, headers=admin, params={"q": marker.lower()})
    assert "no-store" in first.headers["cache-control"]
    assert len(first.json()["items"]) == 20 and first.json()["more"]
    last = client.get(USERS, headers=admin, params={"q": marker, "offset": 20}).json()
    assert last == {
        "items": [
            dict(
                id=str(pending),
                name=marker,
                email=f"{pending}@example.org",
                verified=False,
                plan="Free",
                complimentary=False,
                can_grant=True,
            )
        ],
        "more": False,
    }
    assert (
        client.patch(
            f"{USERS}/{pending}/pro", headers=admin, json={"enabled": True}
        ).status_code
        == 200
    )
    row = client.get(USERS, headers=admin, params={"q": str(pending).upper()}).json()[
        "items"
    ][0]
    assert row == last["items"][0] | dict(
        plan="Pro", complimentary=True, can_grant=False
    )


def test_grant_revoke_and_no_billing(accounts):
    client, owner, create, aid, admin = accounts
    uid, user = create()

    def change(enabled):
        return client.patch(
            f"{USERS}/{uid}/pro", headers=admin, json={"enabled": enabled}
        ).json()

    def usage():
        return client.get("/api/v1/usage", headers=user).json()

    before = usage()["usage"]
    assert before["name"] == "Free"
    with app_connection() as runtime:
        runtime.execute("SELECT set_config('documind.uid',%s,false)", (str(uid),))
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            runtime.execute(
                """INSERT INTO subscriptions(user_id,plan_id,provider,status)
                   SELECT %s,id,'complimentary','active' FROM plans WHERE name='Pro'""",
                (uid,),
            )
    with ThreadPoolExecutor(2) as pool:
        assert list(pool.map(change, [True, True])) == [{"ok": True}] * 2
    granted = usage()
    assert granted["usage"]["name"] == "Pro"
    assert granted["subscription"]["provider"] == "complimentary"
    assert granted["subscription"]["period_end"].startswith("9999-")
    with app_connection() as runtime:
        runtime.execute("SELECT set_config('documind.uid',%s,false)", (str(aid),))
        runtime.execute("SELECT set_config('documind.operation','admin_pro',false)")
        assert not runtime.execute(
            "SELECT id FROM subscriptions WHERE user_id=%s", (uid,)
        ).fetchall()
        runtime.execute("SELECT set_config('documind.uid',%s,false)", (str(uid),))
        assert (
            runtime.execute(
                "UPDATE subscriptions SET status='ended' WHERE user_id=%s", (uid,)
            ).rowcount
            == 0
        )
    for action in ("checkout", "cancel"):
        assert client.post("/api/v1/billing/" + action, headers=user).status_code == 409
    billing.gateway.checkout.assert_not_called()
    billing.gateway.cancel.assert_not_called()
    assert change(False) == change(False) == {"ok": True}
    after = usage()
    assert after["usage"]["name"] == "Free" and after["usage"]["id"] == before["id"]
    assert not after["subscription"]
    assert owner.execute(
        "SELECT status FROM subscriptions WHERE user_id=%s", (uid,)
    ).fetchall() == [("ended",)]
    assert not owner.execute(
        "SELECT id FROM payments WHERE user_id=%s", (uid,)
    ).fetchall()


def test_protect_checkout_and_paid_subscriptions(accounts):
    client, owner, create, _, admin = accounts
    uid, user = create()
    path = f"{USERS}/{uid}/pro"

    def conflict():
        for enabled in (True, False):
            assert (
                client.patch(path, headers=admin, json={"enabled": enabled}).status_code
                == 409
            )

    # The checkout transaction commits its reservation before contacting the provider.
    async def checkout(account):
        assert account == uid
        await asyncio.to_thread(conflict)
        return {"id": "sub_" + uid.hex, "short_url": "https://example.org/fixture"}

    billing.gateway.checkout.side_effect = checkout
    assert client.post("/api/v1/billing/checkout", headers=user).status_code == 200
    for status in ("pending", "active", "canceling"):
        owner.execute(
            "UPDATE subscriptions SET status=%s WHERE user_id=%s", (status, uid)
        )
        conflict()
        row = client.get(USERS, headers=admin, params={"q": str(uid)}).json()["items"][
            0
        ]
        assert not row["can_grant"] and not row["complimentary"]
        assert owner.execute(
            "SELECT status,provider,external_id FROM subscriptions WHERE user_id=%s",
            (uid,),
        ).fetchall() == [(status, "razorpay", "sub_" + uid.hex)]
    billing.gateway.cancel.assert_not_called()


def test_existing_grants_and_account_erasure(accounts):
    client, owner, create, _, admin = accounts
    with app_connection() as runtime:
        for provider in ("complimentary", "razorpay"):
            uid, _ = create()
            owner.execute(
                """INSERT INTO subscriptions(user_id,plan_id,provider,external_id,status,period_start,period_end)
                    SELECT %s,id,%s,%s,'active',now(),'9999-12-31' FROM plans WHERE name='Pro'""",
                (uid, provider, uuid4().hex),
            )
            runtime.execute("SELECT set_config('documind.uid',%s,false)", (str(uid),))
            sid = owner.execute(
                "SELECT id FROM sessions WHERE user_id=%s", (uid,)
            ).fetchone()[0]
            if provider == "complimentary":
                path = f"{USERS}/{uid}/pro"
                for enabled in (False, True):
                    assert (
                        client.patch(
                            path, headers=admin, json={"enabled": enabled}
                        ).status_code
                        == 200
                    )
                expected = "deleted"
            else:
                expected = "subscription"
            assert runtime.execute(
                "SELECT dm_erase(%s,%s,NULL)", (uid, sid)
            ).fetchone() == (expected,)
