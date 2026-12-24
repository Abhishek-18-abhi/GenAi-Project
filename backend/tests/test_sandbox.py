"""Billing boundary tests use an in-memory repository and never call Razorpay."""

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from app.services import billing_service as billing
from fastapi import HTTPException


class WebhookRepo:
    def __init__(self, uid):
        self.uid = uid
        self.events = {}
        self.payment_calls = 0
        self.states = []
        self.db_uids = []

    async def one(self, query, **params):
        if query.startswith("SELECT * FROM subscriptions"):
            return {"id": "local-sub", "user_id": self.uid}
        if query.startswith("INSERT INTO payment_events"):
            if params["id"] in self.events:
                return None
            self.events[params["id"]] = params["digest"]
            return {"event_id": params["id"]}
        if query.startswith("SELECT digest FROM payment_events"):
            return {"digest": self.events[params["id"]]}
        if query.startswith("INSERT INTO payments"):
            self.payment_calls += 1
            return {"id": "local-payment"}
        raise AssertionError(query)

    async def rows(self, query, **params):
        if "payment_events SET state" in query:
            state = "rejected" if "state='rejected'" in query else "processed"
            self.states.append(state)


@pytest.fixture
def event_repo(monkeypatch):
    uid = uuid4()
    repo = WebhookRepo(uid)

    @asynccontextmanager
    async def fake_db(uid):
        repo.db_uids.append(uid)
        yield repo

    monkeypatch.setattr(billing, "db", fake_db)
    monkeypatch.setattr(billing.cfg, "razorpay_plan_id", "plan_test")
    monkeypatch.setattr(billing.cfg, "razorpay_amount_minor", 9900)
    monkeypatch.setattr(billing.cfg, "razorpay_currency", "INR")
    return uid, repo


def make_event(uid, account=None, amount=9900):
    now = int(datetime.now(timezone.utc).timestamp())
    return {
        "event": "subscription.charged",
        "created_at": now,
        "payload": {
            "subscription": {
                "entity": {
                    "id": "sub_test123",
                    "plan_id": "plan_test",
                    "notes": {"account": str(account or uid)},
                    "current_start": now,
                    "current_end": now + 30 * 86400,
                    "quantity": 1,
                }
            },
            "payment": {
                "entity": {
                    "id": "pay_test123",
                    "amount": amount,
                    "currency": "INR",
                    "status": "captured",
                }
            },
        },
    }


def test_valid_webhook_accepted_once_and_replay_ignored(event_repo):
    uid, repo = event_repo
    event = make_event(uid)
    asyncio.run(billing.process(event, "evt-one", "digest-one"))
    asyncio.run(billing.process(event, "evt-one", "digest-one"))
    assert repo.db_uids == [uid, uid]
    assert repo.payment_calls == 1
    assert repo.states == ["processed"]


def test_invalid_webhook_is_rejected(event_repo):
    uid, repo = event_repo
    asyncio.run(billing.process(make_event(uid, amount=1), "evt-bad", "digest-bad"))
    assert repo.payment_calls == 0
    assert repo.states == ["rejected"]


def test_other_account_webhook_is_rejected(event_repo):
    uid, repo = event_repo
    event = make_event(uid, account=uuid4())
    with pytest.raises(HTTPException) as exc:
        asyncio.run(billing.process(event, "evt-other", "digest-other"))
    assert exc.value.status_code == 403
    assert repo.payment_calls == 0
    assert not repo.events


@pytest.mark.parametrize(
    "account", [None, "", "not-a-uuid", "550e8400-e29b-41d4-a716-446655440000 "]
)
def test_missing_or_malformed_webhook_account_is_rejected_before_database(
    event_repo, account
):
    uid, repo = event_repo
    event = make_event(uid)
    notes = event["payload"]["subscription"]["entity"].setdefault("notes", {})
    if account is None:
        notes.pop("account", None)
    else:
        notes["account"] = account
    with pytest.raises(HTTPException) as exc:
        asyncio.run(billing.process(event, "evt-invalid-account", "digest-invalid"))
    assert exc.value.status_code == 403
    assert repo.db_uids == []
    assert repo.payment_calls == 0
