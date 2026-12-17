"""Unit and API integration tests for PaperLens backend."""

import asyncio
from pathlib import Path
from fastapi.testclient import TestClient

from app.config import Settings, get_settings
from app.dependencies import get_ai_client, get_store
from app.main import create_app
from app.services.llm_client import GeminiAIClient
from app.services.pdf_processor import chunk_pages, extract_pdf_pages
from app.services.retrieval import hybrid_rank_chunks
from app.services.store import LocalSQLiteStore
from app.services.summarizer import generate_document_summary


def _build_minimal_pdf(pages_text: list[str]) -> bytes:
    """Create a valid multi-page PDF with extractable text streams using only stdlib."""
    objects: list[bytes] = []

    def _add_obj(body: bytes) -> int:
        objects.append(body)
        return len(objects)

    catalog_id = _add_obj(b"")
    pages_id = _add_obj(b"")
    font_id = _add_obj(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")

    page_ids: list[int] = []
    for text in pages_text:
        safe = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        stream = f"BT /F1 12 Tf 50 750 Td ({safe}) Tj ET".encode("latin-1")
        content_obj = (
            f"<< /Length {len(stream)} >>\nstream\n".encode("ascii")
            + stream
            + b"\nendstream"
        )
        content_id = _add_obj(content_obj)
        page_obj = (
            f"<< /Type /Page /Parent {pages_id} 0 R "
            f"/MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 {font_id} 0 R >> >> "
            f"/Contents {content_id} 0 R >>"
        ).encode("ascii")
        page_ids.append(_add_obj(page_obj))

    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects[catalog_id - 1] = f"<< /Type /Catalog /Pages {pages_id} 0 R >>".encode("ascii")
    objects[pages_id - 1] = (
        f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode("ascii")
    )

    output = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for idx, obj in enumerate(objects, start=1):
        offsets.append(len(output))
        output.extend(f"{idx} 0 obj\n".encode("ascii"))
        output.extend(obj)
        output.extend(b"\nendobj\n")

    xref_pos = len(output)
    output.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets:
        output.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    output.extend(
        (
            f"trailer\n<< /Size {len(objects) + 1} /Root {catalog_id} 0 R >>\n"
            f"startxref\n{xref_pos}\n%%EOF\n"
        ).encode("ascii")
    )
    return bytes(output)


def _create_test_client(tmp_path: Path) -> TestClient:
    settings = Settings(
        _env_file=None,
        gemini_api_key="",
        data_dir=tmp_path / "data",
        uploads_dir=tmp_path / "uploads",
        storage_mode="local",
        dev_otp_preview=True,
    )
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    settings.uploads_dir.mkdir(parents=True, exist_ok=True)

    store = LocalSQLiteStore(settings)
    ai_client = GeminiAIClient(settings)
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_store] = lambda: store
    app.dependency_overrides[get_ai_client] = lambda: ai_client
    return TestClient(app)


def _register_and_login(
    client: TestClient, email: str, phone: str, password: str = "Pass1234"
) -> dict[str, str]:
    start_resp = client.post(
        "/api/auth/register/start",
        json={
            "email": email,
            "phone": phone,
            "password": password,
            "confirm_password": password,
        },
    )
    assert start_resp.status_code == 200, start_resp.text
    start_data = start_resp.json()

    verify_resp = client.post(
        "/api/auth/register/verify",
        json={
            "challenge_id": start_data["challenge_id"],
            "email_code": start_data["preview_email_code"],
            "phone_code": start_data["preview_phone_code"],
        },
    )
    assert verify_resp.status_code == 201, verify_resp.text
    token = verify_resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_pdf_extraction_and_chunking() -> None:
    pdf_bytes = _build_minimal_pdf(
        [
            "DocuMind AI uses Hybrid Retrieval combining BM25 keyword search and pgvector embeddings.",
            "Map-Reduce summarization processes large technical documents batch by batch across pages.",
        ]
    )
    pages = extract_pdf_pages(pdf_bytes)
    assert len(pages) == 2
    assert pages[0].page_number == 1
    assert "Hybrid Retrieval" in pages[0].text
    assert pages[1].page_number == 2

    chunks = chunk_pages("doc-1", pages, chunk_size=50, overlap=10)
    assert len(chunks) >= 2
    assert all(ch.page_number in (1, 2) for ch in chunks)


def test_hybrid_rank_chunks_prioritizes_exact_and_semantic_matches() -> None:
    candidates = [
        {
            "id": "c1",
            "document_id": "d1",
            "filename": "paper.pdf",
            "page_number": 1,
            "chunk_index": 0,
            "content": "Cooking recipes require fresh vegetables and gentle simmering.",
            "embedding": [0.1, 0.9, 0.0],
        },
        {
            "id": "c2",
            "document_id": "d1",
            "filename": "paper.pdf",
            "page_number": 3,
            "chunk_index": 1,
            "content": "Reciprocal Rank Fusion combines BM25 sparse scores with dense vector similarity.",
            "embedding": [0.95, 0.05, 0.0],
        },
    ]
    ranked = hybrid_rank_chunks(
        query="How does Reciprocal Rank Fusion combine BM25?",
        query_embedding=[0.96, 0.04, 0.0],
        candidates=candidates,
        top_k=2,
    )
    assert len(ranked) == 2
    assert ranked[0].chunk_id == "c2"
    assert ranked[0].page_number == 3
    assert ranked[0].keyword_score > 0


def test_unauthenticated_users_cannot_access_ai_or_documents(tmp_path: Path) -> None:
    client = _create_test_client(tmp_path)
    pdf_bytes = _build_minimal_pdf(["Sample protected PDF text."])

    assert client.get("/api/auth/me").status_code == 401
    assert client.get("/api/documents").status_code == 401
    assert (
        client.post(
            "/api/documents/upload",
            files={"file": ("test.pdf", pdf_bytes, "application/pdf")},
        ).status_code
        == 401
    )
    assert client.post("/api/documents/sample").status_code == 401
    assert client.post("/api/documents/search", json={"query": "hello"}).status_code == 401
    assert (
        client.post("/api/documents/doc-1/ask", json={"question": "test"}).status_code == 401
    )
    assert (
        client.post("/api/documents/doc-1/summarize", json={"mode": "executive"}).status_code
        == 401
    )


def test_registration_validation_otp_and_forgot_password_flow(tmp_path: Path) -> None:
    client = _create_test_client(tmp_path)

    # Reject placeholder / invalid email domains and mismatched passwords
    bad_email = client.post(
        "/api/auth/register/start",
        json={
            "email": "user@example.com",
            "phone": "+919876543210",
            "password": "Password1",
            "confirm_password": "Password1",
        },
    )
    assert bad_email.status_code == 400

    bad_pw = client.post(
        "/api/auth/register/start",
        json={
            "email": "abhishek@gmail.com",
            "phone": "+919876543210",
            "password": "Password1",
            "confirm_password": "Password2",
        },
    )
    assert bad_pw.status_code == 400

    # Complete full registration with Email + Phone OTP verification
    bearer = _register_and_login(client, "abhishek@gmail.com", "+919876543210", "Initial123")
    me = client.get("/api/auth/me", headers=bearer)
    assert me.status_code == 200
    assert me.json()["email"] == "abhishek@gmail.com"
    assert me.json()["phone"] == "+919876543210"

    # Forgot Password 3-step flow with registered email verification
    fp_start = client.post(
        "/api/auth/forgot-password/start",
        json={"email": "abhishek@gmail.com"},
    )
    assert fp_start.status_code == 200
    fp_start_data = fp_start.json()

    fp_submit = client.post(
        "/api/auth/forgot-password/submit",
        json={
            "challenge_id": fp_start_data["challenge_id"],
            "reset_code": fp_start_data["preview_code"],
            "new_password": "Updated999",
            "confirm_password": "Updated999",
        },
    )
    assert fp_submit.status_code == 200
    fp_submit_data = fp_submit.json()

    fp_verify = client.post(
        "/api/auth/forgot-password/verify",
        json={
            "verify_challenge_id": fp_submit_data["verify_challenge_id"],
            "verification_code": fp_submit_data["preview_code"],
        },
    )
    assert fp_verify.status_code == 200

    # Old password fails; new verified password succeeds
    old_login = client.post(
        "/api/auth/login",
        json={"email": "abhishek@gmail.com", "password": "Initial123"},
    )
    assert old_login.status_code == 401

    new_login = client.post(
        "/api/auth/login",
        json={"email": "abhishek@gmail.com", "password": "Updated999"},
    )
    assert new_login.status_code == 200
    assert "access_token" in new_login.json()

    # Stateless Phone OTP flow (works in both local & Supabase modes)
    otp_start = client.post(
        "/api/auth/phone-otp/start",
        json={"phone": "+919876543210", "email": "abhishek@gmail.com"},
    )
    assert otp_start.status_code == 200
    otp_data = otp_start.json()
    otp_verify = client.post(
        "/api/auth/phone-otp/verify",
        json={
            "challenge_token": otp_data["challenge_token"],
            "code": otp_data["preview_phone_code"],
        },
    )
    assert otp_verify.status_code == 200
    assert otp_verify.json()["verified"] is True


