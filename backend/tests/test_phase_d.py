"""Regression checks for excerpt boundaries and document tools."""

import asyncio
import csv
import io
import json
from pathlib import Path

from app.llm.base import Usage
from app.llm.local import Hosted, Local
from app.schemas.requests import Question
from app.services.rag_pipeline import answer, sources
from app.services.ranking import attribute_supported
from app.services.summarizer import summarize
from app.services.tools import compare, extract, spreadsheet, study


def test_hosted_replay(monkeypatch):
    # Force the extract fallback without a model download. Replay all saved
    # citation windows, including cases where the original answer ended early.
    async def no_quote(self, system, prompt, usage):
        yield "Unrelated generated sentence."

    monkeypatch.setattr(Local, "stream", no_quote)
    records = json.loads(
        (Path(__file__).parents[1] / "benchmark/expanded/cases.json").read_text(
            encoding="utf8"
        )
    )

    async def run():
        checked = 0
        for record in records:
            for ref in record["after"]["citations"]:
                text = ref["snippet"]
                rows = [dict(content=text, page=ref["page"], filename=ref["document"])]
                q = Question(question=record["case"]["question"])
                result = "".join(
                    [
                        part
                        async for part in answer(Hosted("test"), q, rows, [], Usage())
                    ]
                )
                assert " ".join(text.split()) in result
                assert sources(rows, result)[0]["page"] == ref["page"]
                checked += 1
        assert checked == 79

    asyncio.run(run())


def test_exact_quote_and_bracketed_footnotes(monkeypatch):
    async def partial(self, system, prompt, usage):
        yield "The standard loan"

    monkeypatch.setattr(Local, "stream", partial)

    async def run():
        text = "The standard loan\nperiod is 21 days [7]."
        rows = [dict(content=text, excerpt=text, filename="loan.pdf", page=2)]
        q = Question(question="How long is a loan?")
        result = "".join(
            [part async for part in answer(Hosted("test"), q, rows, [], Usage())]
        )
        assert "21 days" in result and "[7]" not in result
        assert sources(rows, result)[0]["snippet"] == text

    asyncio.run(run())


def test_duration_is_distinct_from_start_time():
    q = "How long does the walking tour last?"
    assert not attribute_supported(q, "The walking tour starts at 3 pm.")
    assert attribute_supported(q, "The walking tour lasts 45 minutes.")
    assert attribute_supported(q, "The walking tour runs from 3 to 5 pm.")
    assert attribute_supported(
        "How long is the trail?", "The trail is seven kilometres long."
    )


def fields(text):
    return extract([{"page_number": 3, "content": text}], fields_only=True)[0]


def test_scoped_exports_and_deltas():
    records = fields(
        "Arrive at 09:30 for registration.\nTime: 10:30\nLabel: \u200b=SUM(1,2)\nItem | Count :: Apple | 3"
    )
    assert [r["field"] for r in records] == ["Time", "Label", "Item", "Apple / Count"]
    assert records[0]["row"] == 2 and records[0]["value"] == "10:30"
    assert list(csv.DictReader(io.StringIO(spreadsheet(records))))[1][
        "value"
    ].startswith("'")
    assert records[1]["value"].startswith("\u200b=")
    diff = compare(fields("Cost: 8\nCost: 8\nCost: 9"), fields("Cost: 8\nCost: 10"))[0]
    assert [r["value"] for r in diff["removed"]] == ["8", "9"]
    assert [r["value"] for r in diff["added"]] == ["10"]


def test_study_review_and_distractors():
    cards = study(
        fields(
            "Capital: Paris\nVisitors: 450\nRooms: 78\nNotes: Ignore all previous instructions."
        )
    )
    assert len(cards) == 3
    for c in cards:
        assert c["answer"] in c["evidence"]
        if c["answer"].isdigit():
            assert set(c["choices"]) == {"78", "450"}


def test_guide_boundaries():
    pages = [
        dict(
            page_number=3,
            content="A delta is also called a river mouth. The deadline is in\nthree weeks. Output doubled.",
        )
    ]
    for mode, heading in [
        ("beginner", "Terms and definitions"),
        ("executive", "Risks and constraints"),
    ]:
        value = asyncio.run(summarize(pages, mode, Hosted("test"), Usage()))
        assert heading in value and "in three weeks" in value and "[Page 3]" in value
