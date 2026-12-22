"""Disposable test identities on a dedicated branch only."""

import os
from datetime import UTC, datetime
from uuid import uuid4

import psycopg
import pytest
from app.api.v1 import auth
from app.api.v1.billing import receipt
from app.core.config import settings
from app.core.database import engine
from app.main import app
from fastapi.testclient import TestClient


def test_receipt():
    payment = {
        "id": uuid4(),
        "currency": "INR",
        "amount_minor": 12999,
        "created_at": datetime.now(UTC),
        "external_id": "pay_test",
    }
    result = receipt(payment)
    assert result["amount"] == "INR 129.99"
    assert "pay_test" in result["text"] and str(payment["id"]) in result["text"]


@pytest.mark.skipif(not os.getenv("TEST_PHASE_A"), reason="Isolated Neon only")
def test_erasure(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "neon_auth_base_url", "")
    monkeypatch.setattr(settings, "storage", tmp_path)
    address = uuid4().hex + "@example.org"
    second = uuid4().hex + "@example.org"
    password = uuid4().hex
    details = {"password": password, "confirmation": "DELETE"}
    did, subject, pid = uuid4(), uuid4(), uuid4().hex
    with (
        TestClient(app) as c,
        psycopg.connect(
            settings.database_url.get_secret_value(), autocommit=True
        ) as conn,
    ):

        def signup(email):
            res = c.post(
                "/api/v1/auth/signup",
                json={"email": email, "password": password, "name": "Trust QA"},
            )
            assert res.status_code == 201
            return {"Authorization": "Bearer " + res.json()["access_token"]}

        def one(sql, *params):
            return conn.execute(sql, params).fetchone()[0]

        def erase(headers, **overrides):
            return c.post(
                "/api/v1/auth/delete-account", headers=headers, json=details | overrides
            ).status_code

        try:
            a, b = signup(address), signup(second)
            uid = one("SELECT id FROM users WHERE email=%s", address)
            assert erase(a, confirmation="delete") == 422
            assert erase(a, password=uuid4().hex) == 403
            assert c.get("/api/v1/admin/costs", headers=a).status_code == 403
            usage = c.get("/api/v1/usage", headers=a).json()
            rid = usage["usage"]["id"]
            assert usage["history"] and usage["activity"]["storage_bytes"] == 0
            conn.execute(
                "INSERT INTO documents(id,user_id,filename,storage_key,status,size_bytes) VALUES(%s,%s,'test.pdf',%s,'ready',500)",
                (did, uid, str(did)),
            )
            disk = tmp_path / f"{did}.pdf"
            disk.write_bytes(b"synthetic")
            conn.execute(
                "INSERT INTO document_blobs(document_id,user_id,content) VALUES(%s,%s,'test')",
                (did, uid),
            )
            conn.execute(
                "INSERT INTO chunks(document_id,user_id,position,page_start,page_end,content,embedding) VALUES(%s,%s,0,1,1,'test',array_fill(1::real,ARRAY[384])::vector)",
                (did, uid),
            )
            conn.execute(
                "INSERT INTO document_pages(document_id,user_id,page_number,content) VALUES(%s,%s,1,'test')",
                (did, uid),
            )
            conn.execute(
                "INSERT INTO ingestion_jobs(document_id,user_id,usage_id) VALUES(%s,%s,%s)",
                (did, uid, rid),
            )
            cid = one("INSERT INTO conversations(user_id) VALUES(%s) RETURNING id", uid)
            conn.execute(
                "INSERT INTO messages(user_id,conversation_id,role,content) VALUES(%s,%s,'user','hello')",
                (uid, cid),
            )
            conn.execute(
                "INSERT INTO ai_charges(user_id,usage_id,operation,model,tokens,micros,state,expires_at) VALUES(%s,%s,'chat','qa',200,5000,'complete',now())",
                (uid, rid),
            )
            conn.execute("UPDATE users SET role='admin' WHERE email=%s", (second,))
            assert c.get("/api/v1/admin", headers=b).status_code == 200
            costs = c.get("/api/v1/admin/costs", headers=b).json()["items"]
            assert any(
                i["email"] == address and float(i["estimated_usd"]) == 0.005
                for i in costs
            )
            sid = one(
                "INSERT INTO subscriptions(user_id,plan_id,external_id,provider,status) SELECT %s,id,%s,'razorpay','active' FROM plans WHERE name='Pro' RETURNING id",
                uid,
                pid,
            )
            conn.execute(
                "INSERT INTO payments(user_id,subscription_id,provider,status,amount_minor,external_id) VALUES(%s,%s,'razorpay','captured',9900,%s)",
                (uid, sid, pid),
            )
            assert c.get("/api/v1/billing/receipts", headers=b).json()["items"] == []
            assert (
                c.get("/api/v1/billing/receipts", headers=a).json()["items"][0][
                    "amount"
                ]
                == "INR 99.00"
            )
            assert erase(a) == 409 and disk.exists()
            conn.execute(
                "UPDATE subscriptions SET status='ended' WHERE user_id=%s", (uid,)
            )
            assert erase(a) == 200
            assert not disk.exists()
            assert c.get("/api/v1/auth/me", headers=a).status_code == 401
            for table in (
                "sessions",
                "documents",
                "document_blobs",
                "document_pages",
                "chunks",
                "ingestion_jobs",
                "usage_records",
                "ai_charges",
                "conversations",
                "messages",
                "payments",
                "subscriptions",
            ):
                assert not one(f"SELECT count(*) FROM {table} WHERE user_id=%s", uid)
            assert one("SELECT sum(micros) FROM erased_usage") >= 5000
            assert c.get("/api/v1/auth/me", headers=b).status_code == 200
            # Verify the managed branch with a synthetic identity and a simulated SDK exchange.
            conn.execute(
                'INSERT INTO neon_auth."user"(id,email,name,"emailVerified","createdAt","updatedAt") VALUES(%s,%s,\'QA\',true,now(),now())',
                (subject, second),
            )
            conn.execute(
                "UPDATE users SET neon_id=%s,verified_at=now() WHERE email=%s",
                (str(subject), second),
            )
            identity = {"id": str(uuid4()), "email": second, "emailVerified": True}
            monkeypatch.setattr(auth, "exchange", lambda action, body: identity)
            assert erase(b) == 403
            identity["id"] = str(subject)
            assert erase(b) == 200
            assert not one('SELECT count(*) FROM neon_auth."user" WHERE id=%s', subject)
        finally:
            c.portal.call(engine.dispose)
            conn.execute(
                'DELETE FROM neon_auth."user" WHERE id=%s AND email=%s',
                (subject, second),
            )
            conn.execute(
                "DELETE FROM documents WHERE user_id IN (SELECT id FROM users WHERE email IN (%s,%s))",
                (address, second),
            )
            conn.execute("DELETE FROM users WHERE email IN (%s,%s)", (address, second))
