"""Phase 9 Streamlit Collaboration & Admin regression tests with stubbed REST responses."""

import json
from pathlib import Path
from unittest.mock import patch

import requests
from streamlit.testing.v1 import AppTest

PAGES = Path(__file__).parent / "pages"
WORKSPACES_PAGE = PAGES / "11_Workspaces.py"
ADMIN_PAGE = PAGES / "7_Admin.py"


def _resp(body, status: int = 200) -> requests.Response:
    response = requests.Response()
    response.status_code = status
    response._content = json.dumps(body).encode()
    return response


def _btn(ui, label: str):
    return next(b for b in ui.button if b.label == label)


def test_workspace_roles_comments_activity_and_branding() -> None:
    calls = []
    space = {
        "owned": True,
        "department": "Engineering",
        "brand_name": "Acme Docs",
        "brand_color": "#2563eb",
        "members": [
            {
                "user_id": "m1",
                "email": "editor@example.org",
                "accepted": True,
                "role": "editor",
            }
        ],
        "documents": [
            {
                "id": "d1",
                "filename": "Spec.pdf",
                "page_count": 3,
                "approval_status": "pending",
            }
        ],
    }
    comments = [
        {
            "id": "cm1",
            "author": "owner@example.org",
            "content": "Please review section 2.",
            "created_at": "2026-12-26T08:00:00Z",
        }
    ]
    activity = [
        {
            "id": "ev1",
            "action": "document.shared",
            "actor": "owner@example.org",
            "summary": "Shared Spec.pdf",
            "created_at": "2026-12-26T07:30:00Z",
        }
    ]

    def send(method, url, **kwargs):
        path = url.split("/api/v1/", 1)[1]
        calls.append((method, path, kwargs.get("json")))
        if path == "workspaces":
            return _resp([{"id": "w1", "name": "Core", "accepted": True, "owned": True}])
        if path == "workspaces/w1" and method == "GET":
            return _resp(space)
        if path == "documents":
            return _resp([])
        if path == "workspaces/w1/documents/d1/pages/1":
            return _resp({"content": "Page one content"})
        if path == "workspaces/w1/members/m1/role" and method == "PATCH":
            space["members"][0]["role"] = kwargs["json"]["role"]
            return _resp({"ok": True})
        if path == "workspaces/w1/documents/d1/approval" and method == "PATCH":
            space["documents"][0]["approval_status"] = kwargs["json"]["status"]
            return _resp({"ok": True})
        if path == "workspaces/w1/comments" and method == "GET":
            return _resp({"items": comments})
        if path == "workspaces/w1/comments" and method == "POST":
            comments.append(
                {
                    "id": "cm2",
                    "author": "owner@example.org",
                    "content": kwargs["json"]["body"],
                    "created_at": "2026-12-26T09:00:00Z",
                }
            )
            return _resp({"ok": True})
        if path == "workspaces/w1/activity" and method == "GET":
            return _resp({"items": activity})
        if path == "workspaces/w1/settings" and method == "PATCH":
            space.update(kwargs["json"])
            return _resp({"ok": True})
        return _resp({"detail": "Not found"}, 404)

    with patch("requests.request", send):
        ui = AppTest.from_file(str(WORKSPACES_PAGE), default_timeout=45)
        ui.session_state["tokens"] = {"access_token": "tok", "refresh_token": "ref"}
        ui.session_state["me"] = {"id": "u1", "email": "owner@example.org", "role": "user"}
        ui.run()
        assert not ui.exception
        assert any("editor@example.org · Reader · Editor" == t.value for t in ui.text)
        assert any("Acme Docs · Engineering" == c.value for c in ui.caption)

        # Update member role
        ui.selectbox(key="ws_role_w1_m1").set_value("admin")
        ui.button(key="ws_save_role_w1_m1").click().run()
        assert ("PATCH", "workspaces/w1/members/m1/role", {"role": "admin"}) in calls
        assert any("editor@example.org · Reader · Admin" == t.value for t in ui.text)

        # Update document approval status
        ui.selectbox(key="ws_approval_w1_d1").set_value("approved")
        ui.button(key="ws_save_approval_w1_d1").click().run()
        assert ("PATCH", "workspaces/w1/documents/d1/approval", {"status": "approved"}) in calls

        # Load and post comments
        ui.button(key="ws_comments_btn_w1").click().run()
        assert not ui.exception
        assert any("Please review section 2." == t.value for t in ui.text)
        ui.text_area(key="ws_comment_body_w1").set_value("Looks great now.")
        _btn(ui, "Post comment").click().run()
        assert ("POST", "workspaces/w1/comments", {"body": "Looks great now."}) in calls
        assert any("Looks great now." == t.value for t in ui.text)

        # Load activity history
        ui.button(key="ws_activity_btn_w1").click().run()
        assert not ui.exception
        assert any("Shared Spec.pdf" == t.value for t in ui.text)

        # Update branding & department
        ui.text_input(key="ws_dept_w1").set_value("Platform")
        ui.text_input(key="ws_brand_name_w1").set_value("DocuMind Team")
        ui.text_input(key="ws_brand_color_w1").set_value("#16a34a")
        _btn(ui, "Save branding").click().run()
        assert (
            "PATCH",
            "workspaces/w1/settings",
            {
                "department": "Platform",
                "brand_name": "DocuMind Team",
                "brand_color": "#16a34a",
            },
        ) in calls
        assert not ui.exception


