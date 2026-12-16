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

    # Unauthenticated account delete must be rejected
    assert client.delete("/api/auth/account").status_code == 401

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
    assert "boom" in err_resp.json()["detail"]


def test_bind_simple_sql_escaping_and_validation() -> None:
    """Verify SimpleQuery parameter binding blocks SQL injection and preserves literals."""
    import pytest
    from app.services.store import _bind_simple_sql, _sql_literal

    # Injections, quotes, NUL bytes, %s, $$ inside parameter values remain safely quoted data
    sql = (
        "SELECT '%s' AS lit, %s AS q, %s AS flag, %s AS n, %s AS f, %s AS nil, %s AS raw "
        "-- keep %s in comment"
    )
    bound = _bind_simple_sql(
        sql,
        ("x' OR '1'='1; %s $$\x00", True, 42, 3.5, None, b"\xde\xad\xbe\xef"),
    )
    assert "SELECT '%s' AS lit" in bound
    assert "'x'' OR ''1''=''1; %s $$'" in bound
    assert "TRUE AS flag" in bound
    assert "42 AS n" in bound
    assert "3.5 AS f" in bound
    assert "NULL AS nil" in bound
    assert "decode('deadbeef', 'hex') AS raw" in bound
    assert bound.endswith("-- keep %s in comment")

    with pytest.raises(ValueError):
        _sql_literal(float("nan"))
    with pytest.raises(ValueError):
        _bind_simple_sql("SELECT %s, %s", ("only_one",))
    with pytest.raises(ValueError):
        _bind_simple_sql("SELECT %s", ("one", "extra"))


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
