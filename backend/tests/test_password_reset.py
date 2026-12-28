"""Exercise password recovery without contacting a live identity provider."""

import asyncio
import hmac
import json
import os
import subprocess
from pathlib import Path
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import httpx
import pytest
from app import main
from app.api.v1 import auth
from app.core.config import settings
from app.core.database import engine
from app.schemas.requests import Address, PasswordReset
from conftest import install_managed_auth, managed_pair, owner_connection
from fastapi import HTTPException
from fastapi.testclient import TestClient

FORGOT = "/api/v1/auth/forgot-password"
RESET = "/api/v1/auth/reset-password"
EMAIL = "Fixture@example.org"
CHANGE = dict(email=EMAIL, otp="001234", password="test-only-value")


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(settings, "neon_auth_base_url", "https://auth.example.org")
    monkeypatch.setattr(main, "by_ip", AsyncMock())
    monkeypatch.setattr(auth, "limit", AsyncMock())
    monkeypatch.setattr(auth, "exchange", Mock())
    monkeypatch.setattr(auth, "db", Mock(side_effect=AssertionError))
    return TestClient(main.app)


def test_request_awaits_provider_before_returning(client, monkeypatch):
    worker = AsyncMock()
    monkeypatch.setattr(auth.asyncio, "to_thread", worker)
    body = Address(email=EMAIL)
    assert asyncio.run(auth.forgot_password(body)) == {"ok": True}
    worker.assert_awaited_once_with(auth.request_reset_code, body)


def test_request_is_indistinguishable_and_rate_limited(client, caplog):
    auth.exchange.side_effect = [
        {"ok": True},
        {"error": "USER_NOT_FOUND", "status": 400},
        {"error": "AUTH_FAILED", "status": 429},
        HTTPException(503, "Private provider error"),
    ]
    for _ in range(4):
        response = client.post(FORGOT, json={"email": EMAIL})
        assert response.status_code == 200 and response.json() == {"ok": True}
        auth.limit.assert_awaited_with("reset-send", EMAIL.lower(), 1)
        auth.exchange.assert_called_with("forgot-password", Address(email=EMAIL))
    auth.limit.side_effect = HTTPException(429)
    assert client.post(FORGOT, json={"email": EMAIL}).status_code == 429
    assert auth.exchange.call_count == 4
    assert EMAIL not in caplog.text and "Private provider error" not in caplog.text


@pytest.mark.parametrize(
    "status, expected", [(400, 400), (403, 400), (429, 429), (503, 503)]
)
def test_failed_reset_preserves_sessions(client, caplog, status, expected):
    auth.exchange.return_value = {"status": status, "error": "Private provider error"}
    response = client.post(RESET, json=CHANGE)
    assert response.status_code == expected
    auth.limit.assert_awaited_once_with("reset-attempt", EMAIL.lower(), 5)
    auth.exchange.assert_called_once_with("reset-password", PasswordReset(**CHANGE))
    auth.db.assert_not_called()
    for value in (*CHANGE.values(), "Private provider error"):
        assert value not in response.text + caplog.text


def test_recovery_validates_input_and_requires_managed_auth(client, monkeypatch):
    for change in [{"password": "tiny"}, {"otp": "123"}, {"email": "invalid"}]:
        response = client.post(RESET, json=CHANGE | change)
        assert response.status_code == 422
        assert not any(value in response.text for value in change.values())
    monkeypatch.setattr(settings, "neon_auth_base_url", "")
    assert client.post(FORGOT, json={"email": EMAIL}).status_code == 503
    assert client.post(RESET, json=CHANGE).status_code == 503
    auth.exchange.assert_not_called()


def test_local_sdk_reset_contract(monkeypatch):
    """Use the installed Neon SDK but intercept fetch before loading the worker."""
    monkeypatch.delenv("VERCEL", raising=False)
    monkeypatch.setattr(settings, "neon_auth_base_url", "https://auth.example.org")
    run = subprocess.run

    def offline(command, **kwargs):
        message = json.loads(kwargs["input"])
        assert message["credentials"] == expected
        stub = """
            import { isDeepStrictEqual } from "node:util";
            globalThis.fetch = async req => {
                const payload = await req.json();
                const matches = req.method === "POST" &&
                    new URL(req.url).pathname.endsWith(process.env.ENDPOINT) &&
                    isDeepStrictEqual(payload, JSON.parse(process.env.EXPECTED));
                return Response.json({success: matches});
            };
            await import("./neon-session.mjs");
        """
        kwargs["env"].update(ENDPOINT=endpoint, EXPECTED=json.dumps(payload))
        return run(
            ["node", "--input-type=module", "-e", stub],
            cwd=Path(command[1]).parent,
            **kwargs,
        )

    monkeypatch.setattr(subprocess, "run", offline)
    expected = {"email": EMAIL.lower()}
    endpoint = "/email-otp/send-verification-otp"
    payload = expected | {"type": "forget-password"}
    assert auth.exchange("forgot-password", Address(email=EMAIL)) == {"ok": True}
    endpoint = "/email-otp/reset-password"
    expected = payload = CHANGE | expected
    assert auth.exchange("reset-password", PasswordReset(**CHANGE)) == {"ok": True}


