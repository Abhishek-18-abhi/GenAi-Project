"""Contact and private inquiry inbox through the Streamlit API client."""

import json
from pathlib import Path
from unittest.mock import patch

import requests
from streamlit.testing.v1 import AppTest


def test_team_contact_and_private_inbox() -> None:
    plans = [{"name": "Team", "active": False}]
    usage = {"name": "Free", "period_end": "2027-01-01", "documents_processed": 0,
             "monthly_documents": 10, "questions_asked": 0, "monthly_questions": 30,
             "tokens_used": 0, "pages_processed": 0, "monthly_tokens": 100,
             "stored_mb": 100, "summaries_daily": 5, "monthly_cents": 100}
    inquiry = {"id": "123", "email": "demo@example.org", "organization": "**Org**",
               "team_size": 7, "message": "<script>literal</script>",
               "created_at": "2027-01-01", "handled": False}
    calls = []
    fail = [True]

    def request(method, url, **kwargs):
        path = url.split("/api/v1/")[1]
        calls.append((method, path, kwargs))
        status = 200
        if path == "usage":
            body = {"usage": usage, "plans": plans, "subscription": {}, "billing_enabled": False,
                    "activity": {"storage_bytes": 0, "budget_tokens": 0,
                                 "budget_micros": 0, "summaries_today": 0}, "history": []}
        elif path == "billing/receipts?offset=0":
            body = {"items": [], "more": False}
        elif path == "contact":
            if fail[0]:
                status, body = 503, {"detail": "Please retry"}
                fail[0] = False
            else:
                body = {"ok": True}
        elif path in {"admin", "admin/overview?days=30"}:
            body = {"users": 1, "open_inquiries": 1}
        elif path == "admin/health":
            body = {
                "status": "ok",
                "runtime_role": {
                    "role": "documind_app",
                    "superuser": False,
                    "bypassrls": False,
                    "owned_tenant_tables": [],
                },
            }
        elif path == "admin/users?details=true&offset=0&q=":
            body = {"items": [], "more": False}
        elif path == "admin/costs?offset=0":
            body = {"items": [], "more": False}
        elif path == "admin/audit?offset=0":
            body = {"items": [], "more": False}
        elif path == "admin/inquiries?offset=0&status=open":
            body = {"items": [inquiry], "more": True}
        elif path == "admin/inquiries?offset=20&status=open":
            body = {"items": [], "more": False}
        elif path == "admin/inquiries/123":
            inquiry.update(kwargs["json"])
            body = {"ok": True}
        else:
            raise AssertionError(path)
        response = requests.Response()
        response.status_code = status
        response._content = json.dumps(body).encode()
        return response

    def button(ui, label):
        return next(b for b in ui.button if b.label == label)

    pages = Path(__file__).parent / "pages"
    with patch("requests.request", request):
        ui = AppTest.from_file(str(pages / "6_Billing.py"))
        ui.session_state["tokens"] = {"access_token": "signed-in", "refresh_token": "refresh"}
        ui.run()
        assert any(s.value == "Business" for s in ui.subheader)
        button(ui, "Choose Business").click().run()
        button(ui, "Contact our team").click().run()
        assert any(s.value == "Request Business plan access" for s in ui.subheader)
        ui.text_input[0].set_value("  Org  ")
        ui.number_input[0].set_value(7)
        ui.text_area[0].set_value(" short ")
        button(ui, "Send request").click().run()
        assert ui.error and not any(path == "contact" for _, path, _ in calls)
        ui.text_area[0].set_value("  A longer message  ")
        button(ui, "Send request").click().run()
        assert ui.error and not ui.exception
        button(ui, "Send request").click().run()
        assert ui.success and not ui.exception
        contact = [(m, kw) for m, p, kw in calls if p == "contact"]
        assert len(contact) == 2
        assert contact[-1][0] == "POST"
        assert contact[-1][1]["json"] == {"organization": "Org", "team_size": 7, "message": "A longer message"}
        assert contact[-1][1]["headers"]["Authorization"] == "Bearer signed-in"
        button(ui, "Back to plans").click().run()
        assert button(ui, "Choose Business")

        admin = AppTest.from_file(str(pages / "7_Admin.py"))
        admin.session_state["me"] = {"role": "admin"}
        admin.session_state["tokens"] = {"access_token": "admin", "refresh_token": "refresh"}
        admin.run()
        assert any(item.value == "Team Plan Inquiries (1 open)" for item in admin.subheader)
        button(admin, "Open inquiry inbox").click().run()
        assert any(t.value == "Reply email: demo@example.org" for t in admin.text)
        assert any(t.value == "<script>literal</script>" for t in admin.text)
        assert any(t.value == "Organization: **Org**" for t in admin.text)
        mask_box = next(item for item in admin.checkbox if item.key == "admin_mask_emails")
        mask_box.check().run()
        assert any(t.value == "Reply email: d***@example.org" for t in admin.text)
        mask_box = next(item for item in admin.checkbox if item.key == "admin_mask_emails")
        mask_box.uncheck().run()
        button(admin, "Mark handled").click().run()
        assert inquiry["handled"] and button(admin, "Mark open")
        button(admin, "Next inquiries").click().run()
        assert any(c.value == "No inquiries match this filter." for c in admin.caption)
        button(admin, "Previous inquiries").click().run()
        button(admin, "Mark open").click().run()
        assert not inquiry["handled"] and not admin.exception
        assert not any("billing/checkout" in path for _, path, _ in calls)
