"""Phase 10 Streamlit Security & Privacy regression tests with stubbed REST responses."""

import json
from pathlib import Path
from unittest.mock import patch

import requests
from streamlit.testing.v1 import AppTest

PAGES = Path(__file__).parent / "pages"
PROFILE_PAGE = PAGES / "8_Profile.py"
PRIVACY_PAGE = PAGES / "10_Privacy.py"


def _resp(body, status: int = 200) -> requests.Response:
    response = requests.Response()
    response.status_code = status
    response._content = json.dumps(body).encode()
    return response


def _btn(ui, label: str):
    return next(b for b in ui.button if b.label == label)


def _base_me() -> dict:
    return {
        "id": "u1",
        "name": "Asha",
        "email": "asha@example.org",
        "role": "user",
        "preferences": {"language": "English", "beginner": False},
        "privacy": {
            "retention_days": 0,
            "essential_only": True,
            "analytics_opt_in": False,
            "product_emails": False,
        },
    }


def test_profile_security_sessions_events_mfa_export_and_privacy() -> None:
    calls: list[tuple[str, str, object]] = []
    sessions = [
        {
            "id": "s-curr",
            "label": "Chrome on Windows",
            "ip_hint": "203.0.113.*",
            "last_used_at": "2026-12-26T09:00:00Z",
            "is_current": True,
        },
        {
            "id": "s-old",
            "label": "Safari on iPhone",
            "ip_hint": "198.51.100.*",
            "last_used_at": "2026-12-25T18:30:00Z",
            "is_current": False,
        },
    ]

    def send(method, url, **kwargs):
        path = url.split("/api/v1/", 1)[1]
        calls.append((method, path, kwargs.get("json")))
        if method == "GET" and path == "auth/sessions":
            return _resp({"items": sessions})
        if method == "DELETE" and path == "auth/sessions/s-old":
            sessions[:] = [s for s in sessions if s["id"] != "s-old"]
            return _resp({"ok": True})
        if method == "POST" and path == "auth/sessions/revoke-all":
            return _resp({"ok": True})
        if method == "GET" and path == "auth/me":
            return _resp(_base_me())
        if method == "GET" and path == "auth/security-events":
            return _resp(
                {
                    "items": [
                        {
                            "event": "auth.login",
                            "summary": "Signed in with password",
                            "ip_hint": "203.0.113.*",
                            "created_at": "2026-12-26T09:00:00Z",
                        }
                    ]
                }
            )
        if method == "GET" and path == "auth/security-status":
            return _resp(
                {
                    "privacy_prefs": {"essential_only": False, "analytics_opt_in": True},
                    "retention_days": 45,
                    "mfa_enabled": False,
                    "mfa_managed": True,
                    "provider": "Neon Auth",
                    "guidance": "Manage two-factor settings in your identity provider console.",
                }
            )
        if method == "GET" and path == "account/export":
            return _resp({"user": {"email": "asha@example.org"}, "documents": []})
        if method == "PATCH" and path == "account/privacy":
            return _resp({"ok": True, **kwargs["json"]})
        return _resp({"detail": "Not found"}, 404)

    with patch("requests.request", send):
        ui = AppTest.from_file(str(PROFILE_PAGE), default_timeout=45)
        ui.session_state["tokens"] = {"access_token": "tok", "refresh_token": "ref"}
        ui.session_state["me"] = _base_me()
        ui.run()
        assert not ui.exception
        assert any(s.value == "Security & Privacy" for s in ui.subheader)

        # Active sessions
        ui.button(key="profile_load_sessions_btn").click().run()
        assert not ui.exception
        assert any("Chrome on Windows [Current]" == t.value for t in ui.text)
        assert any("Safari on iPhone" == t.value for t in ui.text)
        assert ui.button(key="profile_revoke_session_s-curr").disabled is True
        assert ui.button(key="profile_revoke_session_s-old").disabled is False

        ui.button(key="profile_revoke_session_s-old").click().run()
        assert ("DELETE", "auth/sessions/s-old", None) in calls
        assert not any("Safari on iPhone" == t.value for t in ui.text)

        # Security activity log
        ui.button(key="profile_load_security_events_btn").click().run()
        assert not ui.exception
        assert any("auth.login" == t.value for t in ui.text)
        assert any("Signed in with password" == t.value for t in ui.text)
        assert any("203.0.113.*" in c.value for c in ui.caption)

        # MFA status
        ui.button(key="profile_load_mfa_status_btn").click().run()
        assert not ui.exception
        assert any("Neon Auth" in i.value for i in ui.info)
        assert any("identity provider console" in c.value for c in ui.caption)

        # Export My Data (JSON)
        ui.button(key="profile_export_data_btn").click().run()
        assert not ui.exception
        assert ("GET", "account/export", None) in calls
        downloads = ui.get("download_button")
        assert any(d.key == "profile_export_download_btn" for d in downloads)

        # Privacy retention validation & save
        assert ui.number_input(key="profile_retention_days").value == 45
        assert ui.toggle(key="profile_analytics_opt_in").value
        ui.number_input(key="profile_retention_days").set_value(3)
        _btn(ui, "Save privacy preferences").click().run()
        assert any("0 (keep indefinitely) or between 7 and 3650" in w.value for w in ui.warning)
        assert not any(c[0] == "PATCH" and c[1] == "account/privacy" for c in calls)

        ui.number_input(key="profile_retention_days").set_value(90)
        ui.toggle(key="profile_essential_only").set_value(False)
        ui.toggle(key="profile_analytics_opt_in").set_value(True)
        ui.toggle(key="profile_product_emails").set_value(True)
        _btn(ui, "Save privacy preferences").click().run()
        assert (
            "PATCH",
            "account/privacy",
            {
                "retention_days": 90,
                "privacy_prefs": {
                    "essential_only": False,
                    "analytics_opt_in": True,
                    "product_emails": True,
                },
            },
        ) in calls
        assert any("Privacy preferences saved." in s.value for s in ui.success)
        assert ui.session_state["me"]["privacy"]["retention_days"] == 90

        # Sign out all devices
        ui.button(key="profile_revoke_all_sessions_btn").click().run()
        assert ("POST", "auth/sessions/revoke-all", None) in calls
        assert not ui.exception


