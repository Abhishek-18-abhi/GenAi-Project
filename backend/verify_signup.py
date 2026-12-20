"""Explicit live signup smoke test. Retains the test user, revokes the session."""

import secrets

from app.core.config import settings
from app.main import app
from app.services import neon_identity
from fastapi.testclient import TestClient


def verify() -> None:
    """Check the Neon SDK session and the matching protected FastAPI profile."""
    assert settings.neon_auth_base_url
    account = {
        "name": "DocuMind QA",
        "email": f"documind-qa-{secrets.token_hex(8)}@example.com",
        "password": secrets.token_urlsafe(32),
    }
    original = neon_identity.exchange

    def observe(action, body):
        result = original(action, body)
        if "error" in result:
            code = str(result["error"])
            print(
                "SDK failed",
                code
                if code.isupper() and code.replace("_", "").isalpha()
                else "unknown",
                result.get("status"),
            )
        else:
            assert (
                result["email"] == account["email"]
                and result["name"] == account["name"]
            )
            print(
                "SDK getSession matched the account after",
                action,
                "| email verified",
                bool(result["emailVerified"]),
            )
        return result

    neon_identity.exchange = observe
    try:
        with TestClient(app) as client:
            for action, status in [("signup", 201), ("login", 200)]:
                result = client.post("/api/v1/auth/" + action, json=account)
                print(action, result.status_code)
                assert result.status_code == status
                headers = {"Authorization": "Bearer " + result.json()["access_token"]}
                profile = client.get("/api/v1/auth/me", headers=headers)
                assert (
                    profile.status_code == 200
                    and profile.json()["email"] == account["email"]
                )
                print("Protected profile matched", profile.json()["name"])
                assert (
                    client.post("/api/v1/auth/logout", headers=headers).status_code
                    == 200
                )
                assert client.get("/api/v1/auth/me", headers=headers).status_code == 401
                print("Logout verified")
    finally:
        neon_identity.exchange = original


if __name__ == "__main__":
    verify()
