"""Phase 8 Streamlit Intelligence Hub regression tests with stubbed REST responses."""

import json
from pathlib import Path
from unittest.mock import patch

import requests
from streamlit.testing.v1 import AppTest

INTEL_PAGE = Path(__file__).parent / "pages" / "13_Intelligence.py"


def _resp(body, status: int = 200) -> requests.Response:
    response = requests.Response()
    response.status_code = status
    response._content = json.dumps(body).encode()
    return response


def _run_intel(send):
    with patch("requests.request", send):
        ui = AppTest.from_file(str(INTEL_PAGE), default_timeout=45)
        ui.session_state["tokens"] = {"access_token": "tok", "refresh_token": "ref"}
        ui.session_state["me"] = {
            "id": "u1",
            "name": "Asha",
            "email": "asha@example.org",
            "role": "user",
        }
        return ui.run()


def _base_docs():
    return [
        {"id": "d1", "filename": "Report_v1.pdf", "page_count": 12, "status": "ready"},
        {"id": "d2", "filename": "Report_v2.pdf", "page_count": 15, "status": "ready"},
    ]


def test_import_formats_and_url() -> None:
    calls = []

    def send(method, url, **kwargs):
        path = url.split("/api/v1/", 1)[1]
        calls.append((method, path, kwargs.get("json")))
        if path == "documents":
            return _resp(_base_docs())
        if path == "intelligence/import-url" and method == "POST":
            return _resp({"title": "Research Notes", "format": "html", "status": "ready", "chunks": 6})
        return _resp({"detail": "Not found"}, 404)

    with patch("requests.request", send):
        ui = AppTest.from_file(str(INTEL_PAGE), default_timeout=45)
        ui.session_state["tokens"] = {"access_token": "tok", "refresh_token": "ref"}
        ui.run()
        assert not ui.exception
        assert ui.title[0].value == "Intelligence"
        assert any("DOCX" in md.value and "XLSX" in md.value for md in ui.markdown)
        assert any("Audio transcription" in info.value for info in ui.info)

        # Reject non-HTTPS URLs
        ui.text_input(key="intel_import_url").set_value("http://insecure.example.org/doc")
        ui.button(key="intel_import_url_btn").click().run()
        assert any("https://" in w.value for w in ui.warning)

        # Accept HTTPS URLs
        ui.text_input(key="intel_import_url").set_value("https://example.org/research-notes")
        ui.button(key="intel_import_url_btn").click().run()
        assert not ui.exception
        assert ("POST", "intelligence/import-url", {"url": "https://example.org/research-notes"}) in calls
        assert any("Research Notes" in s.value for s in ui.success)


def test_entities_equations_and_prompts() -> None:
    calls = []

    def send(method, url, **kwargs):
        path = url.split("/api/v1/", 1)[1]
        calls.append((method, path, kwargs.get("json")))
        if path == "documents":
            return _resp(_base_docs())
        if path == "intelligence/prompts/d1":
            return _resp({"prompts": ["What are the key assumptions in Report v1?"]})
        if path == "intelligence/entities" and method == "POST":
            return _resp(
                {
                    "entities": {"organizations": ["Acme Corp"], "metrics": ["EBITDA"]},
                    "equations": [{"latex": "E = mc^2", "page": 3, "context": "Energy relation"}],
                }
            )
        return _resp({"detail": "Not found"}, 404)

    with patch("requests.request", send):
        ui = AppTest.from_file(str(INTEL_PAGE), default_timeout=45)
        ui.session_state["tokens"] = {"access_token": "tok", "refresh_token": "ref"}
        ui.run()
        assert not ui.exception
        assert any("What are the key assumptions in Report v1?" in md.value for md in ui.markdown)

        ui.button(key="intel_ent_btn").click().run()
        assert not ui.exception
        assert ("POST", "intelligence/entities", {"document_id": "d1"}) in calls
        assert any("Acme Corp" in md.value for md in ui.markdown)
        assert any("EBITDA" in md.value for md in ui.markdown)