def test_profile_security_graceful_errors() -> None:
    def send(method, url, **kwargs):
        return _resp({"detail": "Service temporarily unavailable"}, 503)

    with patch("requests.request", send):
        ui = AppTest.from_file(str(PROFILE_PAGE), default_timeout=45)
        ui.session_state["tokens"] = {"access_token": "tok", "refresh_token": "ref"}
        ui.session_state["me"] = _base_me()
        ui.run()
        assert not ui.exception

        ui.button(key="profile_load_sessions_btn").click().run()
        ui.button(key="profile_load_security_events_btn").click().run()
        ui.button(key="profile_load_mfa_status_btn").click().run()
        ui.button(key="profile_export_data_btn").click().run()
        assert _btn(ui, "Save privacy preferences").disabled
        assert not ui.exception
        assert any("Service temporarily unavailable" in e.value for e in ui.error)
        assert not any("Traceback" in e.value for e in ui.error)


def test_privacy_page_phase10_disclosures() -> None:
    ui = AppTest.from_file(str(PRIVACY_PAGE), default_timeout=45)
    ui.run()
    assert not ui.exception
    md_text = "\n".join(m.value for m in ui.markdown)
    assert "Multi-format parsing" in md_text
    assert "Study data" in md_text
    assert "Security activity logs" in md_text
    assert "documind-data-export.json" in md_text
    assert "Retention & privacy preferences" in md_text
    assert any(item.label == "Terms & Conditions" for item in ui.expander)
    with patch("utils.api_client.api_try", return_value=(True, {"status": "degraded"}, None)):
        _btn(ui, "Check service status").click().run()
    assert not ui.exception
    assert any("degraded" in item.value for item in ui.warning)
