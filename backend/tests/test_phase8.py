"""Offline unit tests for Phase 8 parsers, intelligence engine, cache, migration 020, and routes."""

from __future__ import annotations

import ast
import io
import zipfile
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import pytest
from app.main import app
from app.services import format_parser, intelligence, query_cache

MIGRATION_020 = (
    Path(__file__).parents[1]
    / "alembic"
    / "versions"
    / "020_phase8_intelligence.py"
)


def _build_zip(entries: dict[str, bytes | str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in entries.items():
            raw = content.encode("utf-8") if isinstance(content, str) else content
            zf.writestr(name, raw)
    return buf.getvalue()


def _make_docx(paragraphs: list[str]) -> bytes:
    body = "".join(
        f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs
    )
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body}</w:body></w:document>"
    )
    return _build_zip({"word/document.xml": xml})


def _make_pptx(slides: dict[int, list[str]]) -> bytes:
    entries: dict[str, str] = {}
    for num, lines in slides.items():
        paras = "".join(
            f"<a:p><a:r><a:t>{line}</a:t></a:r></a:p>" for line in lines
        )
        entries[f"ppt/slides/slide{num}.xml"] = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
            'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
            f"<p:cSld><p:spTree><p:sp><p:txBody>{paras}</p:txBody></p:sp></p:spTree></p:cSld>"
            "</p:sld>"
        )
    return _build_zip(entries)


def _make_xlsx() -> bytes:
    shared = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        "<si><t>Metric</t></si>"
        "<si><t>Value</t></si>"
        "<si><t>Revenue</t></si>"
        "<si><t>Latency</t></si>"
        "</sst>"
    )
    sheet1 = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        "<sheetData>"
        '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c></row>'
        '<row r="2"><c r="A2" t="s"><v>2</v></c><c r="B2"><v>42000</v></c></row>'
        '<row r="3"><c r="A3" t="s"><v>3</v></c><c r="B3" t="inlineStr"><is><t>12ms</t></is></c></row>'
        "</sheetData></worksheet>"
    )
    return _build_zip(
        {
            "xl/sharedStrings.xml": shared,
            "xl/worksheets/sheet1.xml": sheet1,
        }
    )


# ---------------------------------------------------------------------------
# Multi-format parser & security tests
# ---------------------------------------------------------------------------


def test_parse_docx_extracts_paragraphs() -> None:
    data = _make_docx(["Title: Q4 Summary", "Budget: $120,000"])
    fmt, pages = format_parser.dispatch_format("report.docx", data)
    assert fmt == "docx"
    assert len(pages) == 1
    assert "Q4 Summary" in pages[0]["content"]
    assert "Budget: $120,000" in pages[0]["content"]


def test_parse_pptx_sorts_slides_numerically() -> None:
    data = _make_pptx(
        {
            10: ["Slide ten finale"],
            2: ["Slide two agenda"],
            1: ["Slide one intro"],
        }
    )
    fmt, pages = format_parser.dispatch_format("deck.pptx", data)
    assert fmt == "pptx"
    assert [p["page_number"] for p in pages] == [1, 2, 10]
    assert "Slide one intro" in pages[0]["content"]
    assert "Slide ten finale" in pages[2]["content"]


def test_parse_txt_and_md_and_latin1_fallback() -> None:
    txt_bytes = ("Paragraph one.\n\n" + ("A" * 4500)).encode("utf-8")
    fmt, pages = format_parser.dispatch_format("notes.txt", txt_bytes)
    assert fmt == "txt"
    assert len(pages) >= 2
    assert pages[0]["page_number"] == 1

    md_bytes = "# Heading\n\nCafé résumé summary.".encode("latin-1")
    fmt2, pages2 = format_parser.dispatch_format("readme.md", md_bytes)
    assert fmt2 == "md"
    assert "Café résumé" in pages2[0]["content"]


def test_parse_csv_header_aligned_style() -> None:
    raw = b"Item,Cost,Owner\nRouter,$250,Ops\nSwitch,$500,Net\n"
    fmt, pages = format_parser.dispatch_format("inventory.csv", raw)
    assert fmt == "csv"
    assert "Item | Cost | Owner :: Router | $250 | Ops" in pages[0]["content"]
    assert "Item | Cost | Owner :: Switch | $500 | Net" in pages[0]["content"]


