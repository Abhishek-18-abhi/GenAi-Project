import json
from pathlib import Path

import requests
from streamlit.testing.v1 import AppTest


def test_library_recovery_paging_and_cache_invalidation(monkeypatch):
    plan = {
        "name": "Free",
        "max_mb": 10,
        "max_pages": 100,
        "documents_processed": 1,
        "monthly_documents": 10,
        "pages_processed": 1,
        "questions_asked": 0,
    }
    files = [
        {
            "id": str(i),
            "filename": f"PDF {i:02}.pdf",
            "page_count": 1,
            "created_at": "2026-12-01",
            "managed": True,
            "processed": 1,
            "status": "ready",
            "error": None,
        }
        for i in range(21)
    ]
    files[-1].update(
        status="failed",
        processed=0,
        error="Indexing service unavailable. Retry this PDF in a moment.",
    )
    calls = []

    def send(method, url, **kwargs):
        path = url.split("/api/v1/", 1)[1]
        calls.append((method, path))
        response = requests.Response()
        response.status_code = 200
        if path == "usage":
            body = {"usage": plan}
        elif path == "folders?kind=document":
            body = []
        elif path == "documents":
            if calls.count(("GET", "documents")) == 1:
                raise requests.ConnectionError()
            body = files
        else:
            assert (method, path) == ("POST", "documents/20/retry")
            files[-1].update(status="pending", error=None)
            body = {"status": "pending"}
        response._content = json.dumps(body).encode()
        return response

    monkeypatch.setattr(requests, "request", send)
    ui = AppTest.from_file(str(Path(__file__).parent / "pages/2_Dashboard.py"))
    ui.session_state.tokens = {"access_token": "test-session"}

    def button(label):
        return next(b for b in ui.button if b.label == label)

    ui.run()
    assert not ui.exception and any("unavailable" in e.value for e in ui.error)
    button("Retry loading library").click().run()
    assert len(ui.text) == 20 and not ui.error
    button("Show more documents").click().run()
    assert len(ui.text) == 21 and "Indexing service unavailable" in ui.error[0].value
    next(v for v in ui.text_input if v.label == "Search library").set_value("PDF 20").run()
    assert [t.value for t in ui.text] == ["PDF 20.pdf"]
    assert calls.count(("GET", "documents")) == 2
    button("Retry").click().run()
    assert not ui.exception and not ui.error
    assert calls.count(("GET", "documents")) == 3
    assert ("POST", "documents/20/retry") in calls
    assert button("Cancel")