def test_admin_analytics_tickets_platform_and_matrix() -> None:
    calls = []
    tickets = [
        {
            "id": "t1",
            "subject": "Upload timeout",
            "email": "user@example.org",
            "status": "open",
            "message": "Large PDF stalled.",
            "created_at": "2026-12-26T08:00:00Z",
        }
    ]
    platform = {
        "maintenance_mode": False,
        "announcement": "Scheduled update tonight.",
        "upload_limit_mb": 25,
    }

    def send(method, url, **kwargs):
        path = url.split("/api/v1/", 1)[1]
        calls.append((method, path, kwargs.get("json")))
        if path == "admin":
            return _resp({"users": 12, "open_inquiries": 1})
        if path.startswith("admin/users?"):
            return _resp({"items": [], "more": False})
        if path.startswith("admin/audit?"):
            return _resp({"items": [], "more": False})
        if path == "admin/analytics":
            return _resp(
                {
                    "dau": 5,
                    "mau": 12,
                    "conversion": {"simulated": 2, "complimentary": 3, "paid": 1},
                    "indexing": {"ready": 40},
                    "latency": {"p50_ms": 120, "p95_ms": 480},
                }
            )
        if path == "admin/tickets" and method == "GET":
            return _resp({"items": tickets})
        if path == "admin/tickets/t1" and method == "PATCH":
            tickets[0]["status"] = kwargs["json"]["status"]
            return _resp({"ok": True})
        if path == "admin/platform/settings" and method == "GET":
            return _resp(platform)
        if path == "admin/platform/settings" and method == "PATCH":
            platform.update(kwargs["json"])
            return _resp({"ok": True})
        if path == "admin/subscription-matrix":
            return _resp(
                {
                    "items": [
                        {"plan": "Free", "documents": 10, "collaboration": "No"},
                        {"plan": "Business", "documents": 500, "collaboration": "Yes"},
                    ]
                }
            )
        return _resp({"detail": "Not found"}, 404)

    with patch("requests.request", send):
        ui = AppTest.from_file(str(ADMIN_PAGE), default_timeout=45)
        ui.session_state["me"] = {"role": "admin"}
        ui.session_state["tokens"] = {"access_token": "admin", "refresh_token": "ref"}
        ui.run()
        assert not ui.exception
        assert any("Proposal Only" in c.value for c in ui.caption)

        # Analytics
        ui.button(key="admin_analytics_open_btn").click().run()
        metrics = {m.label: m.value for m in ui.metric}
        assert metrics["DAU"] == "5"
        assert metrics["MAU"] == "12"
        assert metrics["Simulated"] == "2"
        assert metrics["Complimentary / Paid"] == "3 / 1"
        assert metrics["Indexed documents"] == "40"
        assert metrics["Latency p50"] == "120 ms"
        assert metrics["Latency p95"] == "480 ms"

        # Support tickets
        ui.button(key="admin_tickets_open_btn").click().run()
        assert any("Large PDF stalled." == t.value for t in ui.text)
        ui.selectbox(key="admin_ticket_status_t1").set_value("resolved")
        ui.button(key="admin_ticket_update_t1").click().run()
        assert ("PATCH", "admin/tickets/t1", {"status": "resolved"}) in calls

        # Platform settings
        ui.button(key="admin_platform_open_btn").click().run()
        ui.toggle(key="admin_platform_maintenance").set_value(True)
        ui.text_area(key="admin_platform_announcement").set_value("Maintenance active.")
        ui.number_input(key="admin_platform_upload_limit").set_value(50)
        _btn(ui, "Save platform settings").click().run()
        assert (
            "PATCH",
            "admin/platform/settings",
            {
                "maintenance_mode": True,
                "announcement": "Maintenance active.",
                "upload_limit_mb": 50,
            },
        ) in calls

        # Proposed Plan Feature Matrix
        ui.button(key="admin_matrix_open_btn").click().run()
        assert not ui.exception
        assert ui.dataframe