def test_authenticated_pdf_workflow_isolation_quiz_search_and_delete(tmp_path: Path) -> None:
    client = _create_test_client(tmp_path)
    alpha_headers = _register_and_login(client, "alpha@gmail.com", "+919811111111")
    beta_headers = _register_and_login(client, "beta@gmail.com", "+919822222222")

    pdf_bytes = _build_minimal_pdf(
        [
            "Transformers use self-attention mechanisms to model long-range dependencies across tokens.",
            "Retrieval-Augmented Generation grounds LLM answers with explicit page citations.",
        ]
    )

    upload_resp = client.post(
        "/api/documents/upload",
        files={"file": ("transformers.pdf", pdf_bytes, "application/pdf")},
        headers=alpha_headers,
    )
    assert upload_resp.status_code == 201, upload_resp.text
    doc_id = upload_resp.json()["id"]
    assert upload_resp.json()["page_count"] == 2

    # Multi-tenant isolation check
    beta_list = client.get("/api/documents", headers=beta_headers)
    assert beta_list.status_code == 200
    assert beta_list.json() == []

    # Summarize, Q&A, Stream, Quiz, Search, Pages, Clear Chat
    sum_resp = client.post(
        f"/api/documents/{doc_id}/summarize",
        json={"mode": "executive"},
        headers=alpha_headers,
    )
    assert sum_resp.status_code == 200
    assert "Transformers" in sum_resp.json()["content"]

    ask_resp = client.post(
        f"/api/documents/{doc_id}/ask",
        json={"question": "How does RAG ground answers?", "top_k": 2},
        headers=alpha_headers,
    )
    assert ask_resp.status_code == 200
    assert ask_resp.json()["sources"][0]["page_number"] == 2

    stream_resp = client.post(
        f"/api/documents/{doc_id}/ask/stream",
        json={"question": "What do Transformers use?", "top_k": 2},
        headers=alpha_headers,
    )
    assert stream_resp.status_code == 200
    assert "event: sources" in stream_resp.text
    assert "event: done" in stream_resp.text

    quiz_resp = client.post(f"/api/documents/{doc_id}/quiz", headers=alpha_headers)
    assert quiz_resp.status_code == 200
    assert len(quiz_resp.json()["cards"]) >= 1

    search_resp = client.post(
        "/api/documents/search",
        json={"query": "self-attention", "top_k": 3},
        headers=alpha_headers,
    )
    assert search_resp.status_code == 200
    assert search_resp.json()[0]["page_number"] == 1

    pages_resp = client.get(f"/api/documents/{doc_id}/pages", headers=alpha_headers)
    assert pages_resp.status_code == 200
    assert len(pages_resp.json()) == 2

    clear_resp = client.delete(f"/api/documents/{doc_id}/messages", headers=alpha_headers)
    assert clear_resp.status_code == 204
    assert client.get(f"/api/documents/{doc_id}/messages", headers=alpha_headers).json() == []

    del_resp = client.delete(f"/api/documents/{doc_id}", headers=alpha_headers)
    assert del_resp.status_code == 204


def test_map_reduce_summarizer_for_large_documents(tmp_path: Path) -> None:
    settings = Settings(
        gemini_api_key="fake-test-key",
        data_dir=tmp_path / "data",
        uploads_dir=tmp_path / "uploads",
        storage_mode="local",
    )
    ai_client = GeminiAIClient(settings)
    calls: list[str] = []

    async def fake_generate_text(
        prompt: str,
        system_instruction: str,
        model: str | None = None,
        temperature: float = 0.2,
    ) -> tuple[str, str]:
        calls.append(model or settings.gemini_model)
        if "Combine these section summaries" in prompt:
            return "Final synthesized summary [Page 1] [Page 2].", settings.gemini_model
        return "Section summary point [Page 1].", settings.gemini_fast_model

    ai_client.generate_text = fake_generate_text  # type: ignore[method-assign]

    large_chunks = [
        {
            "id": f"c-{i}",
            "document_id": "big-doc",
            "filename": "big.pdf",
            "page_number": i + 1,
            "chunk_index": i,
            "content": f"Detailed research content on page {i + 1}. " * 150,
        }
        for i in range(6)
    ]

    result = asyncio.run(
        generate_document_summary(
            document_id="big-doc",
            filename="big.pdf",
            chunks=large_chunks,
            existing_summaries={},
            ai_client=ai_client,
            mode="detailed",
        )
    )
    assert result.strategy == "map_reduce"
    assert "Final synthesized summary" in result.content
    assert len(calls) >= 3
    assert calls[-1] == settings.gemini_model


