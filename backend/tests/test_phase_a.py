"""Regression tests for the Phase A boundaries."""

import hashlib
import os
from uuid import uuid4

import pytest
from app.core.config import settings
from app.main import app
from app.services.billing_service import valid_payment
from app.services.budget import ceiling, price
from app.services.pdf_parser import inspect_pdf, parse_range
from conftest import install_managed_auth, managed_pair, owner_connection
from fastapi import HTTPException
from fastapi.testclient import TestClient


def pdf(n):
    import pymupdf

    with pymupdf.open() as doc:
        for i in range(n):
            doc.new_page().insert_text((72, 72), f"Harbor page {i + 1}")
        return doc.tobytes()


def test_limited_pages():
    with pytest.raises(ValueError):
        inspect_pdf(b"junk")
    data = pdf(105)
    assert inspect_pdf(data) == 105
    assert parse_range(data, 97) == [f"Harbor page {i}" for i in range(97, 105)]
    assert parse_range(data, 105) == ["Harbor page 105"]


def test_cost(monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "gateway")
    monkeypatch.setattr(settings, "usd_per_million_tokens", 0)
    with pytest.raises(HTTPException):
        price(100)
    monkeypatch.setattr(settings, "usd_per_million_tokens", 1.25)
    assert price(3) == 4
    assert ceiling("", "你好") - ceiling("", "") == 6
    with pytest.raises(HTTPException):
        ceiling("a" * 100000, "")


def test_charge_validation(monkeypatch):
    monkeypatch.setattr(settings, "razorpay_amount_minor", 500)
    sub = dict(current_start=1, current_end=2)
    payment = dict(status="captured", id="p", currency="INR", amount=500)
    assert valid_payment(payment, sub)
    for change in [dict(amount=1), dict(currency="USD"), dict(status="authorized")]:
        assert not valid_payment(payment | change, sub)


@pytest.mark.skipif(not os.getenv("TEST_PHASE_A"), reason="Isolated Neon branch only")
def test_recovery(monkeypatch):
    from app.core.database import engine
    from app.workers import ingestion

    identities = install_managed_auth(monkeypatch)
    monkeypatch.setattr(ingestion, "embed", lambda texts: [[1.0] * 384 for _ in texts])
    monkeypatch.setattr(settings, "global_monthly_tokens", 0)
    email = uuid4().hex + "@example.org"
    browser = {"X-Documind-Client": "browser"}
    with (
        TestClient(app, base_url="https://testserver", client=("192.0.2.5", 50000)) as c,
        owner_connection() as conn,
    ):

        def call(path, status=200, **kwargs):
            r = c.post("/api/v1/" + path, **kwargs)
            assert r.status_code == status, (path, r.status_code)
            return r.json()

        try:
            pair = managed_pair(c, email, identities, headers=browser)
            assert "refresh_token" not in pair and c.cookies.get("dm_refresh")
            call("auth/refresh", 401, headers=browser)
            pair = call(
                "auth/refresh", headers=browser | {"X-Session-ID": pair["session_id"]}
            )
            h = {"Authorization": "Bearer " + pair["access_token"]}
            data = pdf(10)
            job = call(
                "documents/uploads",
                headers=h,
                json=dict(
                    name="qa.pdf",
                    size=len(data),
                    checksum=hashlib.sha256(data).hexdigest(),
                ),
            )
            path = "documents/uploads/" + job["id"]
            call(path + "/0", 403, headers=h, content=data)
            signed = h | {"X-Upload-Ticket": job["ticket"]}
            call(path + "/0", headers=signed, content=data)
            call(path + "/0", 409, headers=signed, content=data)
            did = call(path, 202, headers=h)["id"]
            doc = "documents/" + did
            call(doc + "/resume", headers=h)
            assert (
                conn.execute(
                    "select next_page from ingestion_jobs where document_id=%s", (did,)
                ).fetchone()[0]
                == 9
            )
            conn.execute(
                """update ingestion_jobs set state='processing',lease=gen_random_uuid(),expires_at=now()-interval '1 minute' where document_id=%s""",
                (did,),
            )
            call(doc + "/resume", headers=h)
            call(doc + "/resume", headers=h)
            uid = conn.execute(
                "select id from users where email=%s", (email,)
            ).fetchone()[0]
            with conn.transaction(force_rollback=True):
                conn.execute("CREATE ROLE dm_rls_probe NOLOGIN")
                conn.execute("GRANT dm_rls_probe TO CURRENT_USER")
                conn.execute("GRANT USAGE ON SCHEMA public TO dm_rls_probe")
                conn.execute("GRANT SELECT ON chunks TO dm_rls_probe")
                conn.execute(
                    "GRANT EXECUTE ON FUNCTION public.dm_uid() TO dm_rls_probe"
                )
                conn.execute("SET LOCAL ROLE dm_rls_probe")
                assert not conn.execute(
                    "SELECT FROM chunks WHERE document_id=%s", (did,)
                ).fetchall()
                conn.execute("SELECT set_config('documind.uid',%s,true)", (str(uid),))
                assert (
                    conn.execute(
                        "select count(*) from chunks where document_id=%s", (did,)
                    ).fetchone()[0]
                    == 10
                )
            call("summaries/" + did, 429, headers=h, json={"mode": "short"})
            assert c.delete("/api/v1/" + doc, headers=h).status_code == 200
            assert not conn.execute(
                "select from chunks where document_id=%s", (did,)
            ).fetchall()
            assert not conn.execute(
                "select from ingestion_jobs where document_id=%s", (did,)
            ).fetchall()
            call("auth/logout", headers=h)
            assert not c.cookies.get("dm_refresh")
        finally:
            conn.execute(
                "DELETE FROM documents WHERE user_id=(SELECT id FROM users WHERE email=%s)",
                (email,),
            )
            conn.execute("DELETE FROM users WHERE email=%s", (email,))
            conn.execute('DELETE FROM neon_auth."user" WHERE email=%s', (email,))
            c.portal.call(engine.dispose)
