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
    calls = []

    def request(method, url, **kwargs):
        path = url.split("/api/v1/")[1]
        calls.append((method, path, kwargs.get("json")))
        if path == "admin":
            return response({"users": 1})
        if path.startswith("admin/users?"):
            return response({"items": [user], "more": "offset=0" in path})
        if path == "admin/users/u1/pro":
            user["complimentary"] = kwargs["json"]["enabled"]
            user["plan"] = "Pro" if user["complimentary"] else "Free"
            return response({"ok": True})
        if path.startswith("admin/costs?"):
            return response({"items": [], "more": False})
        raise AssertionError(path)

    with patch("requests.request", request):
        ui = AppTest.from_file(str(PAGES / "7_Admin.py"), default_timeout=45)
        ui.session_state["tokens"] = {"access_token": "admin", "refresh_token": "refresh"}
        ui.run()
        button(ui, "Next users").click().run()
        assert any(path == "admin/users?offset=20&q=" for _, path, _ in calls)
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
