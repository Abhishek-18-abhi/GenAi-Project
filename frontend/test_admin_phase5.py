"""Phase 5 Streamlit Admin parity tests with stubbed REST responses."""

import json
from pathlib import Path
from unittest.mock import patch

import requests
from streamlit.testing.v1 import AppTest

ADMIN_PAGE = Path(__file__).parent / "pages" / "7_Admin.py"


def _resp(body, status: int = 200) -> requests.Response:
    response = requests.Response()
    response.status_code = status
    response._content = json.dumps(body).encode()
    return response


def _admin_me() -> dict:
    return {
        "id": "admin-1",
        "name": "Owner Admin",
        "email": "owner@example.org",
        "role": "admin",
        "admin_role": "owner",
    }


def _stub_admin_api(calls: list[tuple[str, str, object]]):
    def send(method: str, url: str, **kwargs):
        path = url.split("/api/v1/", 1)[1]
        calls.append((method, path, kwargs.get("json")))

        if method == "GET" and path.startswith("admin/overview"):
            return _resp(
                {
                    "users": 42,
                    "active": 18,
                    "new_users": 5,
                    "open_inquiries": 1,
                    "free": 30,
                    "pro": 10,
                    "business": 2,
                    "open_tickets": 3,
                    "growth": [{"date": "2026-12-20", "count": 2}, {"date": "2026-12-21", "count": 3}],
                    "recent": [],
                }
            )
        if method == "GET" and path.startswith("admin/users?"):
            return _resp(
                {
                    "items": [
                        {
                            "id": "u-123",
                            "name": "Asha Rao",
                            "email": "asha@example.org",
                            "plan": "Business",
                            "complimentary": True,
                            "verified": True,
                            "can_grant": False,
                            "suspended": False,
                            "role": "user",
                        }
                    ],
                    "more": False,
                }
            )
        if method == "GET" and path.startswith("admin/audit?"):
            return _resp({"items": [], "more": False})
        if method == "GET" and path.startswith("admin/dashboard/kpis"):
            return _resp(
                {
                    "range": {"start": "2026-11-28", "end": "2026-12-27", "days": 30},
                    "billing_enabled": False,
                    "billing_notice": "Billing is currently disabled; conversions are reported as 0.",
                    "kpis": {
                        "registered_users": {"current": 42, "previous": 35, "delta_pct": 20.0},
                        "new_registrations": {"current": 5, "previous": 4, "delta_pct": 25.0},
                        "dau": {"current": 8, "previous": 6, "delta_pct": 33.3},
                        "wau": {"current": 15, "previous": 12, "delta_pct": 25.0},
                        "mau": {"current": 28, "previous": 20, "delta_pct": 40.0},
                        "activation_rate": {"current": 60.0, "previous": 50.0, "delta_pct": 20.0},
                        "documents_uploaded": {"current": 110, "previous": 90, "delta_pct": 22.2},
                        "questions_asked": {"current": 340, "previous": 300, "delta_pct": 13.3},
                        "free_to_paid_conversions": {"current": 0, "previous": 0, "delta_pct": 0.0},
                    },
                    "series": {
                        "registrations": [
                            {"date": "2026-12-26", "count": 2},
                            {"date": "2026-12-27", "count": 3},
                        ],
                        "active_users": [
                            {"date": "2026-12-26", "count": 7},
                            {"date": "2026-12-27", "count": 8},
                        ],
                        "plan_stack": [
                            {"plan": "Free", "count": 30},
                            {"plan": "Pro", "count": 10},
                            {"plan": "Business", "count": 2},
                        ],
                    },
                }
            )
        if method == "GET" and path == "admin/team":
            return _resp(
                {
                    "items": [
                        {
                            "id": "admin-1",
                            "name": "Owner Admin",
                            "email": "o***@example.org",
                            "admin_role": "owner",
                            "last_active_at": "2026-12-27T10:00:00Z",
                        }
                    ]
                }
            )
        if method == "GET" and path == "admin/users/u-123/detail":
            return _resp(
                {
                    "profile": {
                        "id": "u-123",
                        "name": "Asha Rao",
                        "email": "a***@example.org",
                        "role": "user",
                        "plan": "Pro",
                        "suspended": False,
                        "active_sessions_count": 2,
                        "workspaces_count": 1,
                    },
                    "usage": {"pdfs": 14, "questions": 58, "storage_bytes": 5 * 1024 * 1024},
                    "notes": [
                        {
                            "id": "n-1",
                            "author_name": "Owner Admin",
                            "body": "Follow up next week.",
                            "created_at": "2026-12-26T12:00:00Z",
                        }
                    ],
                }
            )
        if method == "POST" and path == "admin/users/u-123/notes":
            return _resp({"ok": True, "note": {"id": "n-2", "body": kwargs["json"]["body"]}})
        if method == "GET" and path == "admin/subscriptions/overview":
            return _resp(
                {
                    "billing_enabled": False,
                    "billing_status": "Billing not enabled",
                    "counts_by_plan": {"Free": 30, "Pro": 10, "Business": 2},
                    "expiring_in_14_days": [
                        {
                            "user_id": "u-123",
                            "email": "a***@example.org",
                            "plan": "Pro",
                            "status": "active",
                            "expires": "2027-01-05T00:00:00Z",
                        }
                    ],
                }
            )
        if method == "GET" and path == "admin/plans/published":
            return _resp(
                {
                    "items": [
                        {
                            "plan": "Free",
                            "version": 1,
                            "enforced": True,
                            "draft": None,
                            "published_at": "2026-12-01T00:00:00Z",
                        }
                    ],
                    "enforced": True,
                }
            )
        if method == "GET" and path.startswith("admin/announcements/v2"):
            return _resp(
                {
                    "items": [
                        {
                            "id": "ann-1",
                            "title": "Planned maintenance",
                            "severity": "warning",
                            "audience": "all",
                            "delivery": "banner",
                            "pinned": True,
                            "active": True,
                            "archived_at": None,
                            "starts_at": "2026-12-27T00:00:00Z",
                            "ends_at": "2026-12-28T00:00:00Z",
                        }
                    ]
                }
            )
        return _resp({"detail": "Not found"}, 404)

    return send


