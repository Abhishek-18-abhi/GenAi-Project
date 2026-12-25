"""Focused billing selection and Test Mode checkout checks."""

import json
from pathlib import Path
from unittest.mock import patch

import requests
from streamlit.testing.v1 import AppTest


def _button(ui, label: str):
    return next(item for item in ui.button if item.label == label)


def _outcome_messages(ui) -> list[str]:
    return [item.value for item in (*ui.success, *ui.error, *ui.info)]


def test_pro_and_business_test_mode_checkout_are_local() -> None:
    usage = {
        "name": "Free", "period_end": "2027-01-01", "documents_processed": 0,
        "monthly_documents": 10, "questions_asked": 0, "monthly_questions": 30,
        "pages_processed": 0, "tokens_used": 0, "monthly_tokens": 1000,
        "stored_mb": 100, "summaries_daily": 5, "monthly_cents": 100,
    }
    plans = [
        {"name": "Free", "active": True, "monthly_documents": 10, "max_pages": 100,
         "max_mb": 10, "monthly_questions": 30},
        {"name": "Pro", "active": True, "monthly_documents": 100, "max_pages": 300,
         "max_mb": 50, "monthly_questions": 0},
        {"name": "Team", "active": False, "monthly_documents": 1000, "max_pages": 0,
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
        assert any(item.value == "₹2,499 / month" for item in ui.caption)
        assert any(item.value == "Business" for item in ui.subheader)
        assert any(item.value == "₹20,000 / month" for item in ui.caption)
        assert any(item.value == "1,000 PDFs / month · Unlimited pages" for item in ui.markdown)
        assert not any("TEST MODE" in item.value for item in ui.warning)
        assert not any("Test Mode" in item.value for item in ui.info)

        for key, label, amount in (
            ("choose_pro", "Pro", "₹2,499"),
            ("contact_team", "Business", "₹20,000"),
        ):
            ui.button(key=key).click().run()
            assert any(item.value == f"{label} checkout · TEST MODE" for item in ui.subheader)
            assert any("TEST MODE" in item.value for item in ui.warning)
            assert not ui.text_input
            assert not ui.text_area
            method_radio = next(r for r in ui.radio if r.key == "test_pay_method")
            assert any("not a real payment QR" in item.value for item in ui.info)
            method_radio.set_value("Demo UPI").run()
            assert any("demo-sandbox@documind.test" in item.value for item in ui.info)
            method_radio.set_value("Demo Card").run()
            assert any("Demo Visa •••• 4242" in item.value for item in ui.info)
            assert not ui.text_input

            for outcome in ("success", "failure", "cancellation"):
                _button(ui, f"Simulate {outcome}").click().run()
                messages = _outcome_messages(ui)
                assert any(
                    "Payment Mode is currently in Test Mode" in msg
                    and f"Simulated {outcome}" in msg
                    and amount in msg
                    and f"Plan: {label}" in msg
                    and "no payment gateway was contacted" in msg
                    and "remains unchanged" in msg
                    for msg in messages
                )
                assert not any(
                    path in {"billing/checkout", "billing/cancel"}
                    for _, path in requests_seen
                )
            _button(ui, "Back to plans").click().run()
            assert not any("TEST MODE" in item.value for item in ui.warning)

        data["usage"]["subscription"] = {"provider": "complimentary", "status": "active"}
        data["usage"]["usage"]["name"] = "Pro"
        ui.run()
        assert any("complimentary Pro access" in item.value for item in ui.info)
        assert not any(item.label == "Confirm cancellation" for item in ui.button)
        assert not any(item.key == "choose_pro" for item in ui.button)
        assert not ui.exception
