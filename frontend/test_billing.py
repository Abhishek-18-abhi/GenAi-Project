"""Focused billing selection and browser-only simulator checks."""

import json
from pathlib import Path
from unittest.mock import patch

import requests
from streamlit.testing.v1 import AppTest


def test_pro_selection_and_simulator_are_local() -> None:
    usage = {
        "name": "Free", "period_end": "2027-01-01", "documents_processed": 0,
        "monthly_documents": 10, "questions_asked": 0, "monthly_questions": 30,
        "pages_processed": 0, "tokens_used": 0, "monthly_tokens": 1000,
        "stored_mb": 100, "summaries_daily": 5, "monthly_cents": 100,
    }
    plans = [
        {"name": "Free", "active": True, "monthly_documents": 10, "max_pages": 100,
         "max_mb": 10, "monthly_questions": 30},
        {"name": "Pro", "active": True, "monthly_documents": 30, "max_pages": 100,
         "max_mb": 50, "monthly_questions": 300},
        {"name": "Team", "active": False, "monthly_documents": 0, "max_pages": 0,
         "max_mb": 0, "monthly_questions": 0},
    ]
    data = {
        "usage": {"usage": usage, "plans": plans, "subscription": {},
                  "billing_enabled": False, "activity": {"storage_bytes": 0,
                  "budget_tokens": 0, "budget_micros": 0, "summaries_today": 0},
                  "history": []},
        "billing/receipts?offset=0": {"items": [], "more": False},
    }
    requests_seen = []

    def api(method, url, **kwargs):
        path = url.split("/api/v1/")[1]
        requests_seen.append((method, path))
        response = requests.Response()
        response.status_code = 200
        response._content = json.dumps(data[path]).encode()
        return response

    with patch("requests.request", api):
        ui = AppTest.from_file(
            str(Path(__file__).parent / "pages" / "6_Billing.py"),
            default_timeout=45,
        ).run()
        assert not ui.exception
        assert any("Current plan" in item.value for item in ui.caption)
        assert any(item.value == "10 PDFs / month" for item in ui.markdown)
        assert any(item.value == "100 pages · 10 MB each" for item in ui.markdown)
        assert not any("Paid upgrades" in item.value for item in ui.info)
        for outcome in ("success", "failure", "cancellation"):
            ui.button(key="choose_pro").click().run()
            assert any(item.value == "Paid upgrades are currently unavailable." for item in ui.info)
            assert any("Selected plan" in item.value for item in ui.markdown)
            next(button for button in ui.button if button.label == "Simulate " + outcome).click().run()
            assert any("Simulated " + outcome in item.value for item in ui.info)
            assert not any(path in {"billing/checkout", "billing/cancel"} for _, path in requests_seen)
            next(button for button in ui.button if button.label == "Back to plans").click().run()
            assert not any("Paid upgrades" in item.value for item in ui.info)
        data["usage"]["subscription"] = {"provider": "complimentary", "status": "active"}
        data["usage"]["usage"]["name"] = "Pro"
        ui.run()
        assert any("complimentary Pro access" in item.value for item in ui.info)
        assert not any(item.label == "Confirm cancellation" for item in ui.button)
        assert not any(item.key == "choose_pro" for item in ui.button)
        assert not ui.exception
