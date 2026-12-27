"""Streamlit password reset and administrator Pro access regression tests."""

import json
from pathlib import Path
from unittest.mock import patch

import requests
from streamlit.testing.v1 import AppTest

PAGES = Path(__file__).parent / "pages"


def button(ui, label):
    return next(item for item in ui.button if item.label == label)


def response(body, status=200):
    result = requests.Response()
    result.status_code = status
    result._content = json.dumps(body).encode()
    return result


def test_password_reset_request_resend_and_complete():
    calls = []
    fail = [True]

    def request(method, url, **kwargs):
        path = url.split("/api/v1/")[1]
        calls.append((method, path, kwargs["json"]))
        if path == "auth/reset-password" and fail[0]:
            fail[0] = False
            return response({"detail": "That code was invalid or expired."}, 400)
        return response({"ok": True})

    with patch("requests.request", request):
        ui = AppTest.from_file(str(PAGES / "1_Login.py"), default_timeout=45).run()
        button(ui, "Forgot password?").click().run()
        ui.text_input[0].set_value("reader@example.org")
        button(ui, "Send reset code").click().run()
        assert ui.info and not ui.exception
        button(ui, "Resend code").click().run()
        ui.text_input[0].set_value("123")
        ui.text_input[1].set_value("new-password")
        button(ui, "Reset password").click().run()
        assert ui.warning and len(calls) == 2
        ui.text_input[0].set_value("123456")
        button(ui, "Reset password").click().run()
        assert ui.error and not ui.exception
        button(ui, "Reset password").click().run()
        assert any("Password reset." in item.value for item in ui.success)
        assert calls[-1] == ("POST", "auth/reset-password", {
            "email": "reader@example.org", "otp": "123456", "password": "new-password",
        })
        assert "reset_email" not in ui.session_state


def test_admin_search_pagination_and_confirmed_pro_changes():
    user = {"id": "u1", "name": "Reader", "email": "reader@example.org",
            "plan": "Free", "complimentary": False, "can_grant": True, "verified": True}
    audit_entry = {
        "action": "pro.grant",
        "created_at": "2027-01-01T00:00:00Z",
        "actor_email": "admin@example.org",
        "details": {"target_email": "reader@example.org", "reason": "=SUM(A1:A2)"},
    }
    calls = []

    def request(method, url, **kwargs):
        path = url.split("/api/v1/")[1]
        calls.append((method, path, kwargs.get("json")))
        if path in {"admin", "admin/overview?days=30"}:
            return response({"users": 1, "open_inquiries": 0})
        if path == "admin/health":
            return response({
                "status": "ok",
                "runtime_role": {
                    "role": "documind_app",
                    "superuser": False,
                    "bypassrls": False,
                    "owned_tenant_tables": [],
                },
            })
        if path.startswith("admin/users?"):
            return response({"items": [user, dict(user, id="own"), dict(user, id="other", role="admin")],
                             "more": "offset=0" in path})
        if path.startswith("admin/users/u1/") and not path.endswith("/pro"):
            if path.endswith("/status"):
                user["suspended"] = kwargs["json"]["suspended"]
            return response({"ok": True})
        if path == "admin/users/u1/pro":
            user["complimentary"] = kwargs["json"]["enabled"]
            user["plan"] = "Pro" if user["complimentary"] else "Free"
            return response({"ok": True})
        if path.startswith("admin/costs?"):
            return response({
                "items": [{"email": "reader@example.org", "estimated_usd": 0.12}],
                "more": False,
            })
        if path.startswith("admin/audit?"):
            return response({"items": [audit_entry], "more": False})
        raise AssertionError(path)

    with patch("requests.request", request):
        ui = AppTest.from_file(str(PAGES / "7_Admin.py"), default_timeout=45)
        ui.session_state["me"] = {"role": "admin", "id": "own"}
        ui.session_state["tokens"] = {"access_token": "admin", "refresh_token": "refresh"}
        ui.run()
        assert not ui.exception
        assert ui.title[0].value == "Admin dashboard"
        assert not any(path.startswith(("admin/health", "admin/costs")) for _,path,_ in calls)
        assert any(item.value == "Actor: admin@example.org" for item in ui.text)
        assert any(item.value == "Target: reader@example.org" for item in ui.text)
        assert any("not full anonymization" in item.value for item in ui.caption)
        mask_box = next(item for item in ui.checkbox if item.key == "admin_mask_emails")
        assert mask_box.value is False
        mask_box.check().run()
        assert any(item.value == "r***@example.org" for item in ui.text)
        assert any(item.value == "Actor: a***@example.org" for item in ui.text)
        assert any(item.value == "Target: r***@example.org" for item in ui.text)
        assert not ui.dataframe  # No account cost table in the business dashboard.
        mask_box = next(item for item in ui.checkbox if item.key == "admin_mask_emails")
        mask_box.uncheck().run()
        assert any(item.value == "reader@example.org" for item in ui.text)
        button(ui, "Next users").click().run()
        assert any(path == "admin/users?details=true&offset=20&q=" for _, path, _ in calls)
        button(ui, "Previous users").click().run()
        ui.text_input[0].set_value("reader@example.org")
        button(ui, "Search users").click().run()
        assert any("q=reader%40example.org" in path for _, path, _ in calls)
        button(ui, "Grant Pro").click().run()
        assert not any(method == "PATCH" for method, _, _ in calls)
        button(ui, "Cancel Pro change").click().run()
        button(ui, "Grant Pro").click().run()
        button(ui, "Confirm Pro change").click().run()
        assert user["complimentary"] and button(ui, "Revoke Pro")
        button(ui, "Revoke Pro").click().run()
        button(ui, "Confirm Pro change").click().run()
        assert not user["complimentary"] and not ui.exception
        assert [body for method, _, body in calls if method == "PATCH"] == [
            {"enabled": True}, {"enabled": False},
        ]
        for label, method, endpoint, payload in [
            ("Suspend", "PATCH", "status", {"suspended": True}),
            ("Reactivate", "PATCH", "status", {"suspended": False}),
            ("Revoke all sessions", "POST", "revoke-sessions", None),
            ("Request password reset", "POST", "password-reset", None),
            ("Grant temporary Pro", "PATCH", "pro-temp", {"days": 30}),
        ]:
            assert len([b for b in ui.button if b.label == label]) == 1
            before = len(calls)
            button(ui, label).click().run()
            assert not any(m != "GET" for m, _, _ in calls[before:])
            button(ui, "Confirm account action").click().run()
            assert not ui.exception
            assert [c for c in calls[before:] if c[0] != "GET"] == [
                (method, "admin/users/u1/" + endpoint, payload)
            ]
