"""Validate labels, fixture structure, scoring boundaries and comparison integrity."""

import json
from collections import Counter
from pathlib import Path

import pymupdf
import pytest
from benchmark.corpus import BOOKS, cases, generate
from benchmark.holdout import HOLDOUT
from benchmark.metrics import aggregate, display, report, score, supports
from benchmark.run import CURRENT, publish_report


@pytest.mark.parametrize("books", [BOOKS, HOLDOUT])
def test_generated_cases(tmp_path, books):
    generate(tmp_path, books)
    records = list(cases(books))
    assert not BOOKS.keys() & HOLDOUT.keys()
    assert len({c["question"] for c in cases(BOOKS | HOLDOUT)}) == 104
    n = len(books) * 8
    assert len(records) == len(set(c["id"] for c in records)) == n
    assert len({c["question"] for c in records}) == n
    assert Counter(c["kind"] for c in records) == (
        {
            "prose": 22,
            "table": 8,
            "scan": 6,
            "missing": 12,
        }
        if books is BOOKS
        else {"prose": 22, "table": 10, "scan": 10, "missing": 14}
    )
    assert sum(c["library"] for c in records) == n // 2
    assert len(list(tmp_path.glob("*.pdf"))) == len(books)
    for case in records:
        if not case["page"]:
            assert not case["evidence"]
            continue
        index = case["page"] - 1
        body = books[case["document"]][index][2]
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
                assert all(
                    term in " ".join(page.get_text().split())
                    for term in case["evidence"]
                )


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


def test_split_report(tmp_path, capsys):
    rows = list(cases(BOOKS | HOLDOUT))
    (tmp_path / "pdf").mkdir()
    (tmp_path / "pdf" / "questions.json").write_text(json.dumps(rows))
    for version in CURRENT:
        entries = [
            dict(
                id=c["id"], retrieved=[], citations=[], missing=True, answer="No answer"
            )
            for c in rows
        ]
        (tmp_path / (version + ".jsonl")).write_text(
            "\n".join(map(json.dumps, entries))
        )
    out = tmp_path / "expanded"
    publish_report(tmp_path, out, True)
    output = capsys.readouterr().out
    for expected in (
        "26/26",
        "14/14",
        "12/12",
        "Holdout",
        "Development",
        "03caea4",
        "7efe3c3",
    ):
        assert expected in output
    html = (out / "comparison.html").read_text(encoding="utf8")
    assert html.count("data-set=") == 3
    assert 'data-set="Holdout"' in html and 'data-set="Development"' in html
    assert html.count('data-split="Holdout"') == 56
    assert html.count('data-split="Development"') == 48
    assert "13 synthetic PDFs" in html and "03caea4" in html


def test_visible_answer_is_independent_of_page_support():
    case = dict(document="memo", page=1, evidence=["2", "days"])
    result = dict(
        retrieved=[["memo.pdf", 1]],
        citations=[dict(document="memo.pdf", page=1, snippet="Allow 2 days")],
        missing=False,
    )
    partial = score(case, dict(result, answer="Allow days [2]"))
    assert partial["covered"] and not partial["visible"]
    assert score(case, dict(result, answer="Allow 2\ndays [1]"))["visible"]


def test_saved_expanded_report_is_reproducible(tmp_path):
    """Re-score every published trace without downloading weights or contacting Neon."""
    saved = Path(__file__).resolve().parents[1] / "benchmark" / "expanded"
    rows = json.loads((saved / "cases.json").read_text(encoding="utf8"))
    questions = list(cases(BOOKS | HOLDOUT))
    (tmp_path / "pdf").mkdir()
    (tmp_path / "pdf" / "questions.json").write_text(
        json.dumps(questions), encoding="utf8"
    )
    for version in CURRENT:
        traces = []
        for row in rows:
            trace = dict(row[version])
            trace.pop("score")
            assert trace["missing"] == (
                trace["answer"].strip() == "I could not find that in the document."
            )
            traces.append(json.dumps(trace))
        (tmp_path / (version + ".jsonl")).write_text("\n".join(traces), encoding="utf8")
    out = tmp_path / "out"
    publish_report(tmp_path, out, True)
    # Only the historical comparison was generated from the published trace pair.
    current, marker, comparison = (saved / "report.md").read_text(
        encoding="utf8"
    ).partition("</summary>\n\n")
    assert marker and "## Current main" in current
    assert comparison == (out / "report.md").read_text(encoding="utf8") + "\n</details>\n"
    for name in ("cases.json", "comparison.html"):
        assert (out / name).read_text(encoding="utf8") == (saved / name).read_text(
            encoding="utf8"
        )
