"""Administrator directory and complimentary access on disposable Docker only."""

import asyncio
import os
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import AsyncMock, Mock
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
    # Each fixture represents a separate client, with its own IP rate window.
    client_ip = f"2001:db8::{uuid4().hex[:4]}:{uuid4().hex[:4]}"
    with (
        TestClient(app, client=(client_ip, 50000)) as client,
        owner_connection() as owner,
    ):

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


def test_admin_overview_and_business_filters(accounts):
    client, owner, create, _, admin = accounts
    url = "/api/v1/admin/overview"
    marker = uuid4().hex
    uid, user = create(name="Beta " + marker)
    second, _ = create(name="Alpha " + marker, verified=False)
    owner.execute(
        "UPDATE users SET suspended=true, created_at='2020-02-01 12:00+00' WHERE id=%s",
        (second,),
    )
    assert client.get(url, headers=user).status_code == 403
    assert client.get(USERS + "?details=true", headers=user).status_code == 403
    assert client.get(url + "?start=2020-02-01", headers=admin).status_code == 422
    with app_connection() as runtime:
        runtime.execute("SELECT set_config('documind.uid',%s,false)", (str(uid),))
        assert not runtime.execute("SELECT * FROM dm_business_accounts()").fetchall()
        assert not runtime.execute(
            "SELECT * FROM dm_business_usage(%s)", (uid,)
        ).fetchall()

    results = client.get(url + "?days=7", headers=admin).json()
    assert results["active"] >= 2
    assert len(results["growth"]) == 7
    assert sum(d["count"] for d in results["growth"]) == results["new_users"]
    assert results["users"] == results["pro"] + results["free"] + results["business"]
    history = client.get(url + "?start=2020-02-01&end=2020-02-01", headers=admin).json()
    assert history["growth"][0]["count"] >= 1
    assert set(history["recent"][0]) == {"name", "created_at"}

    def directory(**params):
        response = client.get(
            USERS, headers=admin, params={"q": marker, "details": True, **params}
        )
        assert response.status_code == 200
        return response.json()["items"]

    assert [r["id"] for r in directory(sort="name")] == [str(second), str(uid)]
    assert directory(status="active", verified=False) == []
    assert directory(registered_from="2021-01-01")[0]["id"] == str(uid)
    (row,) = directory(registered_to="2020-02-01", status="suspended", verified=False)
    assert row["id"] == str(second) and row["suspended"]
    assert row["storage_bytes"] == row["questions"] == row["documents"] == 0
    assert row["last_active_at"] and not row["period_end"]
    assert client.patch(
        f"{USERS}/{uid}/pro", headers=admin, json={"enabled": True}
    ).is_success
    assert directory(plan="Pro", sort="last_active")[0]["id"] == str(uid)
    assert directory(plan="Business") == []


def test_admin_account_actions(accounts, monkeypatch):
    from app.api.v1 import auth

    client, owner, create, aid, admin = accounts
    uid, user = create()
    peer, _ = create("admin")
    exchange = Mock(return_value={"ok": True, "code": "never expose"})
    monkeypatch.setattr(auth, "exchange", exchange)
    for target, role in ((uid, "user"), (peer, "admin")):
        result = client.get(
            USERS, params={"details": True, "q": str(target)}, headers=admin
        )
        assert result.json()["items"][0]["role"] == role
    for action in ("password-reset", "revoke-sessions"):
        assert client.post(f"{USERS}/{uid}/{action}", headers=user).status_code == 403
        for target in (aid, peer):
            assert (
                client.post(f"{USERS}/{target}/{action}", headers=admin).status_code
                == 403
            )
        assert (
            client.post(f"{USERS}/{uuid4()}/{action}", headers=admin).status_code == 404
        )
    assert (
        client.patch(
            f"{USERS}/{peer}/status", headers=admin, json={"suspended": True}
        ).status_code
        == 403
    )
    exchange.assert_not_called()
    reset = f"{USERS}/{uid}/password-reset"
    with monkeypatch.context() as local:
        local.setattr(
            auth,
            "settings",
            settings.model_copy(
                update={"neon_auth_base_url": "https://auth.example.org"}
            ),
        )
        assert client.post(reset, headers=admin).json() == {"ok": True}
        assert client.post(reset, headers=admin).status_code == 429
    exchange.assert_called_once()
    method, address = exchange.call_args.args
    assert method == "forgot-password" and address.email == f"{uid}@example.org"
    assert client.get("/api/v1/dashboard", headers=user).status_code == 200
    assert client.post(f"{USERS}/{uid}/revoke-sessions", headers=admin).json() == {
        "ok": True
    }
    assert client.get("/api/v1/dashboard", headers=user).status_code == 401
    assert not owner.execute(
        "SELECT id FROM sessions WHERE user_id=%s", (uid,)
    ).fetchall()
    records = owner.execute(
        "SELECT action, details FROM audit_logs WHERE user_id=%s", (aid,)
    ).fetchall()
    assert {action for action, _ in records} >= {
        "user.revoke_sessions",
        "user.password_reset_requested",
    }
    assert all(details == {"target_user_id": str(uid)} for _, details in records)