def test_parse_xlsx_shared_strings_and_inline() -> None:
    data = _make_xlsx()
    fmt, pages = format_parser.dispatch_format("metrics.xlsx", data)
    assert fmt == "xlsx"
    assert len(pages) == 1
    assert "Metric | Value :: Revenue | 42000" in pages[0]["content"]
    assert "Metric | Value :: Latency | 12ms" in pages[0]["content"]


def test_zip_path_traversal_and_bomb_rejected() -> None:
    traversal = _build_zip({"../evil.xml": "<x/>"})
    with pytest.raises(ValueError, match="traversal"):
        format_parser._safe_zip_members(traversal)

    # Too many entries
    many = _build_zip({f"f{i}.txt": "x" for i in range(10)})
    with pytest.raises(ValueError, match="maximum entry count"):
        format_parser._safe_zip_members(many, max_files=5)

    # High compression ratio (zip bomb)
    bomb = _build_zip({"word/document.xml": "A" * (600 * 1024)})
    with pytest.raises(ValueError, match="ratio|size"):
        format_parser._safe_zip_members(bomb)


def test_xxe_doctype_and_entity_rejected() -> None:
    evil_entity = (
        '<?xml version="1.0"?>'
        '<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
        "<w:document>&xxe;</w:document>"
    )
    evil_zip = _build_zip({"word/document.xml": evil_entity})
    with pytest.raises(ValueError, match="DOCTYPE|ENTITY"):
        format_parser.parse_docx(evil_zip)


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://example.com/page",
        "ftp://example.com/file",
        "https://user:pass@example.com/secret",
        "https://localhost/admin",
        "https://service.internal/metrics",
        "https://127.0.0.1/status",
        "https://10.0.0.1/config",
        "https://192.168.1.5/router",
        "https://169.254.169.254/latest/meta-data/",
        "https://[::1]/loopback",
    ],
)
def test_validate_safe_url_blocks_ssrf(bad_url: str) -> None:
    with pytest.raises(ValueError):
        format_parser.validate_safe_url(bad_url)


def test_validate_safe_url_blocks_private_dns_resolution() -> None:
    fake_info = [(2, 1, 6, "", ("10.20.30.40", 443))]
    with patch("socket.getaddrinfo", return_value=fake_info):
        with pytest.raises(ValueError, match="private|loopback|reserved"):
            format_parser.validate_safe_url("https://rebind.example.com/doc")


def test_validate_safe_url_allows_public_https() -> None:
    fake_info = [(2, 1, 6, "", ("93.184.216.34", 443))]
    with patch("socket.getaddrinfo", return_value=fake_info):
        normalized, ips = format_parser.validate_safe_url("https://example.com/guide#frag")
    assert normalized == "https://example.com/guide"
    assert ips == ["93.184.216.34"]


def test_parse_url_html_strips_scripts_and_styles() -> None:
    html = (
        "<html><head><style>body{color:red}</style>"
        "<script>alert('xss')</script></head>"
        "<body><h1>Welcome</h1><noscript>Enable JS</noscript>"
        "<p>DocuMind extracts safe text only.</p></body></html>"
    )
    pages = format_parser.parse_url_html(html)
    text = pages[0]["content"]
    assert "Welcome" in text
    assert "DocuMind extracts safe text only." in text
    assert "alert" not in text
    assert "color:red" not in text
    assert "Enable JS" not in text


def test_parse_image_ocr_rejects_bad_magic_bytes() -> None:
    with pytest.raises(ValueError, match="Invalid PNG"):
        format_parser.parse_image_ocr(b"not a png", "png")
    with pytest.raises(ValueError, match="Invalid JPEG"):
        format_parser.parse_image_ocr(b"not a jpg", "jpg")


# ---------------------------------------------------------------------------
# Intelligence engine tests
# ---------------------------------------------------------------------------


DOC_A = {
    "document_id": "doc-a",
    "filename": "policy_v1.pdf",
    "pages": [
        {
            "page_number": 1,
            "content": (
                "Effective Date: 2026-01-15\n"
                "Budget: $50,000\n"
                "Support Email: team@documind.example\n"
                "Project Code: DM-2026\n"
                "Alice Morgan leads the platform review team.\n"
                "Entropy is defined as the measure of disorder in a system.\n"
                "Energy equation: E = mc^2"
            ),
        }
    ],
}

