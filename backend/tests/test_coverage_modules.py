"""Focused unit tests covering Neon Auth client, Neon Postgres SQL paths, Notifier, Quiz, & Realtime."""

import asyncio
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient
import httpx
import jwt
import pytest

from app.config import Settings, get_settings
from app.dependencies import get_ai_client, get_store
from app.main import create_app
from app.models import TextChunk
from app.services.llm_client import GeminiAIClient
from app.services.neon_auth_client import (
    neon_request_password_reset,
    neon_reset_password_and_send_verify,
    neon_sign_in,
    neon_sign_up_and_send_email_otp,
    neon_verify_email_otp,
)
from app.services.notifier import (
    check_twilio_verify_sms,
    send_email_notification,
    send_phone_otp,
    start_twilio_verify_sms,
)
from app.services.quiz_engine import generate_study_quiz
from app.services.realtime import seal_live_query
from app.services.repositories.pg_conn import (
    _PgConnectionPool,
    _PgConnectionWrapper,
    _split_sql_statements,
)
from app.services.store import LocalSQLiteStore, NeonPostgresStore


def test_neon_auth_client_flows_and_errors(monkeypatch) -> None:
    """Cover Neon Auth sign-in, token fallback, registration, OTP verify, and password reset."""
    settings = Settings(
        _env_file=None,
        storage_mode="local",
        neon_auth_base_url="https://auth.example.neon.tech/neondb/auth",
    )
    sample_jwt = jwt.encode(
        {"sub": "u-neon-1", "email": "alice@gmail.com"},
        "0123456789abcdef0123456789abcdef",
        algorithm="HS256",
    )
    calls: list[tuple[str, str]] = []

    class FakeResp:
        def __init__(self, status_code: int, json_body=None, headers=None, text=""):
            self.status_code = status_code
            self._json = json_body
            self.headers = headers or {}
            self.text = text or ""

        def json(self):
            if isinstance(self._json, Exception):
                raise self._json
            return self._json

    async def fake_post(self, url: str, headers=None, json=None):
        calls.append(("POST", url))
        if url.endswith("/sign-in/email"):
            if json and json.get("password") == "bad":
                return FakeResp(401, {"message": "Wrong password"})
            return FakeResp(200, {"user": {"id": "u-neon-1", "email": "alice@gmail.com"}}, headers={"set-auth-jwt": sample_jwt})
        if url.endswith("/sign-up/email"):
            return FakeResp(200, {"ok": True})
        if url.endswith("/email-otp/send-verification-otp"):
            return FakeResp(200, {"ok": True})
        if url.endswith("/email-otp/verify-email"):
            return FakeResp(400, {"error": "Bad OTP"}) if (json or {}).get("otp") == "000000" else FakeResp(200, {"ok": True})
        if url.endswith("/email-otp/request-password-reset"):
            return FakeResp(200, {"ok": True})
        if url.endswith("/email-otp/reset-password"):
            return FakeResp(200, {"ok": True})
        return FakeResp(404, {"detail": "Not found"})

    async def fake_get(self, url: str, headers=None):
        calls.append(("GET", url))
        return FakeResp(200, {"token": sample_jwt})

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)

    async def _run() -> None:
        tok, uid, email = await neon_sign_in(settings, "alice@gmail.com", "GoodPass1", "http://localhost")
        assert tok == sample_jwt and uid == "u-neon-1" and email == "alice@gmail.com"

        with pytest.raises(PermissionError, match="Wrong password"):
            await neon_sign_in(settings, "alice@gmail.com", "bad", "http://localhost")

        await neon_sign_up_and_send_email_otp(settings, "alice@gmail.com", "GoodPass1", "http://localhost")
        await neon_verify_email_otp(settings, "alice@gmail.com", "123456", "http://localhost")
        with pytest.raises(PermissionError, match="Bad OTP"):
            await neon_verify_email_otp(settings, "alice@gmail.com", "000000", "http://localhost")

        await neon_request_password_reset(settings, "alice@gmail.com", "http://localhost")
        await neon_reset_password_and_send_verify(settings, "alice@gmail.com", "123456", "NewPass12", "http://localhost")

    asyncio.run(_run())
    assert any(u.endswith("/sign-up/email") for _, u in calls)