def test_suspend_revokes_sessions_and_blocks_sign_in(accounts, monkeypatch):
    from app.api.v1 import auth

    client, owner, create, _, admin = accounts
    uid, user = create()
    endpoint = f"{USERS}/{uid}/status"
    assert client.get("/api/v1/dashboard", headers=user).status_code == 200
    assert client.patch(endpoint, headers=admin, json={"suspended": True}).is_success
    query = "SELECT count(*) FROM sessions WHERE user_id=%s"
    assert owner.execute(query, (uid,)).fetchone() == (0,)
    assert client.get("/api/v1/dashboard", headers=user).status_code == 401

    # A session that survived an older suspension must also fail authorization.
    sid, nonce = uuid4(), uuid4()
    owner.execute(
        """INSERT INTO sessions(id,user_id,nonce,expires_at)
           VALUES(%s,%s,%s,now()+interval '1 hour')""",
        (sid, uid, nonce),
    )
    stale = tokens(uid, sid, nonce)
    credentials = {"Authorization": "Bearer " + stale["access_token"]}
    assert client.get("/api/v1/dashboard", headers=credentials).status_code == 401
    refresh = {"refresh_token": stale["refresh_token"]}
    assert client.post("/api/v1/auth/refresh", json=refresh).status_code == 401
    body = {"email": f"{uid}@example.org", "password": uuid4().hex}
    with monkeypatch.context() as local:
        local.setattr(settings, "neon_auth_base_url", "https://auth.example.org")
        local.setattr(auth, "authenticate", AsyncMock(return_value=uid))
        assert client.post("/api/v1/auth/login", json=body).status_code == 403
    assert client.patch(endpoint, headers=admin, json={"suspended": False}).is_success
    assert owner.execute(query, (uid,)).fetchone() == (0,)
    assert client.get("/api/v1/dashboard", headers=user).status_code == 401
    with monkeypatch.context() as local:
        local.setattr(settings, "neon_auth_base_url", "https://auth.example.org")
        local.setattr(auth, "authenticate", AsyncMock(return_value=uid))
        assert client.post("/api/v1/auth/login", json=body).status_code == 200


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
                email=f"{str(pending)[0]}***@example.org",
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


def test_temporary_pro_entitlement(accounts):
    client, owner, create, aid, admin = accounts
    uid, user = create()
    path = f"{USERS}/{uid}/pro"

    def grant():
        return client.patch(path + "-temp", headers=admin, json={"days": 7})

    def plan():
        return client.get("/api/v1/usage", headers=user).json()["usage"]["name"]

    with app_connection() as runtime:
        runtime.execute("SELECT set_config('documind.uid',%s,false)", (str(uid),))
        assert runtime.execute("SELECT dm_temp_pro(%s,7)", (uid,)).fetchone() == (None,)
    assert (
        client.patch(path + "-temp", headers=user, json={"days": 7}).status_code == 403
    )
    assert (
        client.patch(
            f"{USERS}/{aid}/pro-temp", headers=admin, json={"days": 7}
        ).status_code
        == 403
    )
    assert plan() == "Free"
    assert grant().is_success and plan() == "Pro"
    assert grant().status_code == 409
    assert owner.execute(
        """SELECT period_end-period_start=interval '7 days' FROM subscriptions
           WHERE user_id=%s AND status='active' AND provider='complimentary'""",
        (uid,),
    ).fetchone() == (True,)
    owner.execute(
        """UPDATE subscriptions SET period_start=now()-interval '8 days',
           period_end=now()-interval '1 day' WHERE user_id=%s""",
        (uid,),
    )
    assert plan() == "Free"
    assert grant().is_success and plan() == "Pro"
    assert client.patch(path, headers=admin, json={"enabled": False}).is_success
    assert plan() == "Free"
    assert client.patch(path, headers=admin, json={"enabled": True}).is_success
    assert grant().status_code == 409
    assert (
        client.get("/api/v1/usage", headers=user)
        .json()["subscription"]["period_end"]
        .startswith("9999-")
    )
    billing.gateway.checkout.assert_not_called()
    billing.gateway.cancel.assert_not_called()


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
        assert (
            client.patch(path + "-temp", headers=admin, json={"days": 7}).status_code
            == 409
        )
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


