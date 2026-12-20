"""Streamlit rendering test with stubbed REST responses. No external accounts created."""

import json
from pathlib import Path
from unittest.mock import patch

import requests
from streamlit.testing.v1 import AppTest


def test_navigation() -> None:
    plan = {
        "name": "Free",
        "period_end": "2027-01-01",
        "documents_processed": 1,
        "monthly_documents": 3,
        "questions_asked": 1,
        "monthly_questions": 30,
        "max_mb": 10,
        "max_pages": 20,
        "pages_processed": 1,
        "tokens_used": 26,
        "active": True,
    }
    data = {
        "auth/signup": {"access_token": "stub", "refresh_token": "stub"},
        "auth/me": {"name": "Example", "role": "admin", "email": "demo@example.org"},
        "usage": {"usage": plan, "plans": [plan], "subscription": {}},
        "documents": [
            {
                "id": "1",
                "filename": "Demo.pdf",
                "created_at": "2026-12-01",
                "status": "ready",
                "error": None,
                "page_count": 1,
            }
        ],
        "chat": [],
        "admin": {"users": 1},
        "summaries/1": {"text": "Summary"},
    }

    def api(method, url, **kwargs):
        response = requests.Response()
        response.status_code = 200
        response._content = json.dumps(data[url.split("/api/v1/")[1]]).encode()
        return response

    with patch("requests.request", api):
        ui = AppTest.from_file(str(Path(__file__).parent / "app.py")).run()
        assert not ui.exception
        ui.segmented_control[0].set_value("Create account").run()
        for field, value in zip(
            ui.text_input, ["Example", "demo@example.org", "test-only-password"]
        ):
            field.set_value(value)
        ui.button[0].click().run()
        assert "tokens" in ui.session_state
        ui.switch_page("app.py").run()
        assert not ui.exception and ui.title[0].value == "Document library"
        for page in [
            "3_Upload",
            "4_Chat",
            "5_Summaries",
            "6_Billing",
            "7_Admin",
            "8_Profile",
        ]:
            ui.switch_page("pages/" + page + ".py").run()
            assert not ui.exception, page
            if page == "5_Summaries":
                next(b for b in ui.button if b.label == "Get summary").click().run()
                assert not ui.exception