def test_realtime_query_sealing_and_auth_enforcement(tmp_path: Path) -> None:
    """Verify Neon Realtime sealing produces valid Compact JWE capabilities and enforces auth."""
    import base64
    import json
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from app.services.realtime import PgParam, seal_live_query

    raw_key = bytes(range(32))
    secret = "nrt_live_1" + base64.urlsafe_b64encode(raw_key).rstrip(b"=").decode("ascii")
    sealed = seal_live_query(
        sql="SELECT id, filename FROM public.documents WHERE user_id = $1 AND created_at > $2",
        parameters=["user-123", PgParam.date("2026-12-15")],
        database="neondb",
        secret=secret,
        now_epoch_seconds=1700000000,
    )
    parts = sealed["capability"].split(".")
    assert len(parts) == 5
    assert parts[1] == ""
    assert len(sealed["queryFingerprint"]) == 64
    assert sealed["expiresAt"] == 1700000060 * 1000

    def _b64u_dec(seg: str) -> bytes:
        return base64.urlsafe_b64decode(seg + "=" * (-len(seg) % 4))

    header = json.loads(_b64u_dec(parts[0]).decode("utf-8"))
    assert header == {"alg": "dir", "enc": "A256GCM", "v": 2}
    iv = _b64u_dec(parts[2])
    ct_tag = _b64u_dec(parts[3]) + _b64u_dec(parts[4])
    claims = json.loads(AESGCM(raw_key).decrypt(iv, ct_tag, parts[0].encode("ascii")).decode("utf-8"))
    assert claims["database"] == "neondb"
    assert claims["aud"] == "realtime-proxy"
    assert claims["query_fingerprint"] == sealed["queryFingerprint"]
    assert claims["parameters"][0]["type_oid"] == 0
    assert claims["parameters"][1]["type_oid"] == 1082

    client = _create_test_client(tmp_path)
    assert client.post("/api/realtime/documents-live").status_code == 401

    headers = _register_and_login(client, "rt@gmail.com", "+919876500099")
    # Enable Realtime settings cleanly on the test app
    rt_settings = Settings(
        _env_file=None,
        gemini_api_key="",
        data_dir=tmp_path / "data",
        uploads_dir=tmp_path / "uploads",
        storage_mode="auto",
        database_url="postgresql://user:pass@localhost/neondb",
        neon_realtime_url="wss://realtime.example.neon.tech/",
        neon_realtime_secret=secret,
    )
    client.app.dependency_overrides[get_settings] = lambda: rt_settings  # type: ignore[union-attr]
    resp = client.post("/api/realtime/documents-live", headers=headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["capability"].startswith("eyJ")
    assert len(body["queryFingerprint"]) == 64


def test_phone_otp_requires_real_sms_delivery_when_preview_disabled(
    tmp_path: Path, monkeypatch
) -> None:
    """Ensure Phone OTP never renders on the website when DEV_OTP_PREVIEW=false and sends via SMS provider."""
    import re
    import httpx

    client = _create_test_client(tmp_path)
    no_sms_settings = Settings(
        _env_file=None,
        data_dir=tmp_path / "data",
        uploads_dir=tmp_path / "uploads",
        storage_mode="local",
        dev_otp_preview=False,
    )
    client.app.dependency_overrides[get_settings] = lambda: no_sms_settings  # type: ignore[union-attr]

    blocked = client.post(
        "/api/auth/phone-otp/start",
        json={"email": "student@gmail.com", "phone": "+919876543210"},
    )
    assert blocked.status_code == 503

    sent_sms: list[dict] = []

    class FakeResp:
        is_error = False
        status_code = 201
        text = '{"sid":"SM123"}'

        @staticmethod
        def json():
            return {"return": True, "sid": "SM123"}

    async def fake_post(self, url, **kwargs):
        sent_sms.append({"url": url, "data": kwargs.get("data"), "json": kwargs.get("json")})
        return FakeResp()

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    twilio_settings = Settings(
        _env_file=None,
        data_dir=tmp_path / "data",
        uploads_dir=tmp_path / "uploads",
        storage_mode="local",
        dev_otp_preview=False,
        twilio_account_sid="ACtest123",
        twilio_auth_token="tokensecret",
        twilio_from_number="+15005550006",
    )
    client.app.dependency_overrides[get_settings] = lambda: twilio_settings  # type: ignore[union-attr]

    ok = client.post(
        "/api/auth/phone-otp/start",
        json={"email": "student@gmail.com", "phone": "8655414524"},
    )
    assert ok.status_code == 200, ok.text
    payload = ok.json()
    assert payload["phone_delivery"] == "sms"
    assert payload["preview_phone_code"] is None
    assert len(sent_sms) == 1
    assert sent_sms[0]["data"]["To"] == "+918655414524"
    code = re.search(r"\b(\d{6})\b", sent_sms[0]["data"]["Body"]).group(1)

    verified = client.post(
        "/api/auth/phone-otp/verify",
        json={"challenge_token": payload["challenge_token"], "code": code},
    )
    assert verified.status_code == 200
    assert verified.json()["verified"] is True

    # Also verify Fast2SMS payload normalization for Indian +91 numbers
    fast2sms_settings = Settings(
        _env_file=None,
        data_dir=tmp_path / "data",
        uploads_dir=tmp_path / "uploads",
        storage_mode="local",
        dev_otp_preview=False,
        fast2sms_api_key="fast2sms_test_key",
    )
    client.app.dependency_overrides[get_settings] = lambda: fast2sms_settings  # type: ignore[union-attr]
    f2s = client.post(
        "/api/auth/phone-otp/start",
        json={"email": "student@gmail.com", "phone": "+91 98765 43210"},
    )
    assert f2s.status_code == 200, f2s.text
    assert f2s.json()["phone_delivery"] == "sms"
    assert f2s.json()["preview_phone_code"] is None
    assert sent_sms[-1]["url"] == "https://www.fast2sms.com/dev/bulkV2"
    assert sent_sms[-1]["json"]["numbers"] == "9876543210"
    assert sent_sms[-1]["json"]["route"] == "q"

    # Also verify Twilio Verify OTP flow (start Verifications + VerificationCheck)
    verify_calls: list[dict] = []

    class VerifyFakeResp:
        def __init__(self, status_val: str):
            self.is_error = False
            self.status_code = 201
            self._status = status_val
            self.text = "{}"

        def json(self):
            return {"status": self._status}

    async def fake_verify_post(self, url, **kwargs):
        data = kwargs.get("data") or {}
        verify_calls.append({"url": url, "data": data})
        if url.endswith("/VerificationCheck"):
            return VerifyFakeResp("approved" if data.get("Code") == "654321" else "pending")
        return VerifyFakeResp("pending")

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_verify_post)
    tv_settings = Settings(
        _env_file=None,
        data_dir=tmp_path / "data",
        uploads_dir=tmp_path / "uploads",
        storage_mode="local",
        dev_otp_preview=False,
        twilio_account_sid="ACtest123",
        twilio_auth_token="tokensecret",
        twilio_verify_service_sid="VAtest456",
    )
    client.app.dependency_overrides[get_settings] = lambda: tv_settings  # type: ignore[union-attr]

    tv_start = client.post(
        "/api/auth/phone-otp/start",
        json={"email": "student@gmail.com", "phone": "8655414524"},
    )
    assert tv_start.status_code == 200, tv_start.text
    assert tv_start.json()["phone"] == "+918655414524"
    assert tv_start.json()["phone_delivery"] == "sms"
    assert tv_start.json()["preview_phone_code"] is None
    assert verify_calls[-1]["url"].endswith("/VAtest456/Verifications")

    bad_check = client.post(
        "/api/auth/phone-otp/verify",
        json={"challenge_token": tv_start.json()["challenge_token"], "code": "000000"},
    )
    assert bad_check.status_code == 400

    good_check = client.post(
        "/api/auth/phone-otp/verify",
        json={"challenge_token": tv_start.json()["challenge_token"], "code": "654321"},
    )
    assert good_check.status_code == 200
    assert good_check.json()["verified"] is True


def test_delete_account_and_cors_on_unexpected_errors(tmp_path: Path) -> None:
    """Verify authenticated account deletion wipes user/docs and 500 errors keep CORS headers."""
    client = _create_test_client(tmp_path)
    headers = _register_and_login(client, "delme@gmail.com", "+919876500111")

    pdf_bytes = _build_minimal_pdf(["Account deletion cascade test document."])
    up = client.post(
        "/api/documents/upload",
        headers=headers,
        files={"file": ("delete_me.pdf", pdf_bytes, "application/pdf")},
    )
    assert up.status_code == 201
    boot = client.get("/api/auth/bootstrap", headers=headers)
    assert boot.status_code == 200
    assert boot.json()["user"]["email"] == "delme@gmail.com"
    assert len(boot.json()["documents"]) == 1
    assert len(client.get("/api/documents", headers=headers).json()) == 1

    # Unauthenticated account delete must be rejected (fresh client without cookies or Bearer)
    assert TestClient(client.app).delete("/api/auth/account").status_code == 401  # type: ignore[arg-type]

    # Authenticated account delete removes user + documents + denies future access
    deleted = client.delete("/api/auth/account", headers=headers)
    assert deleted.status_code == 200
    assert "1 document(s) removed" in deleted.json()["message"]
    assert client.get("/api/auth/me", headers=headers).status_code == 401

    # Unhandled backend exceptions must still include CORS headers for browser origins
    app = client.app  # type: ignore[union-attr]

    @app.get("/api/test-boom")
    async def _boom() -> dict[str, str]:
        raise RuntimeError("boom")

    boom_client = TestClient(app, raise_server_exceptions=False)
    err_resp = boom_client.get(
        "/api/test-boom",
        headers={"Origin": "http://localhost:3000"},
    )
    assert err_resp.status_code == 500
    assert err_resp.headers.get("access-control-allow-origin") == "http://localhost:3000"
    assert "boom" not in err_resp.json()["detail"]
    assert err_resp.json().get("request_id")
    assert err_resp.headers.get("x-request-id") == err_resp.json()["request_id"]


def test_bind_simple_sql_escaping_and_validation(tmp_path: Path) -> None:
    """Verify real parameterized queries block SQL injection and validate parameter types/counts."""
    import pytest
    from app.services.store import LocalSQLiteStore, sanitize_sql_params, validate_sql_params

    # Parameterized placeholder validation keeps string literals/comments untouched & rejects bad counts/NaN
    sql = (
        "SELECT '%s' AS lit, %s AS q, %s AS flag, %s AS n, %s AS f, %s AS nil, %s AS raw "
        "-- keep %s in comment"
    )
    stmt, bound_vals = validate_sql_params(
        sql,
        ("x' OR '1'='1; %s $$\x00", True, 42, 3.5, None, b"\xde\xad\xbe\xef"),
    )
    assert "SELECT '%s' AS lit" in stmt
    assert "$1 AS q" in stmt and "$6 AS raw" in stmt
    assert "x' OR '1'='1; %s $$" in bound_vals[0]
    assert "\x00" not in bound_vals[0]
    assert bound_vals[1] is True
    assert bound_vals[2] == 42
    assert bound_vals[3] == 3.5
    assert bound_vals[4] is None
    assert bound_vals[5] == b"\xde\xad\xbe\xef"
    assert stmt.endswith("-- keep %s in comment")

    with pytest.raises(ValueError):
        sanitize_sql_params((float("nan"),))
    with pytest.raises(ValueError):
        validate_sql_params("SELECT %s, %s", ("only_one",))
    with pytest.raises(ValueError):
        validate_sql_params("SELECT %s", ("one", "extra"))

    # End-to-end injection check against LocalSQLiteStore
    settings = Settings(
        _env_file=None,
        data_dir=tmp_path / "inj_data",
        uploads_dir=tmp_path / "inj_uploads",
        storage_mode="local",
        dev_otp_preview=True,
    )
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    settings.uploads_dir.mkdir(parents=True, exist_ok=True)
    store = LocalSQLiteStore(settings)
    cid, ecode, pcode = store.create_registration_challenge("victim@gmail.com", "+919800000001", "Pass1234")
    store.complete_registration(cid, ecode, pcode)

    with pytest.raises(PermissionError):
        store.authenticate_local_user("victim@gmail.com' OR '1'='1", "anything")
    with pytest.raises(PermissionError):
        store.authenticate_local_user("' UNION SELECT * FROM local_users --", "anything")