def test_reporting_and_controls(accounts):
    client, owner, create, aid, admin = accounts
    uid, ordinary = create()
    settings_path = "/api/v1/admin/platform/settings"
    api = "/api/v1/admin/"
    for route in ("analytics", "audit", "platform/settings"):
        assert client.get(api+route,headers=ordinary).status_code == 403
    report=client.get(api+"analytics", headers=admin)
    assert report.status_code == 200, report.text
    data=report.json()
    assert data["active_users"]["dau"] >= 2
    assert "average" in data["latency_ms"] and "retention" in data
    assert "paid" in data["conversions"]
    assert client.patch(settings_path,headers=ordinary,json={"maintenance_mode":True}).status_code==403
    assert client.patch(settings_path,headers=admin,json={"feature_flags":{"unknown":False}}).status_code==422
    assert client.patch(settings_path,headers=admin,json={"max_upload_mb_override":0}).status_code==422
    try:
        response=client.patch(settings_path,headers=admin,json={
            "maintenance_mode":True,"feature_flags":{"study_center":False},
            "max_upload_mb_override":1,
        })
        assert response.status_code==200, response.text
        assert client.get("/api/v1/study/overview",headers=ordinary).status_code==503
        assert client.get("/api/v1/study/overview",headers=admin).status_code==200
        assert client.post("/api/v1/documents/uploads",json={},headers=ordinary).status_code==503
        assert client.patch(settings_path,headers=admin,json={"maintenance_mode":False}).is_success
        assert client.post("/api/v1/documents/uploads",headers=ordinary,
            json={"name":"test.pdf","size":1200000,"checksum":"0"*64}).status_code==402
        results=client.get(api+"audit?q=platform.settings.updated",headers=admin).json()["items"]
        assert results and results[0]["result"]=="Completed"
        assert all("values" not in r["details"] for r in results)
        assert not client.get(api+"audit?end=2001-01-01",headers=admin).json()["items"]
        assert client.get(api+"audit?start=2025-01-01&end=2024-01-01",headers=admin).status_code==422
    finally:
        owner.execute("DELETE FROM platform_settings WHERE updated_by=%s",(aid,))


def test_session_enforces_live_admin_rank_and_idle_limit(accounts):
    client, owner, create, aid, admin = accounts
    target, _ = create()
    owner.execute("UPDATE users SET admin_role='viewer' WHERE id=%s",(aid,))
    assert client.get("/api/v1/auth/me",headers=admin).json()["admin_role"]=="viewer"
    assert client.patch(f"{USERS}/{target}/pro",json={"enabled":True},headers=admin).status_code==403
    lookup = client.get(USERS,params={"details":True,"q":str(target)}, headers=admin).json()
    assert lookup["items"] and f"{target}@example.org" not in str(lookup)
    payload = {"user_ids": [str(target)], "mask_emails": False}
    assert client.post(USERS+"/bulk/export",json=payload,headers=admin).status_code == 403
    owner.execute("UPDATE users SET admin_role='support' WHERE id=%s",(aid,))
    assert client.get("/api/v1/auth/me",headers=admin).json()["admin_role"]=="support"
    assert client.patch(f"{USERS}/{target}/pro",json={"enabled":True},headers=admin).status_code==403
    owner.execute("UPDATE sessions SET last_used_at=now()-interval '31 minutes' WHERE user_id=%s",(aid,))
    for _ in range(2):
        assert client.get("/api/v1/admin/overview",headers=admin).status_code==401