def test_hosted_reset_uses_signed_identity_bridge(monkeypatch):
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.setattr(settings, "auth_origin", "https://app.example.org")
    post = Mock()
    post.return_value.json.return_value = {"ok": True}
    monkeypatch.setattr(httpx, "post", post)
    assert auth.exchange("reset-password", PasswordReset(**CHANGE)) == {"ok": True}
    assert post.call_args.args == ("https://app.example.org/api/identity",)
    envelope = post.call_args.kwargs["json"]
    message = json.loads(envelope["payload"])
    assert message["action"] == "reset-password"
    assert message["credentials"] == CHANGE | {"email": EMAIL.lower()}
    assert (
        envelope["signature"]
        == hmac.digest(
            settings.jwt_secret.get_secret_value().encode(),
            ("exchange:" + envelope["payload"]).encode(),
            "sha256",
        ).hex()
    )


@pytest.mark.skipif(not os.getenv("TEST_PHASE_A"), reason="Disposable database only")
def test_reset_invalidates_only_affected_sessions(monkeypatch):
    identities = install_managed_auth(monkeypatch)
    accounts = [uuid4().hex + "@example.org" for _ in range(2)]
    email, other = accounts
    with TestClient(main.app) as client, owner_connection() as conn:
        try:
            first = managed_pair(client, email, identities)
            second = client.post(
                "/api/v1/auth/login",
                headers={"user-agent": "Chrome/123 Android private-sentinel"},
                json={"email": email, "password": CHANGE["password"]},
            ).json()
            unaffected = managed_pair(client, other, identities)
            headers = {"Authorization": "Bearer " + second["access_token"]}
            sessions = client.get("/api/v1/auth/sessions", headers=headers).json()
            assert sessions["count"] == 2
            current, = [item for item in sessions["items"] if item["is_current"]]
            assert current["label"] == "Chrome on Android"
            assert "private-sentinel" not in str(sessions)
            events = client.get("/api/v1/auth/security-events", headers=headers).json()["items"]
            assert [item["event_type"] for item in events] == ["login.unfamiliar", "login.success"]
            assert "private-sentinel" not in str(events)
            notices = client.get("/api/v1/notifications", headers=headers).json()
            assert notices[0]["title"] == "Unfamiliar device or network"
            monkeypatch.setattr(auth, "exchange", Mock(return_value={"ok": True}))
            assert client.post(FORGOT, json={"email": email}).status_code == 200
            assert client.post(FORGOT, json={"email": email.upper()}).status_code == 429
            response = client.post(RESET, json=CHANGE | {"email": email.upper()})
            assert response.status_code == 200 and response.json() == {"ok": True}
            assert "set-cookie" not in response.headers
            reset_accounts = conn.execute(
                """SELECT u.email FROM public.users u
                   JOIN public.notifications n ON n.user_id=u.id AND n.title='Password reset'
                   JOIN public.user_security_events e ON e.user_id=u.id AND e.event_type='password.reset'
                   WHERE u.email=ANY(%s)""", (accounts,)
            ).fetchall()
            assert reset_accounts == [(email,)]
            for pair, status in [(first, 401), (second, 401), (unaffected, 200)]:
                headers = {"Authorization": "Bearer " + pair["access_token"]}
                assert (
                    client.get("/api/v1/auth/me", headers=headers).status_code == status
                )
                refresh = {"refresh_token": pair["refresh_token"]}
                assert (
                    client.post("/api/v1/auth/refresh", json=refresh).status_code
                    == status
                )
        finally:
            conn.execute("DELETE FROM users WHERE email=ANY(%s)", (accounts,))
            conn.execute(
                'DELETE FROM neon_auth."user" WHERE email=ANY(%s)', (accounts,)
            )
            client.portal.call(engine.dispose)