def test_python_served_web_ui_and_assets(tmp_path: Path) -> None:
    """Verify FastAPI serves complete Python HTML pages, static CSS/JS, and auth mode."""
    client = _create_test_client(tmp_path)

    home = client.get("/")
    assert home.status_code == 200
    assert "text/html" in home.headers["content-type"]
    assert "PaperLens" in home.text
    assert "landing-view" in home.text
    assert "workspace-view" in home.text
    assert "btn-mobile-sidebar" in home.text
    assert "sidebar-backdrop" in home.text
    assert "landing-cat-pills" in home.text
    assert "wf-preview-modal" in home.text
    assert "/static/cards/exec-brief.svg" in home.text
    assert "library-grid" in home.text
    assert "Delete Account" in home.text
    # User-facing UI must never expose backend API key inputs or setup notices
    assert "GEMINI_API_KEY" not in home.text
    assert "Setup Notice" not in home.text
    assert "Set Key" not in home.text

    login = client.get("/login")
    assert login.status_code == 200
    assert "Sign In to Workspace" in login.text
    assert "data-toggle-pw" in login.text
    assert "Forgot password?" in login.text

    reg = client.get("/login?mode=register")
    assert reg.status_code == 200
    assert "register_form" in reg.text
    assert "Phone Number (for SMS OTP Verification)" in reg.text

    ws_page = client.get("/workspace")
    assert ws_page.status_code == 200
    assert '"page": "workspace"' in ws_page.text

    css = client.get("/static/styles.css")
    assert css.status_code == 200
    assert "--bg-canvas" in css.text

    js = client.get("/static/app.js")
    assert js.status_code == 200
    assert "/api/auth/bootstrap" in js.text
    assert "/api/auth/neon/login" in js.text
    assert "X-Gemini-Api-Key" not in js.text
    assert "GEMINI_API_KEY" not in js.text

    card_svg = client.get("/static/cards/exec-brief.svg")
    assert card_svg.status_code == 200
    assert "<svg" in card_svg.text

    mode = client.get("/api/auth/mode")
    assert mode.status_code == 200
    assert "neon_auth_enabled" in mode.json()
    assert "twilio_sms_enabled" in mode.json()

    # Fallback AI responses must stay user-facing with zero developer Setup Notice / key text
    headers = _register_and_login(client, "nofallbackleak@gmail.com", "+919876543999")
    pdf_bytes = _build_minimal_pdf(["DocuMind AI clean user facing response test document."])
    doc_id = client.post(
        "/api/documents/upload",
        headers=headers,
        files={"file": ("clean_ui.pdf", pdf_bytes, "application/pdf")},
    ).json()["id"]
    summary_text = client.post(
        f"/api/documents/{doc_id}/summarize",
        headers=headers,
        json={"mode": "executive"},
    ).json()["content"]
    ask_text = client.post(
        f"/api/documents/{doc_id}/ask",
        headers=headers,
        json={"question": "What is DocuMind AI?", "scope": "document"},
    ).json()["answer"]
    quiz_ans = client.post(f"/api/documents/{doc_id}/quiz", headers=headers).json()["cards"][0]["answer"]
    for txt in (summary_text, ask_text, quiz_ans):
        assert "GEMINI_API_KEY" not in txt
        assert "Setup Notice" not in txt
        assert "backend/.env" not in txt


def test_trained_nlp_modes_persistence_qa_and_quiz(tmp_path: Path) -> None:
    """Verify trained ML model weights, 4 distinct summary modes, persistence, QA intents, and quiz."""
    from app.services.nlp_engine import predict_role_probs

    overview_probs = predict_role_probs(
        "This whitepaper presents a multi-tenant PDF summarization platform.", rel_pos=0.05, page_number=1
    )
    finding_probs = predict_role_probs(
        "Results show hybrid retrieval achieved 100% Hit@3 accuracy with 1.3 ms latency.", rel_pos=0.85, page_number=4
    )
    noise_probs = predict_role_probs("Page 4 of 12", rel_pos=0.5, page_number=4)
    assert overview_probs["overview"] > overview_probs["noise"]
    assert finding_probs["finding"] > finding_probs["noise"]
    assert noise_probs["noise"] > noise_probs["overview"]

    client = _create_test_client(tmp_path)
    headers = _register_and_login(client, "nlpqa@gmail.com", "+919876543222")

    sample_resp = client.post("/api/documents/sample", headers=headers)
    assert sample_resp.status_code == 201, sample_resp.text
    doc_id = sample_resp.json()["id"]

    mode_outputs: dict[str, str] = {}
    for mode in ("executive", "bullets", "detailed", "study_notes"):
        r = client.post(
            f"/api/documents/{doc_id}/summarize",
            json={"mode": mode},
            headers=headers,
        )
        assert r.status_code == 200, r.text
        data = r.json()
        assert data["strategy"] == "trained_nlp"
        assert data["model_used"] == "paperlens-ml-v1"
        assert "[Page " in data["content"]
        mode_outputs[mode] = data["content"]

    # Every mode must be meaningfully distinct
    assert len(set(mode_outputs.values())) == 4
    assert "### Executive Summary" in mode_outputs["executive"]
    assert "### Structured Key Takeaways" in mode_outputs["bullets"]
    assert "### Detailed Section-by-Section Analysis" in mode_outputs["detailed"]
    assert "#### Core Concepts & Terminology" in mode_outputs["study_notes"]
    assert "#### Quick Self-Test Q&A" in mode_outputs["study_notes"]

    # Summaries must persist across document list/refresh
    docs = client.get("/api/documents", headers=headers).json()
    assert len(docs) == 1
    assert set(docs[0]["summaries"].keys()) == {"executive", "bullets", "detailed", "study_notes"}

    # Question-aware Q&A intents
    how_ans = client.post(
        f"/api/documents/{doc_id}/ask",
        json={"question": "Explain the methodology step by step", "scope": "document"},
        headers=headers,
    ).json()["answer"]
    assert "1." in how_ans and "[Page " in how_ans

    exam_ans = client.post(
        f"/api/documents/{doc_id}/ask",
        json={"question": "Create 5 likely exam / viva questions from this PDF", "scope": "document"},
        headers=headers,
    ).json()["answer"]
    assert "1. **" in exam_ans and "*Answer:*" in exam_ans

    lim_ans = client.post(
        f"/api/documents/{doc_id}/ask",
        json={"question": "What limitations, risks, or future work are mentioned?", "scope": "document"},
        headers=headers,
    ).json()["answer"]
    assert "do not explicitly list" in lim_ans.lower() or "limit" in lim_ans.lower()

    quiz = client.post(f"/api/documents/{doc_id}/quiz", headers=headers).json()
    assert quiz["model_used"] == "paperlens-ml-v1"
    assert len(quiz["cards"]) >= 4
    assert all(c["question"].endswith("?") for c in quiz["cards"])


