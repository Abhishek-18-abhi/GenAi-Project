import asyncio
from uuid import uuid4

import httpx
import pytest
from app.services import billing_service as billing
from fastapi import HTTPException
from pydantic import SecretStr


@pytest.mark.parametrize("prefix", ["", "rzp_live_", "other_"])
def test_refuse_non_test_keys(monkeypatch, prefix):
    monkeypatch.setattr(
        billing.cfg, "razorpay_key_id", prefix + uuid4().hex if prefix else ""
    )
    monkeypatch.setattr(billing.cfg, "razorpay_key_secret", SecretStr(uuid4().hex))
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: pytest.fail("network"))
    for task in (billing.test_link(uuid4()), billing.gateway.checkout(uuid4())):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(task)
        assert exc.value.status_code == 503


def test_demo_link(monkeypatch):
    monkeypatch.setattr(billing.cfg, "razorpay_key_id", "rzp_test_" + uuid4().hex)
    monkeypatch.setattr(billing.cfg, "razorpay_key_secret", SecretStr(uuid4().hex))
    uid = uuid4()
    link = {"id": "plink_123", "short_url": "https://rzp.io/demo", "status": "paid"}

    async def post(self, url, json):
        assert url.endswith("/payment_links")
        assert json["amount"] == 100 and not any(json["notify"].values())
        link.update(json)
        return httpx.Response(200, json=link, request=httpx.Request("POST", url))

    async def get(self, url):
        assert url.endswith("/payment_links/plink_123")
        return httpx.Response(200, json=link, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    monkeypatch.setattr(httpx.AsyncClient, "get", get)
    assert asyncio.run(billing.test_link(uid))["id"] == "plink_123"
    assert asyncio.run(billing.test_link(uid, "plink_123")) == {"status": "paid"}
    with pytest.raises(HTTPException) as exc:
        asyncio.run(billing.test_link(uuid4(), "plink_123"))
    assert exc.value.status_code == 404
    link["short_url"] = "https://example.org/"
    with pytest.raises(HTTPException) as exc:
        asyncio.run(billing.test_link(uid))
    assert exc.value.status_code == 502
