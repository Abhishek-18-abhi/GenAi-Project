"""Validate labels, fixture structure, scoring boundaries and comparison integrity."""

import json
from collections import Counter

import pymupdf
import pytest
from benchmark.corpus import BOOKS, cases, generate
from benchmark.metrics import aggregate, display, report, score, supports


def test_generated_cases(tmp_path):
    generate(tmp_path)
    records = list(cases())
    assert len(records) == len(set(c["id"] for c in records)) == 48
    assert len({c["question"] for c in records}) == 48
    assert Counter(c["kind"] for c in records) == {
        "prose": 22,
        "table": 8,
        "scan": 6,
        "missing": 12,
    }
    assert sum(c["library"] for c in records) == 24
    assert len(list(tmp_path.glob("*.pdf"))) == 6
    for case in records:
        if not case["page"]:
            assert not case["evidence"]
            continue
        index = case["page"] - 1
        body = BOOKS[case["document"]][index][2]
        content = (
            body if isinstance(body, str) else " ".join(" ".join(row) for row in body)
        )
        assert all(term in content for term in case["evidence"])
        with pymupdf.open(tmp_path / (case["document"] + ".pdf")) as doc:
            assert len(doc) == 3
            page = doc[index]
            if case["kind"] == "scan":
                assert not page.get_text() and page.get_images()
            else:
                assert all(term in page.get_text() for term in case["evidence"])


def test_citation_matching():
    case = dict(document="notes", page=2, evidence=["bird", "37"])
    ref = dict(document="notes.pdf", page=2, snippet="BIRD\ncount 37.")
    assert supports(case, ref)
    for invalid in [
        dict(document="other.pdf"),
        dict(page=3),
        dict(snippet="37"),
        dict(snippet="bird 370"),
    ]:
        assert not supports(case, ref | invalid)
    out = dict(
        retrieved=[["other.pdf", 2], ["notes.pdf", 2]],
        missing=False,
        citations=[ref, ref | dict(page=3)],
    )
    hit = score(case, out)
    assert not hit["top1"] and hit["top5"] and hit["covered"]
    miss = score(case, dict(retrieved=[], missing=True, citations=[]))
    negative = dict(case, page=None, evidence=[])
    no_answer = score(negative, dict(retrieved=[], missing=True, citations=[]))
    wrong = score(negative, out)
    totals = aggregate([hit, miss, no_answer, wrong])
    assert totals["Citation accuracy"] == (1, 4)
    assert totals["Citation coverage"] == (1, 2)
    assert totals["Retrieval hit@5"] == (1, 2)
    assert totals["Not-found accuracy"] == (1, 2)
    assert totals["False abstentions (lower is better)"] == (1, 2)
    assert display((0, 0)) == "N/A"
    assert not score(negative, dict(out, missing=True))["abstained"]


def test_missing_results_cannot_pass(tmp_path):
    (tmp_path / "pdf").mkdir()
    (tmp_path / "pdf" / "questions.json").write_text(json.dumps(list(cases())))
    (tmp_path / "before.jsonl").write_text("")
    with pytest.raises(ValueError, match="Incomplete"):
        report(tmp_path, tmp_path / "results")


def test_report_comparison_and_html_escape(tmp_path, capsys):
    from benchmark.viewer import render

    generate(tmp_path / "pdf")
    rows = list(cases())
    invalid = "<img src=x onerror=alert(1)>"
    entries = [
        dict(id=c["id"], retrieved=[], missing=True, answer=invalid, citations=[])
        for c in rows
    ]
    for name in ("before", "after"):
        (tmp_path / (name + ".jsonl")).write_text(
            "\n".join(map(json.dumps, entries)), encoding="utf8"
        )
    report(tmp_path, tmp_path / "results")
    printed = capsys.readouterr().out
    assert "12/12 (100.0%)" in printed and "36/36 (100.0%)" in printed
    records = json.loads(
        (tmp_path / "results" / "cases.json").read_text(encoding="utf8")
    )
    html = render(records)
    assert html.count("<details ") == 48 and invalid not in html and "&lt;img " in html