def test_twilio_trial_unverified_number_falls_back_to_email_otp(
    tmp_path: Path, monkeypatch
) -> None:
    """Verify Twilio Trial 21608 falls back to Email OTP while verified SMS stays strict."""
    import httpx

    client = _create_test_client(tmp_path)

    class TrialBlockResp:
        is_error = True
        status_code = 400
        text = '{"code": 21608, "message": "Add a verified tester in Try out Verify"}'

        @staticmethod
        def json():
            return {
                "code": 21608,
                "message": "The number +919876543210 is unverified. Add a verified tester.",
            }

    async def fake_twilio_block(self, url, **kwargs):
        return TrialBlockResp()

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_twilio_block)

    # 1. Neon Auth flow: /phone-otp/start falls back cleanly on Twilio Trial 21608
    neon_trial_settings = Settings(
        _env_file=None,
        data_dir=tmp_path / "data",
        uploads_dir=tmp_path / "uploads",
        storage_mode="auto",
        dev_otp_preview=False,
        neon_auth_base_url="https://auth.example.neon.tech/neondb/auth",
        neon_auth_jwks_url="https://auth.example.neon.tech/neondb/auth/.well-known/jwks.json",
        twilio_account_sid="ACtest123",
        twilio_auth_token="tokensecret",
        twilio_verify_service_sid="VAtest456",
    )
    client.app.dependency_overrides[get_settings] = lambda: neon_trial_settings  # type: ignore[union-attr]

    start_resp = client.post(
        "/api/auth/phone-otp/start",
        json={"email": "teammate@gmail.com", "phone": "+91 9876543210"},
    )
    assert start_resp.status_code == 200, start_resp.text
    start_data = start_resp.json()
    assert start_data["phone_delivery"] == "email_fallback"
    assert start_data["preview_phone_code"] is None
    assert start_data["phone"] == "+919876543210"

    # Mock Neon email OTP signup call in auth router
    captured_neon: list[str] = []

    async def fake_neon_signup(settings, email, password, origin):
        captured_neon.append(email)

    monkeypatch.setattr("app.routers.auth.neon_sign_up_and_send_email_otp", fake_neon_signup)

    reg_resp = client.post(
        "/api/auth/neon/register",
        json={
            "email": "teammate@gmail.com",
            "password": "Password1",
            "confirm_password": "Password1",
            "phone_challenge_token": start_data["challenge_token"],
            "phone_code": "EMAIL_OTP",
        },
    )
    assert reg_resp.status_code == 200, reg_resp.text
    assert captured_neon == ["teammate@gmail.com"]

    # 2. Local registration flow also falls back to Email OTP cleanly when preview/SMTP enabled
    local_trial_settings = Settings(
        _env_file=None,
        data_dir=tmp_path / "data",
        uploads_dir=tmp_path / "uploads",
        storage_mode="local",
        dev_otp_preview=True,
        twilio_account_sid="ACtest123",
        twilio_auth_token="tokensecret",
        twilio_from_number="+15005550006",
    )
    client.app.dependency_overrides[get_settings] = lambda: local_trial_settings  # type: ignore[union-attr]

    local_start = client.post(
        "/api/auth/register/start",
        json={
            "email": "localteam@gmail.com",
            "phone": "+919876543210",
            "password": "Password1",
            "confirm_password": "Password1",
        },
    )
    assert local_start.status_code == 200, local_start.text
    ls_data = local_start.json()
    assert ls_data["phone_delivery"] == "email_fallback"
    assert ls_data["preview_phone_code"] is None
    assert ls_data["preview_email_code"]

    local_verify = client.post(
        "/api/auth/register/verify",
        json={
            "challenge_id": ls_data["challenge_id"],
            "email_code": ls_data["preview_email_code"],
            "phone_code": "EMAIL_OTP",
        },
    )
    assert local_verify.status_code == 201, local_verify.text
    assert local_verify.json()["user"]["email_verified"] is True
    assert local_verify.json()["user"]["phone_verified"] is False


def test_phase0_security_hardening(tmp_path: Path, monkeypatch) -> None:
    """Verify rate limiting, DB OTP attempt limits, login lockout, 600k rehash, uploads, headers, cookies/CSRF, and prod startup checks."""
    import hashlib
    import pytest
    from app.config import resolve_hmac_secret, validate_startup_config
    from app.services.store import LocalSQLiteStore

    # 1. Production startup checks refuse DEV_OTP_PREVIEW=true or missing APP_SECRET (no derivation)
    monkeypatch.setenv("VERCEL", "1")
    with pytest.raises(RuntimeError, match="DEV_OTP_PREVIEW"):
        validate_startup_config(
            Settings(_env_file=None, dev_otp_preview=True, app_secret="real-secret-123456")
        )
    with pytest.raises(RuntimeError, match="APP_SECRET"):
        validate_startup_config(
            Settings(
                _env_file=None,
                dev_otp_preview=False,
                app_secret="",
                twilio_auth_token="other-secret",
            )
        )
    with pytest.raises(RuntimeError, match="APP_SECRET"):
        resolve_hmac_secret(
            Settings(_env_file=None, app_secret="", twilio_auth_token="other-secret")
        )
    validate_startup_config(
        Settings(_env_file=None, dev_otp_preview=False, app_secret="explicit-32-byte-secret")
    )
    monkeypatch.delenv("VERCEL", raising=False)

    # 2. Password hashing uses >=600,000 PBKDF2-SHA256 iterations and transparently rehashes 100k hashes
    sec_settings = Settings(
        _env_file=None,
        data_dir=tmp_path / "sec_data",
        uploads_dir=tmp_path / "sec_uploads",
        storage_mode="local",
        dev_otp_preview=True,
        max_pdf_size_mb=1,
        max_pdf_pages=2,
        rate_limit_auth_max=10,
        rate_limit_otp_max=10,
        rate_limit_upload_max=2,
        rate_limit_ask_max=2,
        login_max_failures=3,
        login_lockout_seconds=120,
    )
    sec_settings.data_dir.mkdir(parents=True, exist_ok=True)
    sec_settings.uploads_dir.mkdir(parents=True, exist_ok=True)
    sec_store = LocalSQLiteStore(sec_settings)
    hashed = sec_store._hash_password("StrongPass1")
    assert hashed.startswith("pbkdf2_sha256$600000$")

    # Insert a legacy 100k-iteration user directly and confirm transparent upgrade on login
    legacy_salt = b"0123456789abcdef"
    legacy_dk = hashlib.pbkdf2_hmac("sha256", b"LegacyPass1", legacy_salt, 100_000).hex()
    legacy_hash = f"{legacy_salt.hex()}${legacy_dk}"
    with sec_store._connect() as conn:
        conn.execute(
            "INSERT INTO local_users (id, email, phone, password_hash, email_verified, phone_verified, created_at) "
            "VALUES ('u-leg', 'legacy@gmail.com', '+919800000002', ?, 1, 1, '2026-01-01T00:00:00Z')",
            (legacy_hash,),
        )
    sec_store.authenticate_local_user("legacy@gmail.com", "LegacyPass1")
    with sec_store._connect() as conn:
        upgraded = conn.execute(
            "SELECT password_hash FROM local_users WHERE email = 'legacy@gmail.com'"
        ).fetchone()["password_hash"]
    assert upgraded.startswith("pbkdf2_sha256$600000$")

    # Wire client for API security tests
    app = create_app()
    ai_client = GeminiAIClient(sec_settings)
    app.dependency_overrides[get_settings] = lambda: sec_settings
    app.dependency_overrides[get_store] = lambda: sec_store
    app.dependency_overrides[get_ai_client] = lambda: ai_client
    client = TestClient(app)

    # 3. Security headers including strict CSP script-src 'self'
    home_resp = client.get("/")
    assert home_resp.status_code == 200
    assert home_resp.headers.get("x-content-type-options") == "nosniff"
    assert home_resp.headers.get("x-frame-options") == "DENY"
    csp = home_resp.headers.get("content-security-policy", "")
    assert "script-src 'self'" in csp
    assert "'unsafe-inline'" not in csp.split("style-src")[0]
    assert home_resp.headers.get("x-request-id")

    # 4. Server-side Phone OTP attempt limit (max 5), single-use, and OTP rate limit (429 + Retry-After)
    otp_s = client.post(
        "/api/auth/phone-otp/start",
        json={"phone": "+919811223344", "email": "otpuser@gmail.com"},
    )
    assert otp_s.status_code == 200
    tok = otp_s.json()["challenge_token"]
    real_code = otp_s.json()["preview_phone_code"]
    for _ in range(5):
        bad = client.post(
            "/api/auth/phone-otp/verify", json={"challenge_token": tok, "code": "000000"}
        )
        assert bad.status_code == 400
    locked_otp = client.post(
        "/api/auth/phone-otp/verify", json={"challenge_token": tok, "code": real_code}
    )
    assert locked_otp.status_code == 400

    # Single-use confirmation
    otp_s2 = client.post(
        "/api/auth/phone-otp/start",
        json={"phone": "+919811223345", "email": "otpuser@gmail.com"},
    )
    tok2 = otp_s2.json()["challenge_token"]
    code2 = otp_s2.json()["preview_phone_code"]
    assert client.post("/api/auth/phone-otp/verify", json={"challenge_token": tok2, "code": code2}).status_code == 200
    assert client.post("/api/auth/phone-otp/verify", json={"challenge_token": tok2, "code": code2}).status_code == 400

    # 5. HttpOnly session cookies + CSRF enforcement on cookie-based state-changing calls
    cookie_login = client.post(
        "/api/auth/login",
        json={"email": "legacy@gmail.com", "password": "LegacyPass1"},
    )
    assert cookie_login.status_code == 200
    assert "paperlens_session" in cookie_login.cookies
    assert "paperlens_csrf" in cookie_login.cookies
    csrf_val = cookie_login.cookies["paperlens_csrf"]

    # Cookie-only GET works; cookie POST without X-CSRF-Token fails 403; with matching X-CSRF-Token succeeds
    assert client.get("/api/documents").status_code == 200
    no_csrf = client.post("/api/documents/search", json={"query": "test"})
    assert no_csrf.status_code == 403
    with_csrf = client.post(
        "/api/documents/search",
        json={"query": "test"},
        headers={"X-CSRF-Token": csrf_val},
    )
    assert with_csrf.status_code == 200

    # 6. Upload hardening: magic bytes, streaming size cap (413), page count cap (422), filename sanitize
    spoof = client.post(
        "/api/documents/upload",
        headers={"X-CSRF-Token": csrf_val},
        files={"file": ("../../evil<script>.pdf", b"NOT_A_PDF_PAYLOAD", "application/pdf")},
    )
    assert spoof.status_code == 400

    oversized = client.post(
        "/api/documents/upload",
        headers={"X-CSRF-Token": csrf_val},
        files={"file": ("big.pdf", b"%PDF-1.4\n" + (b"A" * (1024 * 1024 + 128)), "application/pdf")},
    )
    assert oversized.status_code == 413

    too_many_pages = _build_minimal_pdf(["Page one text content.", "Page two text.", "Page three text."])
    with sec_store._connect() as conn:
        conn.execute("DELETE FROM rate_limits WHERE bucket_key LIKE 'rl:doc_upload:%'")
    over_pages = client.post(
        "/api/documents/upload",
        headers={"X-CSRF-Token": csrf_val},
        files={"file": ("../dir/3pages?.pdf", too_many_pages, "application/pdf")},
    )
    assert over_pages.status_code == 422

    # Valid upload succeeds and hits upload rate limit on 3rd attempt (limit=2; over_pages counted before rejection)
    good_pdf = _build_minimal_pdf(["First valid page text for security test."])
    # Clear rate limit bucket for upload to assert deterministic boundary 1, 2 -> 429
    with sec_store._connect() as conn:
        conn.execute("DELETE FROM rate_limits WHERE bucket_key LIKE 'rl:doc_upload:%'")
    u1 = client.post(
        "/api/documents/upload",
        headers={"X-CSRF-Token": csrf_val},
        files={"file": ("../../notes?.pdf", good_pdf, "application/pdf")},
    )
    assert u1.status_code == 201, u1.text
    assert u1.json()["filename"] == "notes_.pdf"
    doc_id = u1.json()["id"]
    u2 = client.post(
        "/api/documents/upload",
        headers={"X-CSRF-Token": csrf_val},
        files={"file": ("second.pdf", good_pdf, "application/pdf")},
    )
    assert u2.status_code == 201
    u3 = client.post(
        "/api/documents/upload",
        headers={"X-CSRF-Token": csrf_val},
        files={"file": ("third.pdf", good_pdf, "application/pdf")},
    )
    assert u3.status_code == 429
    assert int(u3.headers.get("retry-after", "0")) >= 1

    # Ask & ask/stream rate limit (limit=2)
    assert client.post(f"/api/documents/{doc_id}/ask", json={"question": "q1"}, headers={"X-CSRF-Token": csrf_val}).status_code == 200
    assert client.post(f"/api/documents/{doc_id}/ask/stream", json={"question": "q2"}, headers={"X-CSRF-Token": csrf_val}).status_code == 200
    ask3 = client.post(f"/api/documents/{doc_id}/ask/stream", json={"question": "q3"}, headers={"X-CSRF-Token": csrf_val})
    assert ask3.status_code == 429
    assert int(ask3.headers.get("retry-after", "0")) >= 1

    # Logout clears cookies and denies subsequent cookie session use
    client.post("/api/auth/logout", headers={"X-CSRF-Token": csrf_val})
    assert client.get("/api/documents").status_code == 401

    # 7. Repeated failed logins trigger temporary lockout (login_max_failures=3)
    for _ in range(2):
        r = client.post("/api/auth/login", json={"email": "legacy@gmail.com", "password": "Wrong123"})
        assert r.status_code == 401
    r3 = client.post("/api/auth/login", json={"email": "legacy@gmail.com", "password": "Wrong123"})
    assert r3.status_code == 429
    assert int(r3.headers.get("retry-after", "0")) >= 1
    r4 = client.post("/api/auth/login", json={"email": "legacy@gmail.com", "password": "LegacyPass1"})
    assert r4.status_code == 429