def test_management_metadata_on_restricted_connection(accounts):
    client, owner, create, aid, admin = accounts
    uid, user = create()
    owner.execute("UPDATE users SET admin_role='owner' WHERE id=%s", (aid,))
    failures = []
    for endpoint in (
        "dashboard/kpis", "monitoring", "team", "team/sessions", "notifications", "search?q=example",
        f"users/{uid}/detail", "plans/published", "plans/Pro/history",
        "subscriptions/overview", "canned-responses", "announcements/v2", "inquiries/templates",
    ):
        url = "/api/v1/admin/" + endpoint
        for header, expected in [(admin, 200), (user, 403)]:
            response = client.get(url, headers=header)
            if response.status_code != expected:
                failures.append((endpoint, expected, response.status_code))
    assert not failures


def test_dashboard_counts_cross_tenant_activity_without_content(accounts):
    client, owner, create, _, admin = accounts
    target, ordinary = create()
    url = "/api/v1/admin/dashboard/kpis"
    initial = client.get(url, headers=admin).json()["kpis"]
    did = uuid4()
    try:
        owner.execute("""INSERT INTO documents(id,user_id,filename,storage_key,status,size_bytes,page_count)
                         VALUES(%s,%s,'anonymous-aggregate-only.pdf',%s,'ready',1024,1)""",
                      (did, target, str(did)))
        result = client.get(url, headers=admin)
        assert result.json()["kpis"]["documents_uploaded"]["current"] == initial["documents_uploaded"]["current"] + 1
        assert result.json()["kpis"]["activation_count"]["current"] == initial["activation_count"]["current"] + 1
        assert "anonymous-aggregate-only" not in result.text
        assert client.get(url, headers=ordinary).status_code == 403
        with app_connection() as connection:
            connection.execute("SELECT set_config('documind.uid',%s,false)", (str(target),))
            assert connection.execute("SELECT * FROM dm_period_totals(current_date,current_date)").fetchall() == []
    finally:
        owner.execute("DELETE FROM documents WHERE id=%s", (did,))


def test_export_email_requires_recent_confirmation_and_audit(accounts):
    client, owner, create, aid, admin = accounts
    uid, _ = create()
    url = USERS + "/bulk/export"
    body = {"user_ids": [str(uid)], "mask_emails": False}
    assert client.post(url, json=body, headers=admin).status_code == 403
    owner.execute("UPDATE sessions SET admin_step_up_at=now() WHERE user_id=%s", (aid,))
    result = client.post(url, json=body, headers=admin)
    assert result.status_code == 200 and f"{uid}@example.org" in result.text
    assert owner.execute(
        "SELECT 1 FROM audit_logs WHERE user_id=%s AND action='users.export.unmasked'", (aid,)
    ).fetchone()


def test_private_export_and_inactivity_retention(accounts):
    client, owner, create, _, _ = accounts
    uid, headers = create()
    other, other_headers = create()
    did, foreign = uuid4(), uuid4()
    for key, actor in [(did, uid), (foreign, other)]:
        owner.execute("""INSERT INTO documents
            (id,user_id,filename,storage_key,status,size_bytes,page_count,created_at)
            VALUES(%s,%s,%s,%s,'ready',512,1,now()-interval '8 days')""",
                      (key, actor, f"{key}.pdf", str(key)))
    owner.execute("""INSERT INTO study_materials(user_id,document_id,kind,title,content)
        VALUES(%s,%s,'syllabus_map','My map','{"chapter":1}')""", (uid, did))
    owner.execute("""INSERT INTO flashcards(user_id,document_id,prompt,answer,evidence,page_number)
        VALUES(%s,%s,'What?','Example','Source',1)""", (uid, did))
    api = "/api/v1/"
    exported = client.get(api+"account/export", headers=headers)
    assert exported.status_code == 200 and str(foreign) not in exported.text
    items = exported.json()["study_items"]
    assert items["materials"][0]["payload"] == {"chapter": 1}
    assert items["flashcards"][0]["back"] == "Example"
    assert str(did) not in client.get(api+"account/export", headers=other_headers).text
    path = api+"documents"
    assert str(did) in client.get(path, headers=headers).text
    result = client.patch(api+"account/privacy", json={"retention_days":7}, headers=headers)
    assert result.status_code == 200
    assert client.get(path, headers=headers).json() == []
    assert str(did) in client.get(path+"?trashed=true", headers=headers).text
    assert str(foreign) in client.get(path, headers=other_headers).text
    assert client.post(f"{path}/{did}/restore", headers=headers).status_code == 200
    assert str(did) in client.get(path, headers=headers).text

