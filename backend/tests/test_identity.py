"""Exercise the real Neon adapter with isolated synthetic HTTP responses."""

import asyncio
import json
import subprocess
from pathlib import Path

import pytest
from app.schemas.requests import Credentials
from app.services import neon_identity
from fastapi import HTTPException

script = Path(__file__).parents[1] / "app" / "neon-session.mjs"
fake = """
const user = {id:"test", name:"QA", email:"qa@example.org", emailVerified:true};
globalThis.fetch = async req => {
  const path = new URL(req.url).pathname;
  if(path.endsWith("/sign-in/social")) return Response.json({url:"https://auth.example.org/init",redirect:false},{headers:{"Set-Cookie":"__Secure-neon-auth.session_challenge=fixture; Secure; HttpOnly"}});
  if(path.endsWith("/get-session") && new URL(req.url).searchParams.get("neon_auth_session_verifier")==="test-verifier" && req.headers.get("cookie")==="__Secure-neon-auth.session_challenge=fixture")
    return Response.json({user,session:{userId:user.id,id:"test",expiresAt:"2099-01-01T00:00:00Z"}});
  if(path.endsWith("/sign-in/email")){
    if (failure) return Response.json({code:failure, message:"rejected"}, {status:401,statusText:"Unauthorized"});
    return Response.json({token:"synthetic",user},{headers:{"Set-Cookie":"session=synthetic; HttpOnly"}});
  }
  if(path.endsWith("/get-session") && req.headers.get("cookie") === "session=synthetic")
    return Response.json({user, session:{userId:user.id,id:"test",expiresAt:"2099-01-01T00:00:00Z"}});
  if(path.endsWith("/sign-out")) return Response.json({success:true});
  throw Error("unexpected request");
};
"""


@pytest.mark.parametrize(
    "failure,expected",
    [("INVALID_EMAIL_OR_PASSWORD", 401), ("EMAIL_NOT_VERIFIED", 403), (None, 200)],
)
def test_adapter(failure, expected):
    setup = "const failure=" + json.dumps(failure) + ";" + fake
    proc = subprocess.run(
        [
            "node",
            "--input-type=module",
            "-e",
            setup + "await import(" + json.dumps(script.as_uri()) + ");",
        ],
        input=json.dumps(
            dict(
                baseURL="https://auth.example.org",
                origin="https://example.org",
                action="login",
                credentials=dict(email="qa@example.org", password="synthetic"),
            )
        ),
        capture_output=True,
        text=True,
        timeout=15,
        check=True,
    )
    result = json.loads(proc.stdout)
    if expected == 200:
        assert result == dict(
            id="test", email="qa@example.org", name="QA", emailVerified=True
        )
    else:
        assert result["status"] == expected
        assert "synthetic" not in proc.stdout


@pytest.mark.parametrize(
    "identity,status",
    [
        ({"error": "AUTH_FAILED", "status": 401}, 401),
        ({"error": "EMAIL_NOT_VERIFIED"}, 403),
        ({"emailVerified": False}, 403),
        ({"error": "AUTH_FAILED", "status": 429}, 429),
        ({"error": "AUTH_UNAVAILABLE"}, 503),
    ],
)
def test_denied(monkeypatch, identity, status):
    monkeypatch.setattr(neon_identity, "exchange", lambda *args: identity)
    with pytest.raises(HTTPException) as e:
        asyncio.run(
            neon_identity.authenticate(
                "login", Credentials(email="qa@example.org", password="synthetic")
            )
        )
    assert e.value.status_code == status


@pytest.mark.parametrize("action", ["google-start", "google-finish"])
def test_google_adapter(action):
    proc = subprocess.run(
        [
            "node",
            "--input-type=module",
            "-e",
            "const failure=null;"
            + fake
            + "await import("
            + json.dumps(script.as_uri())
            + ");",
        ],
        input=json.dumps(
            dict(
                baseURL="https://auth.example.org",
                origin="https://example.org",
                action=action,
                credentials=dict(
                    state="test",
                    verifier="test-verifier",
                    challenge={
                        "__Secure-neon-auth.session_challenge": "fixture",
                        "session": "discard",
                    },
                ),
            )
        ),
        text=True,
        capture_output=True,
        timeout=20,
        check=True,
    )
    result = json.loads(proc.stdout)
    if action == "google-start":
        assert result["url"] == "https://auth.example.org/init"
        assert result["challenge"] == {
            "__Secure-neon-auth.session_challenge": "fixture"
        }
    else:
        assert result["id"] == "test" and result["emailVerified"]
    assert "test-verifier" not in proc.stdout