def test_phase1_circuit_breaker_timeout_retries_and_model_health(tmp_path: Path) -> None:
    """Verify retry backoff, timeouts, circuit breaker transitions, and /health model checks."""
    import asyncio
    from types import SimpleNamespace
    import pytest
    from app.services.llm_client import CircuitOpenError, GeminiAIClient

    async def _run() -> None:
        cfg = Settings(
            _env_file=None,
            data_dir=tmp_path / "cb_data",
            uploads_dir=tmp_path / "cb_uploads",
            storage_mode="local",
            gemini_api_key="test-key-123456",
            gemini_model="gemini-4-hydrogen",
            gemini_fast_model="gemini-3.5-flash-lite",
            gemini_embedding_model="gemini-embedding-001",
            gemini_request_timeout_seconds=0.15,
            gemini_circuit_failure_threshold=2,
            gemini_circuit_cooldown_seconds=1.2,
        )
        client = GeminiAIClient(cfg, retry_base_delay=0.01)

        # 1. Transient 429 triggers exponential retry and succeeds on 3rd attempt
        attempts = {"count": 0}

        def flaky_ok() -> str:
            attempts["count"] += 1
            if attempts["count"] < 3:
                raise RuntimeError("429 resource_exhausted temporary error")
            return "recovered"

        assert await client._with_retry(flaky_ok, max_attempts=3) == "recovered"
        assert attempts["count"] == 3
        assert client.circuit_state["state"] == "closed"

        # 2. Repeated timeouts/failures trip the circuit breaker into open state
        def slow_fn() -> str:
            import time
            time.sleep(0.4)
            return "late"

        with pytest.raises(TimeoutError):
            await client._with_retry(slow_fn, max_attempts=1)
        with pytest.raises(TimeoutError):
            await client._with_retry(slow_fn, max_attempts=1)
        assert client.circuit_state["state"] == "open"

        # While open, calls fail immediately via CircuitOpenError without invoking target fn
        called_while_open = {"n": 0}

        def should_not_run() -> str:
            called_while_open["n"] += 1
            return "nope"

        with pytest.raises(CircuitOpenError):
            await client._with_retry(should_not_run, max_attempts=1)
        assert called_while_open["n"] == 0

        # Wait past cooldown -> half_open probe succeeds and closes circuit
        await asyncio.sleep(1.25)
        assert client.circuit_state["state"] == "half_open"
        assert await client._with_retry(lambda: "ok", max_attempts=1) == "ok"
        assert client.circuit_state["state"] == "closed"

        # 3. Model validation reports invalid model IDs against GenAI SDK
        class FakeModels:
            def get(self, *, model: str):
                if model == "gemini-4-hydrogen":
                    raise RuntimeError("404 NOT_FOUND: unknown model")
                return SimpleNamespace(name=f"models/{model}")

        client._client = SimpleNamespace(models=FakeModels())  # type: ignore[assignment]
        report = await client.validate_models(force=True)
        assert report["checked"] is True
        assert report["valid"] is False
        assert report["status"] == "invalid_models"
        assert any("gemini-4-hydrogen" in issue for issue in report["issues"])
        assert report["models"]["fast_model"]["ok"] is True

    asyncio.run(_run())