def test_notifier_smtp_fast2sms_webhook_and_twilio_paths(monkeypatch) -> None:
    """Cover SMTP email, Fast2SMS, SMS webhook, Twilio Messages, and Twilio Verify checks."""
    import smtplib

    sent_emails: list[str] = []

    class FakeSMTP:
        def __init__(self, host, port, timeout=15):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def starttls(self, context=None):
            pass

        def login(self, user, pw):
            pass

        def send_message(self, msg):
            sent_emails.append(msg["To"])

    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)

    class OkPostResp:
        def __init__(self, is_error=False, status_code=200, json_body=None, text="OK"):
            self.is_error = is_error
            self.status_code = status_code
            self._json = json_body or {}
            self.text = text

        def json(self):
            return self._json

        def raise_for_status(self):
            return None

    async def fake_post(self, url: str, **kwargs):
        if "VerificationCheck" in url:
            code = (kwargs.get("data") or {}).get("Code")
            return OkPostResp(False, 200, {"status": "approved" if code == "111222" else "pending"})
        if "Verifications" in url:
            return OkPostResp(False, 200, {"sid": "V1"})
        return OkPostResp(False, 200, {"ok": True})

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)

    async def _run() -> None:
        s_smtp = Settings(
            _env_file=None,
            storage_mode="local",
            smtp_host="smtp.gmail.com",
            smtp_user="sender@gmail.com",
            smtp_password="app-password",
            fast2sms_api_key="fast2-key",
        )
        assert await send_email_notification(s_smtp, "bob@gmail.com", "Subj", "Body") is True
        assert sent_emails == ["bob@gmail.com"]
        assert await send_phone_otp(s_smtp, "9876543210", "123456") is True

        s_hook = Settings(_env_file=None, storage_mode="local", sms_webhook_url="https://hooks.example.com/sms")
        assert await send_phone_otp(s_hook, "+919876543210", "123456") is True

        s_tw = Settings(
            _env_file=None,
            storage_mode="local",
            twilio_account_sid="AC123",
            twilio_auth_token="tok",
            twilio_from_number="+15005550006",
            twilio_verify_service_sid="VA123",
        )
        assert await send_phone_otp(s_tw, "9876543210", "654321") is True
        e164 = await start_twilio_verify_sms(s_tw, "9876543210")
        assert e164 == "+919876543210"
        assert await check_twilio_verify_sms(s_tw, "9876543210", "111222") is True
        assert await check_twilio_verify_sms(s_tw, "9876543210", "999999") is False

    asyncio.run(_run())