DOC_B = {
    "document_id": "doc-b",
    "filename": "policy_v2.pdf",
    "pages": [
        {
            "page_number": 1,
            "content": (
                "Effective Date: 2026-01-15\n"
                "Budget: $75,000\n"
                "Support Email: team@documind.example\n"
                "Retention Window: 90 days"
            ),
        }
    ],
}


def test_evidence_status_honest_states() -> None:
    assert intelligence.evidence_status([], "Some answer text.") == "unsupported"
    assert (
        intelligence.evidence_status([{"page": 1}], "Not found in this document.")
        == "partial"
    )
    assert (
        intelligence.evidence_status(
            [{"page": 1}], "The budget listed on page 1 is $50,000."
        )
        == "unsupported"
    )
    ref = [{"number": 1, "snippet": "The budget for 2025 was $50,000."}]
    assert intelligence.evidence_status(ref, "The budget for 2025 was $50,000. [1]") == "supported"
    assert intelligence.evidence_status(ref, "The budget for 2024 was $50,000. [1]") == "unsupported"
    assert intelligence.evidence_status(ref, "The budget for 2025 was $50,000. [2]") == "unsupported"
    assert intelligence.evidence_status(ref, "Budget was $50,000 for 2025. [1]") == "partial"


def test_compare_prose_with_shared_subjects() -> None:
    docs = [
        dict(document_id=city, filename=city, pages=[dict(
            page_number=2,
            content=f"The Orchid office moved to {city} in 2025. The revenue target was {amount} million dollars.",
        )])
        for city, amount in [("Jaipur", 5), ("Surat", 6)]
    ]
    conflicts = intelligence.detect_conflicts(docs)["conflicts"]
    assert len(conflicts) == 2
    assert {item["value"] for item in conflicts[0]["values"]} == {"Jaipur", "Surat"}
    assert all(item["page_number"] == 2 for item in conflicts[0]["values"])
    docs[1]["pages"][0]["content"] = "The Orchid office moved to Surat in 2026."
    assert not intelligence.detect_conflicts(docs)["conflicts"]


def test_language_dispatch(monkeypatch):
    monkeypatch.setattr(format_parser, "ocr_languages", lambda: ["eng"])
    with pytest.raises(ValueError, match="installed"):
        format_parser.dispatch_format("a.png", b"\x89PNG\r\n\x1a\n", "eng+hin")
    monkeypatch.setattr(format_parser, "parse_image_ocr", lambda data, ext, language: [language])
    assert format_parser.dispatch_format("b.jpg", b"", "eng+hin") == ("jpg", ["eng+hin"])


def test_extract_entities_includes_equations_and_definitions() -> None:
    ent = intelligence.extract_entities(DOC_A["pages"])
    assert any("2026-01-15" in x["value"] for x in ent["dates"])
    assert any("$50,000" in x["value"] for x in ent["figures"])
    assert any("team@documind.example" in x["value"] for x in ent["emails"])
    assert any("DM-2026" in x["value"] for x in ent["codes"])
    assert any("Alice Morgan" in x["value"] for x in ent["entities"])
    assert any(d["term"].lower() == "entropy" for d in ent["definitions"])
    assert any("E = mc^2" in e["expression"] for e in ent["equations"])


def test_compare_matrix_and_detect_conflicts() -> None:
    matrix = intelligence.compare_matrix([DOC_A, DOC_B])
    by_field = {row["field"]: row for row in matrix["fields"]}
    assert by_field["Budget"]["status"] == "differs"
    assert by_field["Effective Date"]["status"] == "matches"
    assert by_field["Retention Window"]["status"] == "unique"
    assert matrix["summary"]["differing_fields"] == 1

    conflicts = intelligence.detect_conflicts([DOC_A, DOC_B])
    assert conflicts["summary"]["conflict_count"] == 1
    assert conflicts["conflicts"][0]["field"] == "Budget"
    assert conflicts["summary"]["agreement_count"] >= 1