def test_phase1_parallel_map_reduce_and_visible_fallback_badges(tmp_path: Path, monkeypatch) -> None:
    """Verify bounded parallel map-reduce (semaphore=4) and visible degraded fallback flags."""
    import asyncio
    from types import SimpleNamespace
    from app.services.summarizer import generate_document_summary

    # 1. Parallel map-reduce finishes batches concurrently while preserving section order
    async def _test_parallel() -> None:
        class ParallelFakeAI:
            settings = Settings(
                _env_file=None,
                data_dir=tmp_path / "mr_data",
                uploads_dir=tmp_path / "mr_uploads",
                storage_mode="local",
                gemini_model="mock-pro",
                gemini_fast_model="mock-flash",
                map_reduce_concurrency=4,
            )
            is_configured = True

            def __init__(self) -> None:
                self.active = 0
                self.max_active = 0

            async def generate_text(self, prompt: str, system_instruction: str, model=None, temperature=0.2):
                self.active += 1
                self.max_active = max(self.max_active, self.active)
                try:
                    await asyncio.sleep(0.04)
                    if "Section Summaries:" in prompt:
                        assert "### Section 1 " in prompt
                        assert "### Section 2 " in prompt
                        assert "### Section 3 " in prompt
                        return "Final merged report [Page 1]", model or "mock-pro"
                    return "Batch note [Page 1]", model or "mock-flash"
                finally:
                    self.active -= 1

        big_chunks = [
            {"page_number": i + 1, "chunk_index": i, "content": f"Chunk {i} " + ("X" * 6000)}
            for i in range(6)
        ]
        ai = ParallelFakeAI()
        res = await generate_document_summary(
            document_id="doc-mr",
            filename="long.pdf",
            chunks=big_chunks,
            existing_summaries={},
            ai_client=ai,  # type: ignore[arg-type]
            mode="executive",
        )
        assert res.strategy == "map_reduce"
        assert res.degraded is False
        assert ai.max_active >= 2 and ai.max_active <= 4

    asyncio.run(_test_parallel())

    # 2. Failed live Gemini call logs & sets degraded=true + reason across summarize/ask/stream/quiz,
    #    and /api/health surfaces model validation status
    client = _create_test_client(tmp_path)

    from app.dependencies import get_ai_client
    from app.services.llm_client import GeminiAIClient

    failing_settings = Settings(
        _env_file=None,
        data_dir=tmp_path / "data",
        uploads_dir=tmp_path / "uploads",
        storage_mode="local",
        dev_otp_preview=True,
        gemini_api_key="live-key-placeholder-for-test",
    )
    failing_ai = GeminiAIClient(failing_settings, retry_base_delay=0.01)

    class BoomModels:
        def embed_content(self, **kwargs):
            raise RuntimeError("Upstream embedding error")

        def get(self, *, model: str):
            return SimpleNamespace(name=f"models/{model}")

    class BoomInteractions:
        def create(self, **kwargs):
            raise RuntimeError("Upstream LLM unavailable")

    failing_ai._client = SimpleNamespace(
        models=BoomModels(),
        interactions=BoomInteractions(),
    )  # type: ignore[assignment]
    client.app.dependency_overrides[get_ai_client] = lambda: failing_ai  # type: ignore[union-attr]

    health = client.get("/api/health?verify=true").json()
    assert health["model_health"]["valid"] is True
    assert health["model_health"]["checked"] is True

    headers = _register_and_login(client, "degraded@gmail.com", "+919811112222")
    pdf_bytes = _build_minimal_pdf(["Degraded mode UI telemetry verification text on transformers."])
    doc_id = client.post(
        "/api/documents/upload",
        headers=headers,
        files={"file": ("degraded.pdf", pdf_bytes, "application/pdf")},
    ).json()["id"]

    sum_res = client.post(f"/api/documents/{doc_id}/summarize", headers=headers, json={"mode": "executive"}).json()
    assert sum_res["degraded"] is True
    assert "fallback model" in sum_res["degraded_reason"].lower()

    ask_res = client.post(f"/api/documents/{doc_id}/ask", headers=headers, json={"question": "What is this about?"}).json()
    assert ask_res["degraded"] is True
    assert "fallback" in ask_res["degraded_reason"].lower()

    stream_text = client.post(
        f"/api/documents/{doc_id}/ask/stream",
        headers=headers,
        json={"question": "Summarize transformer topic"},
    ).text
    assert '"degraded": true' in stream_text.lower()

    quiz_res = client.post(f"/api/documents/{doc_id}/quiz", headers=headers).json()
    assert quiz_res["degraded"] is True
    assert "fallback" in quiz_res["degraded_reason"].lower()

    # UI bundle contains the visible fallback badge label
    js_body = client.get("/static/app.js?v=11").text
    assert "Answered by local fallback model" in js_body


def test_phase1_background_ingest_job_embedding_cache_and_nonblocking_store(tmp_path: Path) -> None:
    """Verify repository split, background PDF ingest + progress polling/SSE, and hash embedding cache."""
    import asyncio
    import httpx
    from app.dependencies import get_ai_client
    from app.services import repositories
    from app.services.llm_client import GeminiAIClient

    # Repository package exports preserved cleanly
    assert hasattr(repositories, "BaseStore")
    assert hasattr(repositories, "SharedUsersRepoMixin")
    assert hasattr(repositories, "SQLiteChunksRepoMixin")

    client = _create_test_client(tmp_path)
    embed_calls = {"count": 0}

    class CountingEmbedAI(GeminiAIClient):
        def __init__(self, settings: Settings) -> None:
            super().__init__(settings)

        @property
        def is_configured(self) -> bool:
            return True

        async def embed_texts_with_status(self, texts, task_type="RETRIEVAL_DOCUMENT"):
            embed_calls["count"] += len(texts)
            vecs = [[0.1] * self.settings.embedding_dimension for _ in texts]
            return vecs, False, ""

    counting_ai = CountingEmbedAI(
        Settings(
            _env_file=None,
            data_dir=tmp_path / "data",
            uploads_dir=tmp_path / "uploads",
            storage_mode="local",
        )
    )
    client.app.dependency_overrides[get_ai_client] = lambda: counting_ai  # type: ignore[union-attr]

    headers = _register_and_login(client, "asyncjob@gmail.com", "+919822223333")
    pdf_bytes = _build_minimal_pdf(["Page one background ingestion chunk.", "Page two cached embeddings test."])

    async def _run_async() -> None:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=client.app),  # type: ignore[arg-type]
            base_url="http://testserver",
        ) as ac:
            # 1. First async upload computes embeddings once and writes file-hash cache
            up1 = await ac.post(
                "/api/documents/upload/async",
                headers=headers,
                files={"file": ("async_first.pdf", pdf_bytes, "application/pdf")},
            )
            assert up1.status_code == 202, up1.text
            job_id_1 = up1.json()["job_id"]

            job1 = None
            for _ in range(60):
                poll = await ac.get(f"/api/documents/jobs/{job_id_1}", headers=headers)
                assert poll.status_code == 200
                job1 = poll.json()
                if job1["status"] in ("completed", "failed"):
                    break
                await asyncio.sleep(0.03)
            assert job1 is not None and job1["status"] == "completed", job1
            assert job1["progress_pct"] == 100
            assert job1["cache_hit"] is False
            assert job1["document"]["filename"] == "async_first.pdf"
            calls_after_first = embed_calls["count"]
            assert calls_after_first >= 2

            # 2. Second upload of identical bytes hits file-hash embedding cache with 0 new embed calls
            up2 = await ac.post(
                "/api/documents/upload/async",
                headers=headers,
                files={"file": ("async_second.pdf", pdf_bytes, "application/pdf")},
            )
            assert up2.status_code == 202
            job_id_2 = up2.json()["job_id"]

            sse_resp = await ac.get(f"/api/documents/jobs/{job_id_2}/stream", headers=headers)
            assert sse_resp.status_code == 200
            assert '"status":"completed"' in sse_resp.text.replace(" ", "")
            assert '"cache_hit":true' in sse_resp.text.replace(" ", "").lower()
            assert embed_calls["count"] == calls_after_first

            # 3. Verify event loop stays responsive while SQLite store queries execute concurrently
            ticks = {"n": 0}

            async def _heartbeat() -> None:
                for _ in range(5):
                    await asyncio.sleep(0.005)
                    ticks["n"] += 1

            doc_id = job1["document"]["id"]
            hb_task = asyncio.create_task(_heartbeat())
            search_res, list_res = await asyncio.gather(
                ac.post("/api/documents/search", headers=headers, json={"query": "cached embeddings"}),
                ac.get(f"/api/documents/{doc_id}/pages", headers=headers),
            )
            await hb_task
            assert search_res.status_code == 200 and len(search_res.json()) >= 1
            assert list_res.status_code == 200
            assert ticks["n"] == 5

    asyncio.run(_run_async())


