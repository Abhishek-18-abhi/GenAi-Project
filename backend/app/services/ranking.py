"""Fuse retrieval ranks and rescore query-focused windows, preserving source offsets."""

import re
from collections import Counter
from math import log

from .embeddings import embed

STOP = frozenset(
    """a an and are as at be been by can could did do does for from had has have how i in into
is it its me my of on or please show tell that the their this to was were what when where which who why will
with would you your about according document documents pdf given explain describe list give""".split()
)


def tokens(text):
    return re.findall(r"[^\W_]+", text.casefold())


def terms(text):
    return list(
        dict.fromkeys(
            t for t in tokens(text) if t not in STOP and (len(t) > 1 or t.isdigit())
        )
    )[:32]


def lexical_query(question):
    return " OR ".join('"' + word + '"' for word in terms(question))


def fuse(dense, sparse, limit=12):
    """Reciprocal Rank Fusion with k=60. Never combine incomparable raw scores."""
    rows = {}
    for ranking in (dense, sparse):
        for rank, row in enumerate(ranking, 1):
            target = rows.setdefault(row["id"], dict(row, rrf=0.0))
            target["rrf"] += 1 / (60 + rank)
    return sorted(rows.values(), key=lambda r: (-r["rrf"], str(r["id"])))[:limit]


def focus(text, weights):
    """Choose a contiguous excerpt, favoring adjacent hits over isolated mentions."""
    sentences = list(re.finditer(r"[^\n.!?]+(?:[.!?]+|$|\n)|[.!?]+", text))
    best = (-1, 0, 0)
    for item in sentences:
        start, end = item.span()
        for left in range(start, end, 400):
            right = min(end, left + 640)
            found = set(tokens(text[left:right])) & weights.keys()
            score = sum(weights[w] for w in found)
            if score > best[0]:
                best = (score, left, right)
    _, left, right = best
    # Keep a table's column headings and short neighboring context with the row.
    first = text.rfind("\n", 0, left) + 1
    last = text.find("\n", left)
    line = text[first : last if last >= 0 else len(text)]
    if " :: " in line and "|" in line and len(line) <= 820:
        left, right = first, first + len(line)
    elif right - left < 220:
        sentence = text[left:right].strip()
        complete = (
            sentence.endswith((".", "!", "?"))
            and len(sentence) >= 24
            and sentence[:1].isupper()
        )
        if not complete:
            left = max(0, left - 160)
            right = min(len(text), right + 200)
    value = text[left:right]
    left += len(value) - len(value.lstrip())
    return left, value.strip()


def rerank(question, vector, rows, minimum, threshold, limit=5):
    if not rows:
        return []
    words = terms(question)
    identifiers = set(re.findall(r"\b[a-z]{1,12}[-_]\d+\b", question.casefold()))
    counts = Counter(w for r in rows for w in set(tokens(r["content"])) if w in words)
    weights = {w: 1 + log((len(rows) + 1) / (1 + counts[w])) for w in words}
    excerpts = [focus(r["content"], weights) for r in rows]
    # BGE uses a short passage on the second pass, independent of the stored chunk mean.
    vectors = embed([value for _, value in excerpts])
    ranked = []
    for row, (offset, value), other in zip(rows, excerpts, vectors, strict=True):
        similarity = sum(x * y for x, y in zip(vector, other, strict=True))
        available = set(tokens(value))
        coverage = sum(weight for w, weight in weights.items() if w in available) / (
            sum(weights.values()) or 1
        )
        if identifiers and not identifiers.issubset(
            set(re.findall(r"\b[a-z]{1,12}[-_]\d+\b", value.casefold()))
        ):
            continue
        if any(w.isdigit() and w not in available for w in words):
            continue
        phrase = len(words) > 1 and " ".join(words) in " ".join(tokens(value))
        affinity = 0.74 * similarity + 0.26 * (row["score"] or 0)
        relevance = (
            0.66 * affinity + 0.25 * coverage + 0.05 * phrase + 0.04 * row["rrf"] * 30.5
        )
        if (
            not words
            or relevance < threshold
            or (affinity < minimum and coverage < 0.99)
        ):
            continue
        # An entity match alone is weak evidence when other query terms are absent.
        if coverage < 0.98 and affinity < 0.63:
            continue
        if coverage < 0.35 and affinity < 0.72:
            continue
        ranked.append(dict(row, excerpt=value, offset=offset, relevance=relevance))
    seen = set()
    result = []
    for row in sorted(ranked, key=lambda r: -r["relevance"]):
        key = (row["document_id"], row["page"])
        if key in seen:
            continue
        seen.add(key)
        result.append(row)
        if len(result) == limit:
            break
    return result
