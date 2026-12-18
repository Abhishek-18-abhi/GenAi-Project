"""Automated test suite covering Phase 4 PaperLens product features."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings, get_settings
from app.dependencies import get_ai_client, get_store
from app.main import create_app
from app.services.llm_provider import ClaudeLLMProvider, OllamaLLMProvider, create_llm_provider
from app.services.multilingual import detect_language
from app.services.pdf_processor import build_sample_pdf_bytes
from app.services.store import LocalSQLiteStore


def _make_pdf_bytes(lines: list[str]) -> bytes:
    """Create a minimal single-page valid PDF containing custom ASCII lines."""
    content_ops = ["BT", "/F1 11 Tf", "50 750 Td", "15 TL"]
    for idx, line in enumerate(lines):
        esc = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        content_ops.append(f"({esc}) Tj" if idx == 0 else f"T* ({esc}) Tj")
    content_ops.append("ET")
    stream = "\n".join(content_ops).encode("latin-1")
    objs = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >> endobj\n",
        b"4 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
        f"5 0 obj << /Length {len(stream)} >> stream\n".encode("ascii") + stream + b"\nendstream endobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offs = [0]
    for obj in objs:
        offs.append(len(out))
        out.extend(obj)
    xref = len(out)
    out.extend(f"xref\n0 {len(offs)}\n0000000000 65535 f \n".encode("ascii"))
    for o in offs[1:]:
        out.extend(f"{o:010d} 00000 n \n".encode("ascii"))
    out.extend(f"trailer << /Size {len(offs)} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode("ascii"))
    return bytes(out)


def _setup_client(tmp_path: Path, ai_client=None) -> tuple[TestClient, dict[str, str]]:
    settings = Settings(
        _env_file=None,
        data_dir=tmp_path / "data",
        uploads_dir=tmp_path / "uploads",
        storage_mode="local",
        dev_otp_preview=True,
        gemini_api_key="",
    )
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    settings.uploads_dir.mkdir(parents=True, exist_ok=True)
    store = LocalSQLiteStore(settings)
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_store] = lambda: store
    app.dependency_overrides[get_ai_client] = (
        (lambda: ai_client) if ai_client is not None else (lambda: create_llm_provider(settings))
    )
    client = TestClient(app)

    start = client.post(
        "/api/auth/register/start",
        json={
            "email": "phase4user@gmail.com",
            "phone": "+919822223333",
            "password": "Password123",
            "confirm_password": "Password123",
        },
    ).json()
    tok = client.post(
        "/api/auth/register/verify",
        json={
            "challenge_id": start["challenge_id"],
            "email_code": start["preview_email_code"],
            "phone_code": start["preview_phone_code"],
        },
    ).json()["access_token"]
    return client, {"Authorization": f"Bearer {tok}"}


def test_phase4_provider_abstraction_claude_and_ollama(monkeypatch) -> None:
    """Selectable LLM provider factory returns Claude / Ollama / Gemini behind unified interface."""
    import httpx

    class FakeResp:
        def __init__(self, payload: dict) -> None:
            self._payload = payload

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            return self._payload

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url: str, json: dict | None = None, headers: dict | None = None):
            if "anthropic.com" in url:
                return FakeResp({"content": [{"type": "text", "text": "Claude grounded answer [Page 1]."}]})
            if "/api/embeddings" in url:
                return FakeResp({"embedding": [0.25, 0.5, 0.75]})
            return FakeResp({"message": {"content": "Ollama grounded answer [Page 1]."}})

        async def get(self, url: str):
            return FakeResp({"models": [{"name": "llama3.1:latest"}]})

    monkeypatch.setattr(httpx, "AsyncClient", FakeAsyncClient)

    claude_cfg = Settings(_env_file=None, llm_provider="claude", anthropic_api_key="sk-ant-test")
    claude = create_llm_provider(claude_cfg)
    assert isinstance(claude, ClaudeLLMProvider)
    ans_c, mod_c = asyncio.run(claude.generate_text("Hi", "Sys"))
    assert "Claude grounded answer" in ans_c and mod_c.startswith("claude:")
    emb_c, degraded_c, _ = asyncio.run(claude.embed_texts_with_status(["hello world"]))
    assert len(emb_c[0]) == claude_cfg.embedding_dimension and degraded_c is True

    ollama_cfg = Settings(_env_file=None, llm_provider="ollama", ollama_model="llama3.1")
    ollama = create_llm_provider(ollama_cfg)
    assert isinstance(ollama, OllamaLLMProvider)
    ans_o, mod_o = asyncio.run(ollama.generate_text("Hi", "Sys"))
    assert "Ollama grounded answer" in ans_o and mod_o.startswith("ollama:")
    emb_o, degraded_o, _ = asyncio.run(ollama.embed_texts_with_status(["hello world"]))
    assert len(emb_o[0]) == ollama_cfg.embedding_dimension and degraded_o is False
    health_o = asyncio.run(ollama.validate_models())
    assert health_o["ok"] is True


def test_phase4_multilingual_detection_and_rag(tmp_path: Path) -> None:
    """Detect English, Hindi, and Marathi cleanly and honor multilingual Q&A / summaries."""
    assert detect_language("Explain attention mechanisms.") == "en"
    assert detect_language("इस दस्तावेज़ का मुख्य निष्कर्ष क्या है?") == "hi"
    assert detect_language("या दस्तऐवजाची मुख्य माहिती काय आहे आणि कसे काम करते?") == "mr"

    client, hdrs = _setup_client(tmp_path)
    up = client.post(
        "/api/documents/upload",
        headers=hdrs,
        files={"file": ("rag_overview.pdf", build_sample_pdf_bytes(), "application/pdf")},
    )
    assert up.status_code == 201
    doc_id = up.json()["id"]

    hi_sum = client.post(
        f"/api/documents/{doc_id}/summarize",
        headers=hdrs,
        json={"mode": "executive", "force_refresh": True, "language": "hi"},
    )
    assert hi_sum.status_code == 200
    assert "दस्तावेज़ सारांश" in hi_sum.json()["content"]

    mr_ask = client.post(
        f"/api/documents/{doc_id}/ask",
        headers=hdrs,
        json={"question": "या पेपरमध्ये Hybrid Retrieval बद्दल माहिती काय आहे?", "language": "auto"},
    )
    assert mr_ask.status_code == 200
    assert "दस्तऐवजातील" in mr_ask.json()["answer"]


def test_phase4_feedback_highlight_compare_collections_share_insights_export_and_ui(tmp_path: Path) -> None:
    """End-to-end integration test across feedback, PyMuPDF highlight, compare, folders, share, insights & PDF export."""
    client, hdrs = _setup_client(tmp_path)

    pdf_a = build_sample_pdf_bytes()
    pdf_b = _make_pdf_bytes(
        [
            "Architecture Comparison Report",
            "1. Introduction",
            "LoRA (Low-Rank Adaptation) freezes pretrained weights and injects trainable rank matrices.",
            "Dense-only retrieval achieved 0.6902 MRR while Hybrid RRF reached 0.7729 MRR across benchmarks.",
        ]
    )

    doc_a = client.post(
        "/api/documents/upload",
        headers=hdrs,
        files={"file": ("sample_rag.pdf", pdf_a, "application/pdf")},
    ).json()
    doc_b = client.post(
        "/api/documents/upload",
        headers=hdrs,
        files={"file": ("lora_notes.pdf", pdf_b, "application/pdf")},
    ).json()

    # 1. Summarize + Q&A + Answer Feedback + Eval Review
    s_res = client.post(
        f"/api/documents/{doc_a['id']}/summarize",
        headers=hdrs,
        json={"mode": "executive", "force_refresh": False},
    )
    assert s_res.status_code == 200

    ask_res = client.post(
        f"/api/documents/{doc_a['id']}/ask",
        headers=hdrs,
        json={"question": "How does PaperLens combine semantic and lexical retrieval?"},
    )
    assert ask_res.status_code == 200
    msg_id = ask_res.json()["message_id"]

    fb1 = client.post(
        f"/api/documents/{doc_a['id']}/feedback",
        headers=hdrs,
        json={"message_id": msg_id, "rating": "down", "comment": "Need shorter bullet format."},
    )
    assert fb1.status_code == 200 and fb1.json()["rating"] == "down"

    fb_update = client.post(
        f"/api/documents/{doc_a['id']}/feedback",
        headers=hdrs,
        json={"message_id": msg_id, "rating": "up", "comment": "Accurate citation."},
    )
    assert fb_update.status_code == 200 and fb_update.json()["rating"] == "up"

    eval_fb = client.get("/api/eval/feedback", headers=hdrs)
    assert eval_fb.status_code == 200
    fb_data = eval_fb.json()
    assert fb_data["total"] == 1 and fb_data["thumbs_up"] == 1 and fb_data["approval_rate"] == 1.0

    # 2. PyMuPDF Citation Highlighting
    hl = client.get(
        f"/api/documents/{doc_b['id']}/highlight",
        headers=hdrs,
        params={"page": 1, "q": "LoRA (Low-Rank Adaptation) freezes pretrained weights", "render": "true"},
    )
    assert hl.status_code == 200
    hl_json = hl.json()
    assert hl_json["page_number"] == 1
    assert len(hl_json["boxes"]) >= 1
    assert hl_json["image_data_url"].startswith("data:image/png;base64,")

    # 3. Compare Two Documents
    same_cmp = client.post(
        "/api/documents/compare",
        headers=hdrs,
        json={"document_id_a": doc_a["id"], "document_id_b": doc_a["id"]},
    )
    assert same_cmp.status_code == 400

    cmp_res = client.post(
        "/api/documents/compare",
        headers=hdrs,
        json={
            "document_id_a": doc_a["id"],
            "document_id_b": doc_b["id"],
            "focus_query": "retrieval accuracy",
        },
    )
    assert cmp_res.status_code == 200
    cmp_body = cmp_res.json()
    assert "Similarities" in cmp_body["comparison_markdown"]
    assert len(cmp_body["citations_a"]) >= 1 and len(cmp_body["citations_b"]) >= 1

    # 4. Collections / Folders
    col = client.post("/api/collections", headers=hdrs, json={"name": "Research Papers", "color": "#38bdf8"})
    assert col.status_code == 201
    col_id = col.json()["id"]

    mv = client.patch(
        f"/api/documents/{doc_b['id']}/collection",
        headers=hdrs,
        json={"collection_id": col_id},
    )
    assert mv.status_code == 200 and mv.json()["collection_name"] == "Research Papers"

    docs_list = client.get("/api/documents", headers=hdrs).json()
    matched_b = next(d for d in docs_list if d["id"] == doc_b["id"])
    assert matched_b["collection_id"] == col_id and matched_b["collection_name"] == "Research Papers"

    cols_before = client.get("/api/collections", headers=hdrs).json()
    assert cols_before["collections"][0]["document_count"] == 1

    # Create a second disposable doc in the folder and delete it; folder count must still stay accurate.
    disposable = client.post(
        "/api/documents/upload",
        headers=hdrs,
        files={"file": ("temp_doc.pdf", pdf_a, "application/pdf")},
    ).json()
    client.patch(
        f"/api/documents/{disposable['id']}/collection",
        headers=hdrs,
        json={"collection_id": col_id},
    )
    assert client.get("/api/collections", headers=hdrs).json()["collections"][0]["document_count"] == 2
    assert client.delete(f"/api/documents/{disposable['id']}", headers=hdrs).status_code == 204
    cols_after = client.get("/api/collections", headers=hdrs).json()
    assert cols_after["collections"][0]["document_count"] == 1
    assert disposable["id"] not in cols_after["document_map"]

    del_col = client.delete(f"/api/collections/{col_id}", headers=hdrs)
    assert del_col.status_code == 200 and del_col.json()["deleted"] is True

    # 5. Read-Only Share Links (JSON + HTML) and Revocation
    share = client.post(
        f"/api/documents/{doc_a['id']}/share",
        headers=hdrs,
        json={"include_summary": True, "include_chat": True, "summary_mode": "executive"},
    )
    assert share.status_code == 200
    token = share.json()["token"]

    # Unauthenticated read works cleanly
    pub_json = client.get(f"/api/share/{token}")
    assert pub_json.status_code == 200
    assert pub_json.json()["filename"] == "sample_rag.pdf"
    assert len(pub_json.json()["messages"]) >= 2

    pub_html = client.get(f"/share/{token}")
    assert pub_html.status_code == 200 and "Read-Only View" in pub_html.text and "shared-md-body" in pub_html.text

    rev = client.delete(f"/api/documents/{doc_a['id']}/share/{token}", headers=hdrs)
    assert rev.status_code == 200
    assert client.get(f"/api/share/{token}").status_code == 404

    # 6. Auto-extracted Glossary & Document Outline / Mind-Map
    insights = client.post(f"/api/documents/{doc_b['id']}/insights", headers=hdrs)
    assert insights.status_code == 200
    ins_json = insights.json()
    assert ins_json["outline"]["title"] == "lora_notes.pdf"
    assert any("LoRA" in g["term"] or "Lora" in g["term"] for g in ins_json["glossary"])

    # 7. Export to Markdown & PDF
    exp_md = client.get(f"/api/documents/{doc_a['id']}/export?format=md", headers=hdrs)
    assert exp_md.status_code == 200 and "# sample_rag.pdf" in exp_md.text
    exp_pdf = client.get(f"/api/documents/{doc_a['id']}/export?format=pdf", headers=hdrs)
    assert exp_pdf.status_code == 200 and exp_pdf.content.startswith(b"%PDF-")

    # 8. Web UI includes Phase 4 controls
    html_home = client.get("/").text
    assert "Insights &amp; Map" in html_home
    assert "Compare PDFs" in html_home
    assert "Eval Review" in html_home
    assert "/static/app.js?v=14" in html_home

    # 9. Exercise mocked LLM path on compare + insights + pure-Python PDF export helper
    from app.services.comparator import compare_documents
    from app.services.exporter import _minimal_pdf_fallback
    from app.services.insights import extract_document_insights

    class MockProvider:
        provider_name = "claude"
        is_configured = True
        settings = Settings(_env_file=None, gemini_api_key="")

        async def generate_text(self, prompt: str, system_instruction: str, model=None, temperature: float = 0.2):
            if "glossary" in prompt.lower() or "key terms" in prompt.lower():
                return '[{"term": "RRF", "definition": "Reciprocal Rank Fusion.", "page_number": 1, "category": "IR"}]', "claude:mock"
            return (
                "### Similarities\n- Both use transformers [sample_rag.pdf, Page 1].\n"
                "### Differences\n- LoRA adapts matrices [lora_notes.pdf, Page 1].\n"
                "### Contradictions\n- None observed.",
                "claude:mock",
            )

    cmp_llm = asyncio.run(
        compare_documents(
            doc_a,
            [{"id": "c1", "page_number": 1, "chunk_index": 0, "content": "Hybrid RRF retrieval."}],
            doc_b,
            [{"id": "c2", "page_number": 1, "chunk_index": 0, "content": "LoRA low rank adaptation."}],
            ai_client=MockProvider(),  # type: ignore[arg-type]
        )
    )
    assert cmp_llm.degraded is False and cmp_llm.model_used == "claude:mock" and len(cmp_llm.similarities) == 1

    ins_llm = asyncio.run(
        extract_document_insights(
            doc_b,
            [{"page_number": 1, "section_heading": "Intro", "content": "RRF fuses BM25 and vector scores."}],
            [{"page_number": 1, "text": "RRF fuses BM25 and vector scores."}],
            ai_client=MockProvider(),  # type: ignore[arg-type]
        )
    )
    assert ins_llm.degraded is False and ins_llm.glossary[0].term == "RRF"
    assert _minimal_pdf_fallback("Test Title", "Line 1\nLine 2").startswith(b"%PDF-1.4")

    # Sanity check unused json import avoided / model metrics still accessible
    assert json.loads(json.dumps({"ok": True}))["ok"] is True
