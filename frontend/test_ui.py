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
        "monthly_tokens": 100000,
        "stored_mb": 100,
        "summaries_daily": 5,
        "monthly_cents": 100,
        "active": True,
    }
    data = {
        "auth/signup": {"access_token": "stub", "refresh_token": "stub"},
        "auth/me": {"name": "Example", "role": "admin", "email": "demo@example.org"},
        "usage": {
            "usage": plan,
            "plans": [plan],
            "subscription": {},
            "billing_enabled": False,
            "activity": {
                "storage_bytes": 1024,
                "budget_tokens": 26,
                "budget_micros": 0,
                "summaries_today": 1,
            },
            "history": [{"period_start": "2026-12-01", "tokens_used": 26}],
        },
        "admin/costs?offset=0": {
            "items": [{"email": "demo@example.org", "estimated_usd": 0}],
            "more": False,
        },
        "billing/receipts?offset=0": {
            "items": [
                {
                    "id": "receipt",
                    "date": "2026-12-01",
                    "amount": "INR 99.00",
                    "text": "Test payment",
                }
            ],
            "more": False,
        },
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
        ui = AppTest.from_file(
            str(Path(__file__).parent / "app.py"), default_timeout=45
        ).run()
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
            "9_Tools",
            "10_Privacy",
        ]:
            ui.switch_page("pages/" + page + ".py").run()
            assert not ui.exception, page
            if page == "5_Summaries":
                next(b for b in ui.button if b.label == "Get summary").click().run()
                assert not ui.exception