def test_phase9_404_fallback() -> None:
    def send_ws(method, url, **kwargs):
        path = url.split("/api/v1/", 1)[1]
        if path == "workspaces":
            return _resp([{"id": "w1", "name": "Core", "accepted": True, "owned": True}])
        if path == "workspaces/w1":
            return _resp(
                {
                    "owned": True,
                    "members": [],
                    "documents": [{"id": "d1", "filename": "A.pdf", "page_count": 1}],
                }
            )
        if path == "documents":
            return _resp([])
        if path == "workspaces/w1/documents/d1/pages/1":
            return _resp({"content": "Hello"})
        return _resp({"detail": "Not found"}, 404)

    with patch("requests.request", send_ws):
        ws = AppTest.from_file(str(WORKSPACES_PAGE), default_timeout=45)
        ws.session_state["tokens"] = {"access_token": "tok", "refresh_token": "ref"}
        ws.session_state["me"] = {"id": "u1", "email": "owner@example.org", "role": "user"}
        ws.run()
        ws.button(key="ws_comments_btn_w1").click().run()
        ws.button(key="ws_activity_btn_w1").click().run()
        assert not ws.exception
        assert any("comments are not available yet" in i.value for i in ws.info)
        assert any("Activity history is not available yet" in i.value for i in ws.info)

    def send_admin(method, url, **kwargs):
        path = url.split("/api/v1/", 1)[1]
        if path == "admin":
            return _resp({"users": 1, "open_inquiries": 0})
        if path.startswith("admin/users?"):
            return _resp({"items": [], "more": False})
        if path.startswith("admin/audit?"):
            return _resp({"items": [], "more": False})
        return _resp({"detail": "Not found"}, 404)

    with patch("requests.request", send_admin):
        admin = AppTest.from_file(str(ADMIN_PAGE), default_timeout=45)
        admin.session_state["me"] = {"role": "admin"}
        admin.session_state["tokens"] = {"access_token": "admin", "refresh_token": "ref"}
        admin.run()
        admin.button(key="admin_analytics_open_btn").click().run()
        admin.button(key="admin_tickets_open_btn").click().run()
        admin.button(key="admin_platform_open_btn").click().run()
        admin.button(key="admin_matrix_open_btn").click().run()
        assert not admin.exception
        assert any("Analytics are not available yet." in i.value for i in admin.info)
        assert any("Support tickets are not available yet." in i.value for i in admin.info)
        assert any("Platform settings are not available yet." in i.value for i in admin.info)
        assert any("Proposed plan feature matrix is not available yet." in i.value for i in admin.info)


def test_phase9_no_regression_admin_and_workspaces() -> None:
    def send_admin(method, url, **kwargs):
        path = url.split("/api/v1/", 1)[1]
        if path == "admin":
            return _resp({"users": 2, "open_inquiries": 0})
        if path.startswith("admin/users?"):
            return _resp({"items": [], "more": False})
        if path.startswith("admin/audit?"):
            return _resp(
                {
                    "items": [
                        {
                            "action": "pro.grant",
                            "created_at": "2026-12-26T00:00:00Z",
                            "actor_email": "admin@example.org",
                            "details": {"target_email": "reader@example.org"},
                        }
                    ],
                    "more": False,
                }
            )
        return _resp({"detail": "Not found"}, 404)

    with patch("requests.request", send_admin):
        admin = AppTest.from_file(str(ADMIN_PAGE), default_timeout=45)
        admin.session_state["me"] = {"role": "admin"}
        admin.session_state["tokens"] = {"access_token": "admin", "refresh_token": "ref"}
        admin.run()
        assert not admin.exception
        assert admin.title[0].value == "Admin dashboard"
        assert any(c.key == "admin_mask_emails" for c in admin.checkbox)
        assert any(d.key == "admin_audit_csv" for d in admin.get("download_button"))
        assert not admin.dataframe

    def send_ws(method, url, **kwargs):
        path = url.split("/api/v1/", 1)[1]
        if path == "workspaces":
            return _resp([{"id": "w1", "name": "Shared", "accepted": True, "owned": False, "owner": "Owner"}])
        if path == "workspaces/w1":
            return _resp(
                {
                    "owned": False,
                    "members": [],
                    "documents": [{"id": "d1", "filename": "Guide.pdf", "page_count": 2}],
                }
            )
        if path == "workspaces/w1/documents/d1/pages/1":
            return _resp({"content": "Read only page"})
        return _resp({"detail": "Not found"}, 404)

    with patch("requests.request", send_ws):
        ws = AppTest.from_file(str(WORKSPACES_PAGE), default_timeout=45)
        ws.session_state["tokens"] = {"access_token": "tok", "refresh_token": "ref"}
        ws.session_state["me"] = {"id": "u2", "email": "reader@example.org", "role": "user"}
        ws.run()
        assert not ws.exception
        assert any(t.value == "Read only page" for t in ws.text)
        assert not any(
            b.label in {"Invite reader", "Stop sharing this PDF", "Save branding", "Save status"}
            for b in ws.button
        )
