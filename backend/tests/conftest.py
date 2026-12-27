"""Shared offline defaults and fail-closed disposable database test settings."""

import os
import secrets
from urllib.parse import urlsplit
from uuid import uuid4

import psycopg
import pytest

TEST_DATABASE_NAME = "documind"
TEST_DATABASE_HOST = "127.0.0.1"
# Some Windows Docker hosts reserve 55400–55499. Only allow a second fixed loopback port.
TEST_DATABASE_PORT = 45432 if os.getenv("DOCUMIND_TEST_ALT_PORT") == "1" else 55432
os.environ.setdefault("JWT_SECRET", secrets.token_urlsafe(48))


def psycopg_dsn(value: str) -> str:
    """Convert SQLAlchemy asyncpg URLs to a psycopg-compatible DSN."""
    return value.replace("postgresql+asyncpg://", "postgresql://", 1)


def _validate_disposable_url(name: str, value: str) -> None:
    parsed = urlsplit(psycopg_dsn(value))
    if (
        parsed.scheme not in {"postgres", "postgresql"}
        or parsed.hostname != TEST_DATABASE_HOST
        or parsed.port != TEST_DATABASE_PORT
        or parsed.path.lstrip("/") != TEST_DATABASE_NAME
    ):
        raise RuntimeError(
            f"{name} must target {TEST_DATABASE_HOST}:{TEST_DATABASE_PORT}/"
            f"{TEST_DATABASE_NAME}; refusing an unapproved test database"
        )


def owner_connection() -> psycopg.Connection:
    """Connect as fixture owner; only use this connection to seed test fixtures."""
    return psycopg.connect(psycopg_dsn(os.environ["TEST_OWNER_URL"]), autocommit=True)


def app_connection() -> psycopg.Connection:
    """Connect with the restricted runtime role, never the fixture owner."""
    from app.core.config import settings

    return psycopg.connect(
        psycopg_dsn(settings.database_url.get_secret_value()), autocommit=True
    )


def ensure_neon_auth_stub(connection: psycopg.Connection) -> None:
    """Create the minimal managed-auth table used by local tests only."""
    connection.execute("CREATE SCHEMA IF NOT EXISTS neon_auth")
    connection.execute(
        """CREATE TABLE IF NOT EXISTS neon_auth."user" (
            id uuid PRIMARY KEY, email text NOT NULL, name text,
            "emailVerified" boolean NOT NULL DEFAULT false,
            banned boolean NOT NULL DEFAULT false,
            "createdAt" timestamptz NOT NULL DEFAULT now(),
            "updatedAt" timestamptz NOT NULL DEFAULT now()
        )"""
    )
    connection.execute(
        'ALTER TABLE neon_auth."user" ADD COLUMN IF NOT EXISTS banned boolean NOT NULL DEFAULT false'
    )
    connection.execute(
        """CREATE TABLE IF NOT EXISTS neon_auth.account (
            "userId" uuid NOT NULL, "providerId" text NOT NULL,
            "updatedAt" timestamptz NOT NULL DEFAULT now()
        )"""
    )
    connection.execute(
        "CREATE TABLE IF NOT EXISTS neon_auth.verification (identifier text NOT NULL)"
    )


def install_managed_auth(monkeypatch):
    """Mock the hosted identity exchange while exercising the real managed-account path."""
    from app.api.v1 import auth
    from app.core.config import settings
    from app.services import neon_identity

    identities = {}
    monkeypatch.setattr(settings, "neon_auth_base_url", "https://auth.example.org")

    def verified(_action, body):
        email = body.email if hasattr(body, "email") else body["verifier"]
        return identities[email]

    monkeypatch.setattr(neon_identity, "exchange", verified)
    monkeypatch.setattr(auth, "exchange", verified)
    return identities


def managed_pair(
    client, email: str, identities: dict, headers: dict | None = None
) -> dict:
    """Seed an auth stub subject as owner and sign in through the normal OAuth boundary."""
    from app.api.v1 import auth

    subject = uuid4()
    with owner_connection() as connection:
        ensure_neon_auth_stub(connection)
        connection.execute(
            """INSERT INTO neon_auth."user"(id,email,name,"emailVerified","createdAt","updatedAt")
               VALUES(%s,%s,'QA',true,now(),now())""",
            (subject, email),
        )
    identities[email] = dict(
        id=str(subject), email=email, emailVerified=True, name="QA"
    )
    state = secrets.token_urlsafe(32)
    client.cookies.set("dm_oauth", auth.oauth_cookie(state, {"test": "fixture"}))
    response = client.post(
        "/api/v1/auth/google/finish",
        json={"state": state, "verifier": email},
        headers=headers,
    )
    assert response.status_code == 200, ("managed auth finish", response.status_code)
    return response.json()


def managed_google_proof(client, email: str) -> dict[str, str]:
    from app.api.v1 import auth

    state = secrets.token_urlsafe(32)
    client.cookies.set("dm_oauth", auth.oauth_cookie(state, {"test": "fixture"}))
    return {"state": state, "verifier": email}


def managed_signup(client, email: str, identities: dict) -> dict[str, str]:
    pair = managed_pair(client, email, identities)
    return {"Authorization": "Bearer " + pair["access_token"]}


if not os.getenv("TEST_NEON") and not os.getenv("TEST_PHASE_A"):
    os.environ.setdefault("DATABASE_URL", "postgresql://localhost/documind")
else:
    app_url = os.environ.get("DATABASE_URL")
    owner_url = os.environ.get("TEST_OWNER_URL")
    if not app_url or not owner_url:
        raise RuntimeError(
            "Opt-in database tests require DATABASE_URL and TEST_OWNER_URL"
        )
    _validate_disposable_url("DATABASE_URL", app_url)
    _validate_disposable_url("TEST_OWNER_URL", owner_url)
    migration_url = os.environ.setdefault("DATABASE_URL_UNPOOLED", app_url)
    _validate_disposable_url("DATABASE_URL_UNPOOLED", migration_url)
    if os.getenv("MIGRATION_DATABASE_URL"):
        _validate_disposable_url(
            "MIGRATION_DATABASE_URL", os.environ["MIGRATION_DATABASE_URL"]
        )


@pytest.fixture
def test_owner_connection():
    """Owner connection for fixture-only inserts; application behavior stays non-owner."""
    if not os.getenv("TEST_OWNER_URL"):
        pytest.skip("Requires the disposable fixture owner URL")
    with owner_connection() as connection:
        yield connection