def test_neon_postgres_store_and_pg_pool_with_mocked_driver(tmp_path: Path, monkeypatch) -> None:
    """Exercise Postgres connection pooling, schema splitting, S3 fallback, and repository SQL paths."""
    sql_script = (
        "-- header comment\n"
        "create table if not exists public.a(x text default 'it''s;ok');\n"
        "create function f() returns text language sql as $$ select 'a;b'; $$;\n"
    )
    stmts = _split_sql_statements(sql_script)
    assert len(stmts) == 2 and "it''s;ok" in stmts[0] and "$$ select 'a;b'; $$" in stmts[1]

    class FakePgCursor:
        def __init__(self, rows=None, cols=None, rowcount=1):
            self._rows = list(rows or [])
            self.description = [(c,) for c in (cols or [])]
            self.rowcount = rowcount

        def execute(self, sql: str, params=None):
            s = sql.lower()
            if "to_regclass" in s:
                self.description = [("docs_tbl",), ("rl_tbl",), ("lock_tbl",), ("cache_tbl",), ("jobs_tbl",), ("hybrid_fn",)]
                self._rows = [("public.documents", "public.rate_limits", "public.login_attempts", "public.embedding_cache", "public.ingest_jobs", "public.match_chunks_hybrid")]
            elif "from public.daily_usage" in s and "json_build_object" in s:
                self.description = [("usage_json",), ("docs_json",)]
                self._rows = [({"uploads_count": 1, "queries_count": 2}, [])]
            elif "from public.daily_usage" in s:
                self.description = [("uploads_count",), ("queries_count",)]
                self._rows = [(2, 3)]
            elif "from public.documents" in s and "storage_key" in s and "pdf_data" in s:
                self.description = [("filename",), ("storage_key",), ("pdf_data",)]
                self._rows = [("doc.pdf", "u1/d1.pdf", b"%PDF-1.4\ntest")]
            elif "returning id, user_id" in s or "from public.documents" in s:
                self.description = [("id",), ("user_id",), ("filename",), ("file_size_bytes",), ("page_count",), ("chunk_count",), ("file_hash",), ("summaries",), ("created_at",)]
                self._rows = [("d1", "u1", "doc.pdf", 12, 1, 1, "h1", {}, "2026-12-17T00:00:00Z")]
            elif "match_chunks_hybrid" in s:
                self.description = [("id",), ("document_id",), ("filename",), ("page_number",), ("chunk_index",), ("content",), ("semantic_score",), ("keyword_score",), ("hybrid_score",)]
                self._rows = [("c1", "d1", "doc.pdf", 1, 0, "Hybrid RRF text passage", 0.9, 1.4, 0.032)]
            elif "from public.rate_limits" in s:
                self.description = [("window_start",), ("count",)]
                self._rows = [(9999999999, 1)]
            elif "from public.login_attempts" in s:
                self.description = [("failed_count",), ("locked_until",), ("updated_at",)]
                self._rows = [(0, 0, 0)]
            elif "from public.ingest_jobs" in s:
                self.description = [("job_id",), ("status",), ("progress_pct",), ("message",), ("filename",), ("cache_hit",), ("document_json",), ("error",), ("created_at",), ("updated_at",)]
                self._rows = [("j1", "completed", 100, "Done", "doc.pdf", True, None, "", "2026-12-17T00:00:00Z", "2026-12-17T00:00:00Z")]
            elif "from public.embedding_cache" in s:
                self.description = [("chunks_json",)]
                self._rows = [([{"content": "hello", "embedding": [0.5, 0.5]}],)]
            elif "from public.app_users" in s:
                self.description = [("id",), ("email",), ("phone",), ("password_hash",)]
                self._rows = []
            elif "returning id::text" in s or "from public.chat_messages" in s:
                self.description = [("id",), ("document_id",), ("role",), ("content",), ("sources",), ("created_at",)]
                self._rows = [("m1", "d1", "assistant", "Answer", [], "2026-12-17T00:00:00Z")]
            elif "from public.document_chunks" in s:
                self.description = [("chunk_index",), ("page_number",), ("content",)]
                self._rows = [(0, 1, "Chunk content")]
            elif "returning storage_key" in s or "select id, storage_key" in s:
                self.description = [("id",), ("storage_key",)]
                self._rows = [("d1", "u1/d1.pdf")]

        def executemany(self, sql, seq):
            pass

        def fetchone(self):
            return self._rows[0] if self._rows else None

        def fetchall(self):
            return list(self._rows)

        def close(self):
            pass

    class FakeRawPgConn:
        def __init__(self):
            self.autocommit = False
            self.closed = False

        def cursor(self):
            return FakePgCursor()

        def commit(self):
            pass

        def rollback(self):
            pass

        def close(self):
            self.closed = True

    monkeypatch.setattr("app.services.repositories.pg_conn._open_raw_pg8000", lambda dsn, autocommit=False: FakeRawPgConn())

    pg_settings = Settings(
        _env_file=None,
        data_dir=tmp_path / "pg_data",
        uploads_dir=tmp_path / "pg_uploads",
        database_url="postgresql://user:pass@ep-test.neon.tech/neondb?sslmode=require",
        app_secret="test-secret-for-pg-mock-coverage-1234",
        aws_access_key_id="minio",
        aws_secret_access_key="miniosecret",
        aws_endpoint_url_s3="https://s3.example.com",
    )
    pg_settings.data_dir.mkdir(parents=True, exist_ok=True)
    pg_settings.uploads_dir.mkdir(parents=True, exist_ok=True)

    pg_store = NeonPostgresStore(pg_settings)
    # Force S3 put_object failure -> Postgres bytea fallback branch
    pg_store._s3_client = SimpleNamespace(
        put_object=lambda **kw: (_ for _ in ()).throw(RuntimeError("S3 offline")),
        delete_object=lambda **kw: None,
    )

    pool = _PgConnectionPool("postgresql://u:p@localhost/db")
    raw, reused = pool.acquire()
    pool.release(raw, healthy=True)
    raw2, reused2 = pool.acquire()
    assert reused2 is True and raw2 is raw
    with _PgConnectionWrapper(raw2, manage_tx=True, pool=pool, from_pool=True) as w:
        assert w.execute("SELECT 1").rowcount == 1

    async def _exercise() -> None:
        doc = await pg_store.save_document(
            "u1",
            "doc.pdf",
            b"%PDF-1.4\nhello",
            "h1",
            1,
            [TextChunk(document_id="d1", page_number=1, chunk_index=0, content="hello", embedding=[0.1] * 768)],
            document_id="d1",
        )
        assert doc.filename == "doc.pdf"
        assert len(await pg_store.list_documents("u1")) == 1
        assert await pg_store.get_document("u1", "d1") is not None
        assert (await pg_store.get_document_file("u1", "d1"))[0] == "doc.pdf"  # type: ignore[index]
        hits = await pg_store.search_chunks_hybrid("u1", "hybrid", [0.1] * 768, "d1", 3)
        assert hits[0].chunk_id == "c1"
        nbrs = await pg_store.get_neighbor_chunks("u1", [("d1", 0)], window=1)
        assert ("d1", 0) in nbrs
        msg = await pg_store.add_chat_message("u1", "d1", "assistant", "Answer", hits)
        assert msg.id == "m1"
        assert len(await pg_store.list_chat_messages("u1", "d1")) == 1
        assert await pg_store.clear_chat_messages("u1", "d1") == 1
        await pg_store.save_cached_embeddings("h1", "m", 900, 160, [{"content": "hello", "embedding": [0.5, 0.5]}])
        assert await pg_store.get_cached_embeddings("h1", "m", 900, 160) is not None
        job = await pg_store.create_ingest_job("u1", "j1", "doc.pdf")
        assert job.status == "queued"
        await pg_store.update_ingest_job("u1", "j1", status="completed", progress_pct=100, message="Done", cache_hit=True, document=doc)
        assert (await pg_store.get_ingest_job("u1", "j1")).status == "completed"  # type: ignore[union-attr]
        assert await pg_store.check_rate_limit("rl:k", 5, 60) == (True, 0)
        assert await pg_store.record_login_failure("u@gmail.com", max_failures=3, lockout_seconds=60) == 0
        await pg_store.clear_login_failures("u@gmail.com")
        snap_usage, _ = await pg_store.get_workspace_snapshot("u1")
        assert snap_usage.uploads_used == 1
        assert await pg_store.delete_document("u1", "d1") is True
        assert await pg_store.delete_user_account("u1") >= 0

    asyncio.run(_exercise())


