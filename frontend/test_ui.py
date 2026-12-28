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
        "monthly_documents": 10,
        "questions_asked": 1,
        "monthly_questions": 30,
        "max_mb": 10,
        "max_pages": 100,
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
        "auth/security-status": {"privacy_prefs": {}, "retention_days": None},
        "auth/me": {
            "id": "u",
            "name": "Example",
            "role": "admin",
            "email": "demo@example.org",
        },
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
        "workspaces": [
            {"id": "w", "accepted": True, "owned": True, "name": "Lab"},
            {
                "id": "p",
                "accepted": False,
                "owned": False,
                "name": "Club",
                "owner": "Jo",
            },
        ],
        "workspaces/w": {
            "owned": True,
            "members": [],
            "documents": [{"id": "1", "filename": "Demo.pdf", "page_count": 1}],
        },
        "workspaces/w/documents/1/pages/1": {"content": "Example page"},
        "chat": [{"id": "c", "title": "Test conversation", "document_id": None}],
        "chat/c": [{"role": "user", "content": "What is this?", "citations": []}],
        "dashboard": {
            "stats": {"documents": 1, "pages": 1, "questions": 1, "storage_bytes": 1024},
            "recent_documents": [
                {
                    "id": "1",
                    "filename": "Demo.pdf",
                    "created_at": "2026-12-01",
                    "status": "ready",
                    "page_count": 1,
                }
            ],
            "favorites": [],
            "continue_reading": [],
            "recent_conversations": [
                {"id": "c", "title": "Test conversation", "document_id": None}
            ],
        },
        "notifications": [],
        "folders?kind=document": [],
        "messages/saved": [],
        "study/overview": {
            "due_flashcards": 0,
            "avg_exam_score": None,
            "streak_days": 0,
            "weak_topics": [],
            "achievements": [],
            "materials": [],
        },
        "study/materials": [],
        "study/exams/attempts": [],
        "study/flashcards?due_only=true": [],
        "study/plans": [],
        "intelligence/formats": {"ocr_languages": ["eng"]},
        "intelligence/evaluation": {
            "latency_p50_ms": 120,
            "latency_p95_ms": 340,
            "feedback": {"positive": 4, "negative": 1, "total": 5},
            "cache": {"hits": 10, "misses": 2, "hit_rate": 0.833, "entries": 12},
            "benchmarks": [{"label": "Historical v1", "recall_at_5": 0.86, "mrr": 0.74}],
        },
        "intelligence/prompts/1": {"prompts": ["Summarize the main argument."]},
        "admin/overview?days=30": {"users": 1, "open_inquiries": 0, "global_monthly_usd": 25.0, "global_monthly_tokens": 10000000, "monthly_estimated_usd": 0.0, "estimated_usd": 0.0},
        "admin/health": {"status": "ok", "runtime_role": {"role": "documind_app", "superuser": False, "bypassrls": False, "owned_tenant_tables": []}},
        "admin/users?details=true&offset=0&q=": {"items": [], "more": False},
        "admin/audit?offset=0": {"items": [], "more": False},
        "summaries/1": {"text": "Summary"},
    }

    def api(method, url, **kwargs):
        response = requests.Response()
        response.status_code = 200
        path = url.split("/api/v1/")[1]
        body = data[path]
        if method == "PATCH" and path == "chat/c":
            body = kwargs["json"]
            data["chat"][0].update(body)
        if method == "DELETE" and path == "chat/c":
            data["chat"] = []
            body = {"ok": True}
        if path == "summaries/1" and kwargs["json"].get("regenerate"):
            body = {"text": "Updated summary"}
        response._content = json.dumps(body).encode()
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
        assert not ui.exception and ui.title[0].value == "Welcome back, Example"
        assert not any("Upload" in str(nav) for nav in ui.get("navigation"))
        assert not any("Developer keys" in str(nav) for nav in ui.get("navigation"))
        ui.switch_page("pages/2_Dashboard.py").run()
        assert not ui.exception and ui.title[0].value == "Document library"
        assert any(widget.label == "Choose a PDF with text or an English scan" for widget in ui.get("file_uploader"))
        for page in [
            "4_Chat",
            "5_Summaries",
            "6_Billing",
            "8_Profile",
            "9_Tools",
            "10_Privacy",
            "11_Workspaces",
            "12_Study",
            "13_Intelligence",
        ]:
            ui.switch_page("pages/" + page + ".py").run()
            assert not ui.exception, page
            if page == "11_Workspaces":
                assert any(t.value == "Example page" for t in ui.text)
                assert any(b.label == "Decline" for b in ui.button)
                data["workspaces/w"]["owned"] = False
                data["workspaces"][0].update(owned=False, owner="Jo")
                ui.run()
                assert not ui.exception
                assert not any(
                    b.label in {"Invite reader", "Stop sharing this PDF"}
                    for b in ui.button
                )
            if page == "4_Chat":
                next(
                    v for v in ui.selectbox if v.label.startswith("Question language")
                ).set_value("Spanish").run()
                assert not ui.exception and any(
                    t.label.startswith("English search") for t in ui.text_input
                )
                next(v for v in ui.selectbox if v.label == "Conversation").set_value(
                    "c"
                ).run()
                assert not ui.exception
                next(
                    t for t in ui.text_input if t.label == "Conversation title"
                ).set_value(" Revised ")
                next(b for b in ui.button if b.label == "Save title").click().run()
                assert not ui.exception and data["chat"][0]["title"] == "Revised"
                next(
                    v for v in ui.checkbox if v.label.startswith("Permanently delete")
                ).check().run()
                next(
                    b for b in ui.button if b.label == "Delete conversation"
                ).click().run()
                assert not ui.exception and data["chat"] == []
            if page == "5_Summaries":
                next(b for b in ui.button if b.label == "Get summary").click().run()
                next(
                    b for b in ui.button if b.label == "Regenerate summary"
                ).click().run()
                assert any(t.value == "Updated summary" for t in ui.text)
                assert not ui.exception


        ui.switch_page("app.py").run()
        ui.button(key="mode_switch").click().run()
        assert ui.session_state["admin_mode"]
        # AppTest does not navigate after st.switch_page. Chrome tests the redirect.
        ui.switch_page("pages/7_Admin.py").run()
        assert not ui.exception and ui.title[0].value == "Admin dashboard"
        ui.switch_page("app.py").run()
        ui.button(key="mode_switch").click().run()
        assert not ui.session_state["admin_mode"]


def test_upload_parts():
    from utils.api_client import upload_pdf

    data = b"%PDF-" + bytes(3 * 1024**2)
    step = 3 * 1024**2
    with patch("utils.api_client.st"), patch("utils.api_client.api") as send:
        send.side_effect = [
            {"id": "u", "ticket": "test", "part_size": step},
            {"received": step},
            {"received": len(data)},
            {"id": "pdf"},
        ]
        assert upload_pdf("demo.pdf", data) == {"id": "pdf"}
        first, second = send.call_args_list[1:3]
        assert first.args == ("POST", "documents/uploads/u/0")
        assert second.args == ("POST", f"documents/uploads/u/{step}")
        assert second.kwargs["headers"] == {"X-Upload-Ticket": "test"}
        assert first.kwargs["data"] + second.kwargs["data"] == data
        assert send.call_args.args == ("POST", "documents/uploads/u")