def test_admin_phase5_expanders_render_without_internals() -> None:
    calls: list[tuple[str, str, object]] = []
    with patch("requests.request", _stub_admin_api(calls)):
        ui = AppTest.from_file(str(ADMIN_PAGE), default_timeout=45)
        ui.session_state["tokens"] = {"access_token": "tok", "refresh_token": "ref"}
        ui.session_state["me"] = _admin_me()
        ui.run()
        assert not ui.exception

        # 1. KPIs & Charts
        assert not any(b.label == "Revoke Pro" for b in ui.button)
        ui.button(key="admin_kpis_open_btn").click().run()
        assert not ui.exception
        assert any(c.value == "Billing not enabled" for c in ui.caption)
        assert any(m.label == "DAU" and m.value == "8" for m in ui.metric)

        # 2. Team & roles
        ui.button(key="admin_team_open_btn").click().run()
        assert not ui.exception
        assert ("GET", "admin/team", None) in calls
        assert not any(path.startswith("admin/mfa/") for _, path, _ in calls)
        assert any("Owner Admin" in frame.value["Name"].values for frame in ui.dataframe if "Name" in frame.value)
        assert any("confirm your password" in c.value for c in ui.caption)

        # 3. User detail & internal notes
        ui.text_input(key="admin_detail_uid_input").set_value("u-123").run()
        ui.button(key="admin_user_detail_load_btn").click().run()
        assert not ui.exception
        assert any(m.label == "Active sessions" and m.value == "2" for m in ui.metric)
        assert any(t.value == "Follow up next week." for t in ui.text)

        ui.text_area(key="admin_user_note_body").set_value("Checked quota")
        next(b for b in ui.button if b.label == "Save note").click().run()
        assert not ui.exception
        assert ("POST", "admin/users/u-123/notes", {"body": "Checked quota"}) in calls

        # 4. Published plans & subscriptions overview
        ui.button(key="admin_pub_plans_open_btn").click().run()
        assert not ui.exception
        assert any(m.label == "Expiring in 14 days" and m.value == "1" for m in ui.metric)
        assert any(c.value == "Billing not enabled" for c in ui.caption)

        # 5. Scheduled announcements (v2)
        ui.button(key="admin_ann_v2_open_btn").click().run()
        assert not ui.exception
        assert any("admin/announcements/v2" in p for m, p, _ in calls if m == "GET")

        # Verify zero technical internals in visible UI text
        all_text = " ".join(
            [str(t.value) for t in ui.text]
            + [str(c.value) for c in ui.caption]
            + [str(m.label) for m in ui.metric]
            + [str(s.value) for s in ui.subheader]
        ).lower()
        for forbidden in ("system health", "db role", "rls", "ai budget", "token cost"):
            assert forbidden not in all_text