def test_phase2_rag_quality_rewriting_rerank_mmr_neighbors_citations_and_ocr(tmp_path: Path) -> None:
    """Verify heading chunking, rerank, MMR, query rewriting, neighbors, citation check, threshold, OCR, & tables."""
    import asyncio
    import io
    import pymupdf
    from PIL import Image
    from app.models import PageText
    from app.services.pdf_processor import chunk_pages, extract_pdf_pages
    from app.services.retrieval import apply_mmr_diversity, rerank_sources

    # 1. Heading/section-aware chunking
    sec_pages = [
        PageText(
            page_number=1,
            text=(
                "1. System Architecture\n"
                "PaperLens isolates tenant data strictly by user_id across SQLite and Postgres.\n\n"
                "METHODS\n"
                "We combine dense 768-dim cosine similarity with Okapi BM25 lexical scoring."
            ),
        )
    ]
    sec_chunks = chunk_pages("doc-sec", sec_pages, chunk_size=140, overlap=20)
    headings = [ch.section_heading for ch in sec_chunks]
    assert any("System Architecture" in h for h in headings)
    assert any("Methods" in h for h in headings)

    # 2. Reranking (lexical cross + LLM mock) & MMR diversity
    cands = [
        {
            "id": "dup-1",
            "document_id": "d1",
            "filename": "rag.pdf",
            "page_number": 1,
            "chunk_index": 0,
            "section_heading": "Introduction",
            "content": "Reciprocal Rank Fusion combines multiple retrieval lists evenly.",
            "embedding": [0.9, 0.1, 0.0],
        },
        {
            "id": "dup-2",
            "document_id": "d1",
            "filename": "rag.pdf",
            "page_number": 1,
            "chunk_index": 1,
            "section_heading": "Introduction",
            "content": "Reciprocal Rank Fusion combines multiple retrieval lists evenly in search.",
            "embedding": [0.9, 0.1, 0.0],
        },
        {
            "id": "exact-hit",
            "document_id": "d1",
            "filename": "rag.pdf",
            "page_number": 2,
            "chunk_index": 2,
            "section_heading": "RRF Formula",
            "content": "Using k=60 in Reciprocal Rank Fusion stabilizes outlier ranks at 98.5% recall.",
            "embedding": [0.78, 0.22, 0.0],
        },
        {
            "id": "diverse-hit",
            "document_id": "d1",
            "filename": "rag.pdf",
            "page_number": 3,
            "chunk_index": 3,
            "section_heading": "BM25 Normalization",
            "content": "Okapi BM25 length normalization parameters b=0.75 and k1=1.5 complement dense vectors.",
            "embedding": [0.75, 0.25, 0.0],
        },
    ]
    rr_pool = hybrid_rank_chunks(
        query="Why use k=60 in Reciprocal Rank Fusion and BM25 k1=1.5?",
        query_embedding=[0.88, 0.12, 0.0],
        candidates=cands,
        top_k=4,
        rerank_mode="lexical_cross",
        mmr_enabled=False,
    )
    assert rr_pool[0].rerank_score > 0
    diverse = apply_mmr_diversity(rr_pool, top_k=2, lambda_mult=0.55)
    assert len(diverse) == 2
    assert {s.chunk_id for s in diverse} != {"dup-1", "dup-2"}

    # LLM reranker test with fake fast JSON scorer overriding ranking based on prompt passages
    class MockRerankAI:
        is_configured = True
        settings = Settings(_env_file=None, gemini_fast_model="mock-flash")

        async def generate_text(self, prompt, system_instruction, model=None, temperature=0.0):
            import json
            scores = []
            for idx_str in ("0", "1", "2", "3"):
                # Intentionally boost passage containing "k=60" to verify LLM rerank reorders pool
                score = 0.99 if (f"[{idx_str}]" in prompt and "k=60" in prompt.split(f"[{idx_str}]", 1)[1].splitlines()[0]) else 0.15
                scores.append({"index": int(idx_str), "score": score})
            return json.dumps(scores), "mock-flash"

    llm_rr = asyncio.run(rerank_sources("BM25 parameters", rr_pool, mode="llm", ai_client=MockRerankAI()))
    assert "k=60" in (llm_rr[0].full_text or llm_rr[0].snippet)

    # 3. Table extraction via pdfplumber (rendered as Markdown) + Vision OCR fallback for image PDF
    tbl_doc = pymupdf.open()
    tpage = tbl_doc.new_page()
    tpage.insert_text((60, 50), "Benchmark Metrics Overview")
    # Draw crisp bordered 2x3 table grid for pdfplumber
    for x in (50, 220, 380):
        tpage.draw_line((x, 80), (x, 170))
    for y in (80, 110, 140, 170):
        tpage.draw_line((50, y), (380, y))
    tpage.insert_text((60, 100), "Metric")
    tpage.insert_text((230, 100), "Score")
    tpage.insert_text((60, 130), "Hit@3")
    tpage.insert_text((230, 130), "0.96")
    tpage.insert_text((60, 160), "MRR")
    tpage.insert_text((230, 160), "0.89")
    table_pdf_bytes = tbl_doc.tobytes()
    tbl_doc.close()

    extracted_tbl_pages = extract_pdf_pages(table_pdf_bytes, enable_tables=True)
    assert len(extracted_tbl_pages) == 1
    assert "| Metric | Score |" in extracted_tbl_pages[0].text
    assert "| Hit@3 | 0.96 |" in extracted_tbl_pages[0].text

    # Image-only PDF (zero text stream)
    img_buf = io.BytesIO()
    Image.new("RGB", (300, 120), color=(255, 255, 255)).save(img_buf, format="PNG")
    scan_doc = pymupdf.open()
    spage = scan_doc.new_page()
    spage.insert_image(pymupdf.Rect(20, 20, 280, 110), stream=img_buf.getvalue())
    scanned_pdf_bytes = scan_doc.tobytes()
    scan_doc.close()

    import pytest
    with pytest.raises(ValueError, match="scanned or image-only PDF"):
        extract_pdf_pages(scanned_pdf_bytes, enable_ocr=False)

    # 4. Full pipeline test: OCR upload via Vision fallback + query rewrite + neighbors + citation verification + threshold
    client = _create_test_client(tmp_path)

    class Phase2VisionChatAI(GeminiAIClient):
        def __init__(self, settings: Settings) -> None:
            super().__init__(settings)
            self.captured_prompts: list[str] = []

        @property
        def is_configured(self) -> bool:
            return True

        async def ocr_page_image(self, image_bytes: bytes, mime_type: str = "image/png") -> str:
            return "Scanned invoice #8821 total amount is $4,500 due November 2026."

        async def embed_texts_with_status(self, texts, task_type="RETRIEVAL_DOCUMENT"):
            from app.services.llm_client import _deterministic_fallback_embedding
            return [_deterministic_fallback_embedding(t, self.settings.embedding_dimension) for t in texts], False, ""

        async def generate_text(self, prompt, system_instruction, model=None, temperature=0.2):
            if "Standalone Query:" in prompt:
                return "What are Reciprocal Rank Fusion RRF normalization constants?", "mock-flash"
            if "Rate each passage" in prompt:
                return '[{"index": 0, "score": 0.95}]', "mock-flash"
            self.captured_prompts.append(prompt)
            return (
                "RRF sets k=60 as its damping constant [Page 1]. Fake extra detail [Page 99].",
                "mock-pro",
            )

    p2_ai = Phase2VisionChatAI(
        Settings(
            _env_file=None,
            data_dir=tmp_path / "data",
            uploads_dir=tmp_path / "uploads",
            storage_mode="local",
            gemini_model="mock-pro",
            gemini_fast_model="mock-flash",
            rag_neighbor_window=1,
            rag_min_semantic_score=0.25,
        )
    )
    client.app.dependency_overrides[get_ai_client] = lambda: p2_ai  # type: ignore[union-attr]
    headers = _register_and_login(client, "ragp2@gmail.com", "+919833334444")

    # Upload image-only scanned PDF -> Vision OCR recovers content cleanly!
    scan_up = client.post(
        "/api/documents/upload",
        headers=headers,
        files={"file": ("scanned_receipt.pdf", scanned_pdf_bytes, "application/pdf")},
    )
    assert scan_up.status_code == 201, scan_up.text
    assert scan_up.json()["chunk_count"] >= 1

    # Upload multi-chunk PDF to verify neighbor chunk expansion, query rewriting, threshold, and citation stripping
    long_p1 = ("First block discusses Reciprocal Rank Fusion k=60 in detail. " * 14).strip()
    long_p2 = ("Continuation sentence: k=60 balances tail consensus across hybrid retrievers cleanly. " * 10).strip()
    multi_pdf = _build_minimal_pdf([long_p1 + " " + long_p2, "Second page about completely separate SQLite storage."])
    doc_id = client.post(
        "/api/documents/upload",
        headers=headers,
        files={"file": ("multi.pdf", multi_pdf, "application/pdf")},
    ).json()["id"]

    # Turn 1: Ask about RRF; unsupported [Page 99] must be removed and flagged!
    a1 = client.post(
        f"/api/documents/{doc_id}/ask",
        headers=headers,
        json={"question": "What constant is used in Reciprocal Rank Fusion?", "top_k": 1},
    ).json()
    assert "[Page 1]" in a1["answer"]
    assert "[Page 99]" not in a1["answer"]
    assert 99 in a1["unsupported_citations"]
    # Verify neighbor expansion appended adjacent chunk context into prompt sent to LLM
    assert any("Neighbor context" in p or "Continuation sentence" in p for p in p2_ai.captured_prompts)

    # Turn 2: Conversational follow-up ("Why does it stabilize ranks?") triggers query rewrite!
    a2 = client.post(
        f"/api/documents/{doc_id}/ask",
        headers=headers,
        json={"question": "Why does it help?", "top_k": 2},
    ).json()
    assert a2["standalone_query"] != ""
    assert "reciprocal rank fusion" in a2["standalone_query"].lower()

    # Minimum relevance threshold refuses unrelated topic instead of hallucinating
    unrelated = client.post(
        f"/api/documents/{doc_id}/ask",
        headers=headers,
        json={"question": "What is the orbital period of Neptune around the Sun?"},
    ).json()
    assert "could not find this" in unrelated["answer"].lower()
