"""Strict document, page and evidence scoring independent of generation."""

import json
import re
from pathlib import Path


def supports(case, ref):
    if (
        case["page"] is None
        or ref["document"] != case["document"] + ".pdf"
        or ref["page"] != case["page"]
    ):
        return False
    return matches(case, ref["snippet"])


def matches(case, text):
    snippet = " ".join(text.casefold().split())
    return all(
        re.search(r"(?<!\w)" + re.escape(term.casefold()) + r"(?!\w)", snippet)
        for term in case["evidence"]
    )


def score(case, result):
    expected = [case["document"] + ".pdf", case["page"]]
    positive = case["page"] is not None
    ranks = result["retrieved"]
    refs = result["citations"]
    correct = sum(supports(case, r) for r in refs)
    # Strip reference numbers so a citation like [2] cannot supply the answer "2".
    answer = re.sub(r"\[\d+\]", "", result.get("answer", ""))
    visible = positive and matches(case, answer)
    return dict(
        visible=visible,
        top1=positive and expected in ranks[:1],
        top5=positive and expected in ranks[:5],
        correct=correct,
        cited=len(refs),
        covered=positive and correct > 0,
        abstained=result["missing"] and not refs,
        positive=positive,
    )


def aggregate(rows):
    if not rows:
        raise ValueError("Empty evaluation")
    positives = [r for r in rows if r["positive"]]
    negatives = [r for r in rows if not r["positive"]]
    return {
        "Retrieval hit@1": (sum(r["top1"] for r in rows), len(positives)),
        "Retrieval hit@5": (sum(r["top5"] for r in rows), len(positives)),
        "Citation accuracy": (
            sum(r["correct"] for r in rows),
            sum(r["cited"] for r in rows),
        ),
        "Citation coverage": (sum(r["covered"] for r in rows), len(positives)),
        "Answer evidence match": (sum(r["visible"] for r in positives), len(positives)),
        "Not-found accuracy": (sum(r["abstained"] for r in negatives), len(negatives)),
        "False abstentions (lower is better)": (
            sum(r["abstained"] for r in positives),
            len(positives),
        ),
    }


def percent(pair):
    n, d = pair
    return 100 * n / d if d else None


def display(pair):
    n, d = pair
    return f"{n}/{d} ({percent(pair):.1f}%)" if d else "N/A"


def comparison(records):
    totals = {
        v: aggregate([r[v]["score"] for r in records]) for v in ("before", "after")
    }
    lines = [
        "| Metric | Before | After | Change (percentage points) |",
        "|---|---:|---:|---:|",
    ]
    for label, base in totals["before"].items():
        now = totals["after"][label]
        delta = f"{percent(now) - percent(base):+.1f}" if base[1] and now[1] else "N/A"
        lines.append(f"| {label} | {display(base)} | {display(now)} | {delta} |")
    return lines


def report(work: Path, out: Path, *, revisions=None, holdout=None):
    cases = json.loads((work / "pdf" / "questions.json").read_text(encoding="utf8"))
    ids = [c["id"] for c in cases]
    if len(set(ids)) != len(ids):
        raise ValueError("Duplicate question")
    records = [dict(case=c) for c in cases]
    if holdout:
        for c in cases:
            c["split"] = "Holdout" if c["document"] in holdout else "Development"
    for version in ("before", "after"):
        results = [
            json.loads(line)
            for line in (work / (version + ".jsonl"))
            .read_text(encoding="utf8")
            .splitlines()
        ]
        if [r["id"] for r in results] != ids:
            raise ValueError("Incomplete or misaligned results")
        for record, result in zip(records, results, strict=True):
            record[version] = dict(result, score=score(record["case"], result))
    before, after = (
        (revisions["before"][:7], revisions["after"][:7])
        if revisions
        else ("64ffb45", "30136f9")
    )
    lines = [
        "# DocuMind retrieval evaluation",
        "",
        f"{len(cases)} questions across {len(set(c['document'] for c in cases))} synthetic PDFs. Phase A ({before}) compared with Phase B ({after}).",
        "",
        *comparison(records),
    ]
    if holdout:
        lines += [
            "",
            "Library searches use all 13 documents. The holdout was written after both revisions were frozen. Its questions measure generalization to fresh synthetic examples. The development questions informed the retrieval changes. Citation scoring checks quoted evidence and page identity. Answer evidence match checks the displayed text for all expected fragments after removing citation numbers. Valid paraphrases can fail this check. Neither measure establishes the truth of every claim.",
        ]
        for split in ("Holdout", "Development"):
            subset = [r for r in records if r["case"]["split"] == split]
            lines += [
                "",
                f"## {split} · {len(subset)} questions",
                "",
                *comparison(subset),
            ]
    lines += [
        "",
        "## Results by question type",
        "",
        "| Group | Questions | Hit@1 before | Hit@1 after | Citation coverage before | Citation coverage after |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for group in ["prose", "table", "scan", "document", "library"]:
        subset = [
            r
            for r in records
            if r["case"]["page"]
            and group
            in (r["case"]["kind"], "library" if r["case"]["library"] else "document")
        ]
        a, b = [aggregate([r[v]["score"] for r in subset]) for v in ("before", "after")]
        lines.append(
            f"| {group} | {len(subset)} | {display(a['Retrieval hit@1'])} | {display(b['Retrieval hit@1'])} | {display(a['Citation coverage'])} | {display(b['Citation coverage'])} |"
        )
    lines += ["", "## Phase B misses and extra citations", ""]
    for record in records:
        r = record["after"]["score"]
        errors = []
        if r["positive"]:
            if not r["top1"]:
                errors.append(
                    "wrong first page" if r["top5"] else "expected page absent"
                )
            if not r["covered"]:
                errors.append("no supporting citation")
            if not r["visible"] and r["covered"]:
                errors.append("cited evidence missing from answer text")
            if r["abstained"]:
                errors.append("false abstention")
        elif not r["abstained"]:
            errors.append("answered without evidence")
        if r["cited"] > r["correct"]:
            errors.append("unsupported citation")
        if errors:
            lines.append(
                f"- {record['case']['id']} — {record['case']['question']} ({', '.join(errors)})"
            )
    lines += [
        "",
        "See [scoring rules](../README.md) and [question-level results](cases.json).",
        "",
    ]
    out.mkdir(exist_ok=True, parents=True)
    (out / "cases.json").write_text(
        json.dumps(records, ensure_ascii=False, indent=2) + "\n", encoding="utf8"
    )
    (out / "report.md").write_text("\n".join(lines), encoding="utf8")
    print("\n".join(lines[: lines.index("## Results by question type")]))