def test_version_diff_and_cross_summary_and_prompts() -> None:
    diff = intelligence.version_diff(DOC_A["pages"], DOC_B["pages"])
    assert diff["added_count"] >= 1
    assert diff["removed_count"] >= 1
    assert 0.0 < diff["change_ratio"] <= 1.0
    assert any("Budget: $75,000" in a["line"] for a in diff["added"])

    summary = intelligence.cross_summary([DOC_A, DOC_B])
    assert summary["documents_count"] == 2
    assert summary["summary_points"]
    assert any(
        "[policy_v1.pdf:p1]" in c["tag"]
        for pt in summary["summary_points"]
        for c in pt["citations"]
    )

    prompts = intelligence.suggest_prompts(DOC_A["pages"], "policy_v1.pdf")
    assert len(prompts) >= 3
    assert any("Budget" in p or "Effective Date" in p for p in prompts)


# ---------------------------------------------------------------------------
# Query cache tests
# ---------------------------------------------------------------------------


def test_query_cache_tenant_isolation_and_invalidation() -> None:
    cache = query_cache.UserScopedLRUCache(max_size=2, ttl_seconds=60)
    u1, u2 = uuid4(), uuid4()

    cache.set(u1, "search", "  Hello World  ", {"answer": "one"}, version_token="v1")
    assert cache.get(u1, "search", "hello world", version_token="v1") == {"answer": "one"}
    # Strictly isolated per user_id
    assert cache.get(u2, "search", "hello world", version_token="v1") is None
    # Strictly version-bound
    assert cache.get(u1, "search", "hello world", version_token="v2") is None

    # LRU eviction at max_size=2
    cache.set(u2, "search", "q2", {"answer": "two"})
    cache.set(u2, "search", "q3", {"answer": "three"})
    assert cache.get(u1, "search", "hello world", version_token="v1") is None

    # User invalidation
    removed = cache.invalidate_user(u2)
    assert removed == 2
    assert cache.stats()["size"] == 0


# ---------------------------------------------------------------------------
# Migration 020 & route registration tests
# ---------------------------------------------------------------------------


def test_migration_020_structure_and_rls() -> None:
    source = MIGRATION_020.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(MIGRATION_020))
    func_names = {
        node.name for node in tree.body if isinstance(node, ast.FunctionDef)
    }
    assert {"upgrade", "downgrade"} <= func_names
    assert 'revision = "020"' in source
    assert 'down_revision = "019"' in source
    assert "source_format text NOT NULL DEFAULT 'pdf'" in source
    assert "content_version integer NOT NULL DEFAULT 1" in source
    assert "CREATE TABLE public.intelligence_cache" in source
    assert "ENABLE ROW LEVEL SECURITY" in source
    assert "FORCE ROW LEVEL SECURITY" in source
    assert "public.dm_uid()" in source
    assert "REVOKE ALL ON public.intelligence_cache FROM PUBLIC" in source
    assert "NO FORCE ROW LEVEL SECURITY" in source
    assert "DISABLE ROW LEVEL SECURITY" in source
    assert "documind_app" in source and "documind_web" in source


def test_phase8_routes_registered() -> None:
    schema = app.openapi()
    routes = {
        (method.upper(), path)
        for path, ops in schema["paths"].items()
        for method in ops
        if method.lower() in {"get", "post", "put", "patch", "delete"}
    }
    expected = {
        ("GET", "/api/v1/intelligence/formats"),
        ("POST", "/api/v1/intelligence/import-format"),
        ("POST", "/api/v1/intelligence/import-url"),
        ("POST", "/api/v1/intelligence/entities"),
        ("POST", "/api/v1/intelligence/compare-matrix"),
        ("POST", "/api/v1/intelligence/version-diff"),
        ("POST", "/api/v1/intelligence/conflicts"),
        ("POST", "/api/v1/intelligence/cross-summary"),
        ("GET", "/api/v1/intelligence/prompts/{document_id}"),
        ("GET", "/api/v1/intelligence/evaluation"),
    }
    missing = expected - routes
    assert not missing, f"Missing Phase 8 routes: {sorted(missing)}"


def test_ambiguous_label_does_not_imply_a_contradiction():
    docs = [
        {"document_id": "a", "filename": "a.txt", "source_format": "txt",
         "pages": [{"page_number": 1, "content": "Price: 100\nPrice: 200\nOwner: Kim"}]},
        {"document_id": "b", "filename": "b.txt", "source_format": "txt",
         "pages": [{"page_number": 1, "content": "Price: 300\nOwner: Kim"}]},
    ]
    result = intelligence.detect_conflicts(docs)
    assert result["conflicts"] == []
    assert result["agreements"][0]["citations"][0]["source_format"] == "txt"