def test_quiz_llm_json_and_realtime_sealed_endpoints(tmp_path: Path) -> None:
    """Cover Gemini fenced-JSON flashcard parsing and configured Realtime query endpoints."""
    class QuizFakeAI:
        is_configured = True
        settings = Settings(_env_file=None, gemini_model="mock-pro")

        async def generate_text(self, prompt, system_instruction, model=None, temperature=0.25):
            return (
                '```json\n[{"question": "What is RRF?", "answer": "Reciprocal Rank Fusion.", "page_number": 2, "topic": "RAG"}]\n```',
                "mock-pro",
            )

    quiz = asyncio.run(
        generate_study_quiz(
            "d-q",
            "guide.pdf",
            [{"page_number": 2, "content": "RRF fuses BM25 and dense cosine similarity."}],
            QuizFakeAI(),  # type: ignore[arg-type]
        )
    )
    assert quiz.degraded is False and quiz.cards[0].question == "What is RRF?"

    rt_settings = Settings(
        _env_file=None,
        data_dir=tmp_path / "rt_data",
        uploads_dir=tmp_path / "rt_uploads",
        storage_mode="auto",
        database_url="postgresql://user:pass@localhost:5432/neondb",
        dev_otp_preview=True,
        neon_realtime_url="https://rt.example.neon.tech",
        neon_realtime_secret="nrt_live_1MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY",
        neon_realtime_db="neondb",
    )
    rt_settings.data_dir.mkdir(parents=True, exist_ok=True)
    rt_settings.uploads_dir.mkdir(parents=True, exist_ok=True)
    rt_store = LocalSQLiteStore(rt_settings)
    sealed = seal_live_query(
        sql="SELECT 1",
        parameters=["p1"],
        database="neondb",
        secret=rt_settings.neon_realtime_secret,
    )
    assert "capability" in sealed and "queryFingerprint" in sealed

    app = create_app()
    app.dependency_overrides[get_settings] = lambda: rt_settings
    app.dependency_overrides[get_store] = lambda: rt_store
    app.dependency_overrides[get_ai_client] = lambda: GeminiAIClient(rt_settings)
    client = TestClient(app)

    s = client.post(
        "/api/auth/register/start",
        json={"email": "rtuser@gmail.com", "phone": "+919844445555", "password": "Password1", "confirm_password": "Password1"},
    ).json()
    tok = client.post(
        "/api/auth/register/verify",
        json={"challenge_id": s["challenge_id"], "email_code": s["preview_email_code"], "phone_code": s["preview_phone_code"]},
    ).json()["access_token"]
    hdrs = {"Authorization": f"Bearer {tok}"}

    docs_seal = client.post("/api/realtime/documents-live", headers=hdrs)
    assert docs_seal.status_code == 200 and "capability" in docs_seal.json()
    usage_seal = client.post("/api/realtime/usage-live", headers=hdrs)
    assert usage_seal.status_code == 200 and "capability" in usage_seal.json()