def test_compare_matrix_conflicts_and_cross_summary() -> None:
    calls = []

    def send(method, url, **kwargs):
        path = url.split("/api/v1/", 1)[1]
        calls.append((method, path, kwargs.get("json")))
        if path == "documents":
            return _resp(_base_docs())
        if path == "intelligence/compare-matrix" and method == "POST":
            return _resp({"rows": [{"aspect": "Revenue", "Report_v1.pdf": "$10M", "Report_v2.pdf": "$12M"}]})
        if path == "intelligence/conflicts" and method == "POST":
            return _resp(
                {
                    "conflicts": [
                        {
                            "topic": "Growth forecast",
                            "severity": "high",
                            "explanation": "Reports project different FY27 growth rates.",
                            "positions": [
                                {"document": "Report_v1.pdf", "statement": "15% YoY"},
                                {"document": "Report_v2.pdf", "statement": "22% YoY"},
                            ],
                        }
                    ]
                }
            )
        if path == "intelligence/cross-summary" and method == "POST":
            return _resp(
                {
                    "summary": "Both reports cover FY27 targets with revised guidance.",
                    "agreements": ["Core market remains North America."],
                    "differences": ["Revenue forecast increased by $2M."],
                }
            )
        return _resp({"detail": "Not found"}, 404)

    with patch("requests.request", send):
        ui = AppTest.from_file(str(INTEL_PAGE), default_timeout=45)
        ui.session_state["tokens"] = {"access_token": "tok", "refresh_token": "ref"}
        ui.run()

        ui.text_input(key="intel_cmp_topic").set_value("revenue")
        ui.button(key="intel_matrix_btn").click().run()
        ui.button(key="intel_conflicts_btn").click().run()
        ui.button(key="intel_cross_btn").click().run()
        assert not ui.exception
        expected_body = {"document_ids": ["d1", "d2"], "topic": "revenue"}
        assert ("POST", "intelligence/compare-matrix", expected_body) in calls
        assert ("POST", "intelligence/conflicts", expected_body) in calls
        assert ("POST", "intelligence/cross-summary", expected_body) in calls
        assert any("Growth forecast" in md.value for md in ui.markdown)
        assert any("revised guidance" in md.value for md in ui.markdown)


def test_version_diff() -> None:
    calls = []

    def send(method, url, **kwargs):
        path = url.split("/api/v1/", 1)[1]
        calls.append((method, path, kwargs.get("json")))
        if path == "documents":
            return _resp(_base_docs())
        if path == "intelligence/version-diff" and method == "POST":
            return _resp(
                {
                    "added": ["New ESG section"],
                    "removed": ["Legacy appendix"],
                    "changed": ["Updated margin table"],
                    "summary": "Report v2 adds ESG disclosures and updates financials.",
                }
            )
        return _resp({"detail": "Not found"}, 404)

    with patch("requests.request", send):
        ui = AppTest.from_file(str(INTEL_PAGE), default_timeout=45)
        ui.session_state["tokens"] = {"access_token": "tok", "refresh_token": "ref"}
        ui.run()

        ui.button(key="intel_diff_btn").click().run()
        assert not ui.exception
        assert ("POST", "intelligence/version-diff", {"left_id": "d1", "right_id": "d2"}) in calls
        metrics = {m.label: m.value for m in ui.metric}
        assert metrics["Added"] == "1"
        assert metrics["Removed"] == "1"
        assert metrics["Changed"] == "1"
        assert any("ESG disclosures" in md.value for md in ui.markdown)


def test_evaluation_and_404_fallback() -> None:
    def send(method, url, **kwargs):
        path = url.split("/api/v1/", 1)[1]
        if path == "documents":
            return _resp(_base_docs())
        if path == "intelligence/evaluation":
            return _resp(
                {
                    "latency_p50_ms": 145,
                    "latency_p95_ms": 420,
                    "feedback": {"positive": 18, "negative": 3, "total": 21},
                    "cache": {"hits": 40, "misses": 10, "hit_rate": 0.8, "entries": 50},
                    "benchmarks": [
                        {"label": "Historical v1", "recall_at_5": 0.88, "mrr": 0.76}
                    ],
                }
            )
        return _resp({"detail": "Not found"}, 404)

    ui = _run_intel(send)
    assert not ui.exception
    metrics = {m.label: m.value for m in ui.metric}
    assert metrics["Latency p50"] == "145 ms"
    assert metrics["Latency p95"] == "420 ms"
    assert metrics["Positive feedback"] == "18"
    assert metrics["Negative feedback"] == "3"
    assert metrics["Cache hit rate"] == "80.0%"
    assert any("Historical benchmark snapshot" in md.value for md in ui.markdown)

    # Graceful fallback when Phase 8 endpoints return 404
    def send_404(method, url, **kwargs):
        path = url.split("/api/v1/", 1)[1]
        if path == "documents":
            return _resp(_base_docs())
        return _resp({"detail": "Not found"}, 404)

    ui404 = _run_intel(send_404)
    assert not ui404.exception
    assert any("not available yet" in info.value for info in ui404.info)
