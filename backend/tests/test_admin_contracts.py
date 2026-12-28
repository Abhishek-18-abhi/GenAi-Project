"""Contract tests for Phase 1-4 admin mutation endpoints against OpenAPI schema."""

from __future__ import annotations

import json
import os
import re
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

os.environ.setdefault("DATABASE_URL", "postgresql://user:pass@localhost:5432/documind")
os.environ.setdefault("JWT_SECRET", "t" * 40)

from app import main as app_main
from app.api.v1 import (
    admin_phase2,
    admin_phase4,
    admin_plans_v2,
    admin_rbac,
    collaboration,
)
from app.core.security import user as get_current_user
from app.main import app

CONTRACT_PATH = Path(__file__).resolve().parents[2] / "qa" / "contracts" / "admin.json"


def _load_contract() -> dict[str, Any]:
    return json.loads(CONTRACT_PATH.read_text(encoding="utf-8"))


def _resolve_ref(schema: dict[str, Any], root: dict[str, Any]) -> dict[str, Any]:
    ref = schema.get("$ref")
    if not ref:
        return schema
    if not ref.startswith("#/"):
        raise AssertionError(f"Unsupported $ref: {ref}")
    node: Any = root
    for part in ref[2:].split("/"):
        node = node[part]
    return node


def _validate_value(
    value: Any,
    schema: dict[str, Any],
    root: dict[str, Any],
    path: str,
) -> None:
    resolved = _resolve_ref(schema, root)

    if "anyOf" in resolved:
        errors = []
        for option in resolved["anyOf"]:
            try:
                _validate_value(value, option, root, path)
                return
            except AssertionError as exc:
                errors.append(str(exc))
        raise AssertionError(f"{path}: value {value!r} matched none of anyOf: {errors}")

    if "const" in resolved:
        assert value == resolved["const"], f"{path}: expected const {resolved['const']!r}, got {value!r}"

    if "enum" in resolved:
        assert value in resolved["enum"], f"{path}: {value!r} not in enum {resolved['enum']!r}"

    expected_type = resolved.get("type")
    if expected_type == "null":
        assert value is None, f"{path}: expected null, got {type(value).__name__}"
        return
    if expected_type == "boolean":
        assert isinstance(value, bool), f"{path}: expected boolean, got {type(value).__name__}"
        return
    if expected_type == "integer":
        assert isinstance(value, int) and not isinstance(value, bool), (
            f"{path}: expected integer, got {type(value).__name__}"
        )
        if "minimum" in resolved:
            assert value >= resolved["minimum"], f"{path}: {value} < min {resolved['minimum']}"
        if "maximum" in resolved:
            assert value <= resolved["maximum"], f"{path}: {value} > max {resolved['maximum']}"
        return
    if expected_type == "number":
        assert isinstance(value, (int, float)) and not isinstance(value, bool), (
            f"{path}: expected number, got {type(value).__name__}"
        )
        return
    if expected_type == "string":
        assert isinstance(value, str), f"{path}: expected string, got {type(value).__name__}"
        if "minLength" in resolved:
            assert len(value) >= resolved["minLength"], (
                f"{path}: len({value!r}) < minLength {resolved['minLength']}"
            )
        if "maxLength" in resolved:
            assert len(value) <= resolved["maxLength"], (
                f"{path}: len({value!r}) > maxLength {resolved['maxLength']}"
            )
        if "pattern" in resolved:
            assert re.search(resolved["pattern"], value) is not None, (
                f"{path}: {value!r} does not match pattern {resolved['pattern']!r}"
            )
        fmt = resolved.get("format")
        if fmt == "uuid":
            UUID(value)
        elif fmt == "date-time":
            datetime.fromisoformat(value.replace("Z", "+00:00"))
        return
    if expected_type == "array":
        assert isinstance(value, list), f"{path}: expected array, got {type(value).__name__}"
        if "minItems" in resolved:
            assert len(value) >= resolved["minItems"], (
                f"{path}: len {len(value)} < minItems {resolved['minItems']}"
            )
        if "maxItems" in resolved:
            assert len(value) <= resolved["maxItems"], (
                f"{path}: len {len(value)} > maxItems {resolved['maxItems']}"
            )
        item_schema = resolved.get("items")
        if item_schema:
            for idx, item in enumerate(value):
                _validate_value(item, item_schema, root, f"{path}[{idx}]")
        return
    if expected_type == "object":
        assert isinstance(value, dict), f"{path}: expected object, got {type(value).__name__}"
        props = resolved.get("properties", {})
        for req_key in resolved.get("required", []):
            assert req_key in value, f"{path}: missing required key {req_key!r}"
        if resolved.get("additionalProperties") is False:
            unknown = set(value.keys()) - set(props.keys())
            assert not unknown, f"{path}: unexpected extra keys {sorted(unknown)!r}"
        for k, v in value.items():
            if k in props:
                _validate_value(v, props[k], root, f"{path}.{k}")


class _FakeSession:
    def __init__(self, one_handler=None, rows_handler=None):
        self._one_handler = one_handler
        self._rows_handler = rows_handler

    async def one(self, sql: str, **params):
        if self._one_handler:
            return self._one_handler(sql, params)
        return None

    async def rows(self, sql: str, **params):
        if self._rows_handler:
            return self._rows_handler(sql, params)
        return []


