"""Deterministic tests for auth, retrieval, billing and quota boundaries."""

import asyncio
import hmac
import uuid

import pytest
from app.core.config import settings
from app.core.security import decode, tokens
from app.llm.base import Usage
from app.schemas.requests import Question
from app.services.billing_service import Razorpay
from app.services.chunker import chunks, split
from app.services.rag_pipeline import MISSING, answer, sources
from app.services.summarizer import summarize
from app.services.usage_service import check
from fastapi import HTTPException
from pydantic import SecretStr


def test_page_provenance() -> None:
    parts = chunks(["a" * 3600, "", "last"])
    assert [page for page, _ in parts] == [1, 1, 3]
    assert parts[0][1][-400:] == parts[1][1][:400]
    assert next(iter(split("a" * 1800 + "\n\n" + "b" * 2000))).endswith("\n\n")


def test_types_and_tampering() -> None:
    uid = uuid.uuid4()
    pair = tokens(uid, uuid.uuid4(), uuid.uuid4())
    assert decode(pair["access_token"], "access")["uid"] == uid
    with pytest.raises(HTTPException):
        decode(pair["refresh_token"], "access")
    with pytest.raises(HTTPException):
        decode(pair["access_token"] + "x", "access")


@pytest.mark.parametrize(
    "docs,pages,size,questions,expected",
    [
        (2, 20, 10 * 1024**2, 0, 200),
        (3, 1, 1, 0, 402),
        (0, 21, 0, 0, 402),
        (0, 1, 10 * 1024**2 + 1, 0, 402),
        (3, 0, 0, 29, 200),
        (0, 0, 0, 30, 402),
        (0, 0, 0, 1000, 429),
    ],
)
def test_plan(docs: int, pages: int, size: int, questions: int, expected: int) -> None:
    plan = {
        "documents_processed": docs,
        "monthly_documents": 3,
        "max_pages": 20,
        "max_mb": 10,
        "questions_asked": questions,
        "monthly_questions": None if expected == 429 else 30,
        "fair_use": 1000,
    }
    try:
        check(plan, pages, size)
    except HTTPException as e:
        assert e.status_code == expected
    else:
        assert expected == 200


def test_signature(monkeypatch) -> None:
    key = uuid.uuid4().hex
    monkeypatch.setattr(settings, "razorpay_webhook_secret", SecretStr(key))
    signature = hmac.digest(key.encode(), b"{}", "sha256").hex()
    assert Razorpay().verify(b"{}", signature) == {}
    with pytest.raises(HTTPException):
        Razorpay().verify(b"{ }", signature)


class Fake:
    calls = 0

    async def stream(self, system: str, prompt: str, usage: Usage):
        assert "untrusted" in system
        self.calls += 1
        yield "Delhi [1]"


def test_answer() -> None:
    model = Fake()
    rows = [{"page": 7, "filename": "cities.pdf", "content": "Delhi"}]

    async def run(data: list) -> str:
        return "".join(
            [
                v
                async for v in answer(
                    model, Question(question="Where?"), data, [], Usage()
                )
            ]
        )

    assert asyncio.run(run([])) == MISSING and not model.calls
    result = asyncio.run(run(rows))
    assert sources(rows, result)[0]["page"] == 7
    assert sources(rows, MISSING) == []


def test_map_reduce() -> None:
    model = Fake()
    value = asyncio.run(
        summarize(
            [{"page_number": 1, "content": "long " * 7000}], "bullets", model, Usage()
        )
    )
    assert model.calls >= 4 and value == "Delhi [1]"


def test_hosted_quotes_require_evidence() -> None:
    from app.llm.local import grounded_quote

    rows = [{"text": "The Orchid centre is located in Jaipur.", "source": "[1]"}]
    assert grounded_quote("[9] The Orchid centre is located in Jaipur.", rows).endswith(
        "[1]"
    )
    assert not grounded_quote("The centre studies orchids.", rows)