def test_owner_only_promotion_revokes_sessions_and_audits(accounts):
    client, owner, create, aid, admin = accounts
    uid, user = create()
    unverified, _ = create(verified=False)
    suspended, _ = create()
    owner.execute("UPDATE users SET suspended=true WHERE id=%s", (suspended,))
    path = "/api/v1/admin/team/promote"

    def promote(target, headers=admin, **extra):
        return client.post(path, json={"email": f"{target}@EXAMPLE.ORG", **extra}, headers=headers)

    owner.execute("UPDATE users SET admin_role=NULL WHERE id=%s", (aid,))
    assert promote(uid).status_code == 403
    owner.execute("UPDATE users SET admin_role='owner' WHERE id=%s", (aid,))
    assert promote(uid, user).status_code == 403
    assert promote(uid).status_code == 403
    owner.execute("UPDATE sessions SET admin_step_up_at=now() WHERE user_id=%s", (aid,))
    for rank in ("viewer", "support", "admin"):
        owner.execute("UPDATE users SET admin_role=%s WHERE id=%s", (rank, aid))
        assert promote(uid).status_code == 403
    owner.execute("UPDATE users SET admin_role='owner' WHERE id=%s", (aid,))
    assert promote(uid, admin_role="owner").status_code == 422
    for target in (aid, unverified, suspended, uuid4()):
        assert promote(target).status_code == 409
    result = promote(uid)
    assert result.status_code == 200 and result.json()["id"] == str(uid)
    assert promote(uid).status_code == 409
    assert client.get("/api/v1/auth/me", headers=user).status_code == 401
    assert owner.execute("SELECT role,admin_role FROM users WHERE id=%s", (uid,)).fetchone() == ("admin", "admin")
    assert owner.execute(
        "SELECT count(*) FROM audit_logs WHERE user_id=%s AND action='admin.team.promote' AND target_id=%s",
        (aid, str(uid)),
    ).fetchone() == (1,)


def test_notification_bell_all_roles(accounts):
    client, owner, create, aid, admin = accounts
    _, user = create()
    inbox = "/api/v1/notifications"
    queue = "/api/v1/admin/notifications"
    assert client.get(queue, headers=user).status_code == 403
    for rank in ("viewer", "support", "admin", "owner"):
        owner.execute("UPDATE users SET admin_role=%s WHERE id=%s", (rank, aid))
        notice = owner.execute(
            "INSERT INTO notifications(user_id,kind,title,body) VALUES(%s,'system','Login','Test') RETURNING id",
            (aid,),
        ).fetchone()[0]
        personal = client.get(inbox, headers=admin)
        assert personal.status_code == 200 and str(notice) in personal.text
        assert str(notice) not in client.get(inbox, headers=user).text
        response = client.get(queue, headers=admin)
        assert response.status_code == (403 if rank == "viewer" else 200)
        assert client.post(inbox + "/read-all", headers=admin).json()["updated"] >= 1
        if rank != "viewer":
            assert client.get(queue, headers=admin).json() == response.json()


def test_background_notifications_do_not_extend_admin_session(accounts):
    client, owner, _, aid, admin = accounts
    owner.execute("UPDATE users SET admin_role='owner' WHERE id=%s", (aid,))
    previous = owner.execute(
        "UPDATE sessions SET last_used_at=now()-interval '20 minutes' WHERE user_id=%s RETURNING last_used_at",
        (aid,),
    ).fetchone()
    for route in ("notifications", "admin/notifications"):
        assert client.get("/api/v1/" + route, headers=admin).status_code == 200
    assert owner.execute("SELECT last_used_at FROM sessions WHERE user_id=%s", (aid,)).fetchone() == previous
    assert client.get("/api/v1/auth/me", headers=admin).status_code == 200
    assert owner.execute("SELECT last_used_at FROM sessions WHERE user_id=%s", (aid,)).fetchone() > previous