def _fake_db_factory(session: _FakeSession):
    @asynccontextmanager
    async def _ctx(_uid=None):
        yield session

    return _ctx


def _mock_owner() -> dict[str, Any]:
    return {
        "id": uuid4(),
        "sid": uuid4(),
        "email": "owner@example.com",
        "name": "Owner User",
        "role": "admin",
        "admin_role": "owner",
    }


def _contract_one_handler(sql: str, params: dict[str, Any]) -> dict[str, Any] | None:
    lower = sql.lower()
    if "dm_revoke_admin" in lower:
        return {"previous_rank": "admin"}
    if "dm_promote_admin" in lower:
        return {"promoted": uuid4()}
    if "select admin_step_up_at" in lower:
        return {"admin_step_up_at": datetime.now(UTC)}
    if "select id, email, role" in lower and "from public.users" in lower:
        return {
            "id": params.get("uid", uuid4()),
            "email": "staff@example.com",
            "role": "admin",
            "admin_role": "admin",
            "suspended": False,
        }
    if "from public.users" in lower and "password_hash" in lower:
        return {
            "password_hash": None,
            "admin_mfa_enabled": False,
            "admin_mfa_secret_enc": None,
            "admin_mfa_recovery_hashes": [],
        }
    if "select admin_mfa_secret_enc" in lower:
        return {"admin_mfa_secret_enc": None}
    if "insert into public.admin_user_notes" in lower:
        return {
            "id": uuid4(),
            "user_id": params.get("uid", uuid4()),
            "author_id": params.get("author_id", uuid4()),
            "body": params.get("body", ""),
            "created_at": datetime.now(UTC).isoformat(),
        }
    if "select id from public.users" in lower:
        return {"id": params.get("uid", uuid4())}
    if "from public.team_inquiries" in lower and "for update" in lower:
        return {
            "id": params.get("iid", uuid4()),
            "user_id": uuid4(),
            "status": "New",
            "workflow_status": "new",
            "handled": False,
            "assigned_to": None,
            "internal_notes": [],
            "response": None,
            "created_at": datetime.now(UTC),
            "sla_due_at": None,
        }
    if "update public.team_inquiries" in lower and "returning" in lower:
        return {
            "id": params.get("iid", uuid4()),
            "user_id": uuid4(),
            "workflow_status": params.get("ws", "in_review"),
            "status": params.get("legacy_status", "Under review"),
            "handled": params.get("handled", False),
            "assigned_to": params.get("assigned_to"),
            "internal_notes": [],
            "response": params.get("response"),
            "created_at": datetime.now(UTC),
            "sla_due_at": params.get("sla_due_at"),
        }
    if "select plan from public.dm_business_accounts()" in lower:
        return {"plan": "Free"}
    if "dm_access(" in lower:
        return {"status": "ok"}
    if "from public.support_tickets" in lower and "for update" in lower:
        return {
            "id": params.get("tid", uuid4()),
            "user_id": uuid4(),
            "status": "open",
            "priority": "normal",
            "assigned_to": None,
            "internal_notes": [],
            "first_response_at": None,
            "created_at": datetime.now(UTC),
            "sla_due_at": None,
        }
    if "update public.support_tickets" in lower and "returning" in lower:
        return {
            "id": params.get("tid", uuid4()),
            "user_id": uuid4(),
            "status": params.get("status", "in_progress"),
            "priority": params.get("priority", "high"),
            "assigned_to": params.get("assigned_to"),
            "internal_notes": [],
            "first_response_at": params.get("first_response_at"),
            "created_at": datetime.now(UTC),
            "updated_at": datetime.now(UTC),
            "sla_due_at": params.get("sla_due_at"),
        }
    if "insert into public.admin_canned_responses" in lower:
        return {
            "id": uuid4(),
            "title": params.get("title"),
            "category": params.get("category"),
            "body": params.get("body"),
            "created_by": params.get("uid"),
            "created_at": datetime.now(UTC).isoformat(),
            "updated_at": datetime.now(UTC).isoformat(),
        }
    if "insert into public.admin_announcements" in lower:
        return {
            "id": uuid4(),
            "title": params.get("title"),
            "body": params.get("body"),
            "severity": params.get("severity"),
            "delivery": params.get("delivery"),
            "audience": params.get("audience"),
            "pinned": params.get("pinned"),
            "starts_at": params.get("starts_at"),
            "ends_at": params.get("ends_at"),
            "archived_at": None,
            "created_by": params.get("uid"),
            "created_at": datetime.now(UTC).isoformat(),
        }
    return {}


@pytest.fixture(autouse=True)
def _setup_app(monkeypatch):
    async def _ready():
        return True

    async def _noop_ip(_request):
        return None

    monkeypatch.setattr(app_main, "runtime_ready", _ready)
    monkeypatch.setattr(app_main, "by_ip", _noop_ip)
    app.dependency_overrides.clear()
    yield
    app.dependency_overrides.clear()


def _format_path(template: str, params: dict[str, Any]) -> str:
    return template.format(**params)


def test_admin_contract_has_all_expected_endpoints():
    contract = _load_contract()
    endpoints = contract["endpoints"]
    assert len(endpoints) == 28
    keys = {(e["method"].upper(), e["path"]) for e in endpoints}
    expected = {
        ("POST", "/api/v1/admin/step-up"),
        ("POST", "/api/v1/admin/team/promote"),
        ("POST", "/api/v1/admin/team/{uid}/revoke-admin"),
        ("PATCH", "/api/v1/admin/team/{uid}/role"),
        ("DELETE", "/api/v1/admin/team/sessions/{sid}"),
        ("POST", "/api/v1/admin/users/{uid}/notes"),
        ("PATCH", "/api/v1/admin/users/{uid}/status"),
        ("PATCH", "/api/v1/admin/users/{uid}/pro-temp"),
        ("POST", "/api/v1/admin/users/{uid}/revoke-sessions"),
        ("POST", "/api/v1/admin/users/{uid}/password-reset"),
        ("POST", "/api/v1/admin/users/{uid}/reveal-email"),
        ("POST", "/api/v1/admin/users/bulk/export"),
        ("POST", "/api/v1/admin/users/bulk/temp-pro"),
        ("PUT", "/api/v1/admin/plans/{plan}/draft"),
        ("POST", "/api/v1/admin/plans/{plan}/preview"),
        ("POST", "/api/v1/admin/plans/{plan}/publish"),
        ("POST", "/api/v1/admin/plans/{plan}/rollback/{version}"),
        ("POST", "/api/v1/admin/subscriptions/{uid}/extend"),
        ("POST", "/api/v1/admin/subscriptions/{uid}/revoke"),
        ("PATCH", "/api/v1/admin/inquiries/{iid}/workflow"),
        ("POST", "/api/v1/admin/inquiries/{iid}/approve-grant"),
        ("PATCH", "/api/v1/admin/tickets/{tid}/workflow"),
        ("POST", "/api/v1/admin/canned-responses"),
        ("PATCH", "/api/v1/admin/canned-responses/{cid}"),
        ("DELETE", "/api/v1/admin/canned-responses/{cid}"),
        ("POST", "/api/v1/admin/announcements/v2"),
        ("PATCH", "/api/v1/admin/announcements/v2/{aid}"),
        ("POST", "/api/v1/admin/announcements/v2/{aid}/archive"),
    }
    assert keys == expected


@pytest.mark.parametrize(
    "entry",
    _load_contract()["endpoints"],
    ids=lambda e: f"{e['method']} {e['path']}",
)
def test_admin_endpoint_matches_openapi_schema(entry: dict[str, Any]):
    openapi = app.openapi()
    paths = openapi["paths"]
    path = entry["path"]
    method = entry["method"].lower()

    assert path in paths, f"Path {path!r} missing from OpenAPI schema"
    assert method in paths[path], f"Method {method.upper()} missing for {path!r}"

    operation = paths[path][method]
    body = entry["body"]
    request_body = operation.get("requestBody")

    if body is None:
        assert not request_body or not request_body.get("required", False), (
            f"{method.upper()} {path}: OpenAPI marks requestBody required, fixture is null"
        )
        return

    assert request_body is not None, (
        f"{method.upper()} {path}: fixture supplies body but OpenAPI has no requestBody"
    )
    json_schema = request_body["content"]["application/json"]["schema"]
    _validate_value(body, json_schema, openapi, f"{method.upper()} {path}")


@pytest.mark.parametrize(
    "entry",
    _load_contract()["endpoints"],
    ids=lambda e: f"{e['method']} {e['path']}",
)
def test_admin_endpoint_unauthenticated_returns_401(entry: dict[str, Any]):
    client = TestClient(app)
    url = _format_path(entry["path"], entry.get("sample_path_params") or {})
    kwargs = {"json": entry["body"]} if entry["body"] is not None else {}
    resp = client.request(entry["method"], url, **kwargs)
    assert resp.status_code == 401, (
        f"{entry['method']} {url}: expected 401 unauthenticated, got {resp.status_code}: {resp.text}"
    )


@pytest.mark.parametrize(
    "entry",
    _load_contract()["endpoints"],
    ids=lambda e: f"{e['method']} {e['path']}",
)
def test_admin_endpoint_valid_fixture_never_returns_422(
    entry: dict[str, Any], monkeypatch
):
    fake_db = _fake_db_factory(_FakeSession(one_handler=_contract_one_handler))
    for module in (admin_rbac, admin_phase2, admin_plans_v2, admin_phase4, collaboration):
        monkeypatch.setattr(module, "db", fake_db)

    app.dependency_overrides[get_current_user] = _mock_owner
    client = TestClient(app)
    url = _format_path(entry["path"], entry.get("sample_path_params") or {})
    kwargs = {"json": entry["body"]} if entry["body"] is not None else {}
    resp = client.request(entry["method"], url, **kwargs)
    assert resp.status_code != 422, (
        f"{entry['method']} {url}: valid contract fixture failed with 422: {resp.text}"
    )