def test_revoke_admin_requires_confirmed_owner_and_protects_owners(accounts):
    client, db, create, aid, admin = accounts
    ordinary, user = create()
    target, _ = create("admin")
    peer, _ = create("admin")
    legacy, _ = create("admin")
    db.execute("UPDATE users SET admin_role='admin' WHERE id=%s", (target,))
    db.execute("UPDATE users SET admin_role='owner' WHERE id IN (%s,%s)", (aid, peer))
    db.execute("UPDATE users SET admin_role=NULL WHERE id=%s", (legacy,))

    def revoke(uid, headers=admin):
        return client.post(f"/api/v1/admin/team/{uid}/revoke-admin", headers=headers)

    assert revoke(target, user).status_code == 403
    assert revoke(target).status_code == 403
    db.execute("UPDATE sessions SET admin_step_up_at=now() WHERE user_id=%s", (aid,))
    for rank in (None, "viewer", "support", "admin"):
        db.execute("UPDATE users SET admin_role=%s WHERE id=%s", (rank, aid))
        assert revoke(target).status_code == 403
    db.execute("UPDATE users SET admin_role='owner' WHERE id=%s", (aid,))
    for uid in (aid, peer, ordinary, legacy, uuid4()):
        assert revoke(uid).status_code == 409
    assert db.execute("SELECT admin_role FROM users WHERE id=%s", (target,)).fetchone() == ("admin",)
    assert db.execute("SELECT count(*) FROM users WHERE id IN (%s,%s) AND admin_role='owner'",
                      (aid, peer)).fetchone() == (2,)


@pytest.mark.parametrize("rank", ["viewer", "support", "admin"])
def test_revoke_admin_preserves_library_and_revokes_all_sessions(accounts, rank):
    client, db, create, aid, admin = accounts
    uid, old = create("admin")
    did = uuid4()
    db.execute("UPDATE users SET admin_role='owner' WHERE id=%s", (aid,))
    db.execute("UPDATE sessions SET admin_step_up_at=now() WHERE user_id=%s", (aid,))
    db.execute("UPDATE users SET admin_role=%s WHERE id=%s", (rank, uid))
    db.execute("""INSERT INTO documents(id,user_id,filename,storage_key,status,size_bytes,page_count)
                  VALUES(%s,%s,'preserved.pdf',%s,'ready',512,1)""", (did, uid, str(did)))
    add_session = "INSERT INTO sessions(id,user_id,nonce,expires_at) VALUES(%s,%s,%s,now()+interval '1 hour')"
    db.execute(add_session, (uuid4(), uid, uuid4()))
    path = f"/api/v1/admin/team/{uid}/revoke-admin"
    response = client.post(path, headers=admin)
    assert response.status_code == 200
    assert response.json()["role"] == "user" and response.json()["admin_role"] is None
    assert db.execute("SELECT role,admin_role FROM users WHERE id=%s", (uid,)).fetchone() == ("user", None)
    assert db.execute("SELECT count(*) FROM sessions WHERE user_id=%s", (uid,)).fetchone() == (0,)
    assert client.get("/api/v1/auth/me", headers=old).status_code == 401
    assert client.post(path, headers=admin).status_code == 409
    assert db.execute(
        "SELECT count(*) FROM audit_logs WHERE user_id=%s AND action='admin.team.revoke' AND target_id=%s",
        (aid, str(uid)),
    ).fetchone() == (1,)
    sid, nonce = uuid4(), uuid4()
    db.execute(add_session, (sid, uid, nonce))
    fresh = {"Authorization": "Bearer " + tokens(uid, sid, nonce)["access_token"]}
    assert client.get("/api/v1/admin/overview", headers=fresh).status_code == 403
    assert str(did) in client.get("/api/v1/documents", headers=fresh).text
