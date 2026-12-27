"""Fuse retrieval ranks and rescore query-focused windows, preserving source offsets."""

import hashlib
import re
from collections import Counter
from math import log

from ..core.config import settings
from . import query_cache
from .embeddings import embed
from .untrusted import screened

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


def bounds(question):
    match = re.search(
        r"\bat least\s+[$]?(\d[\d,]*)\s*(?:but|and)?\s*less than\s+[$]?(\d[\d,]*)\b",
        question,
        re.I,
    )
    if match:
        return tuple(n.replace(",", "") for n in match.groups())


def range_focus(content, question, pair):
    ignore = STOP | set(
        "at least but less than table tax amount appears shown value range income taxable row column".split()
    )
    field = {w for w in tokens(question) if not w.isdigit() and w not in ignore}
    for line in re.finditer(r"^.+? :: .+$", content, re.M):
        header, values = line[0].split(" :: ", 1)
        columns = [set(tokens(s)) for s in header.split("|")]
        cells = [s.strip().replace(",", "").lstrip("$") for s in values.split("|")]
        if len(columns) != len(cells) or len(cells) < 3 or tuple(cells[:2]) != pair:
            continue
        if not {"at", "least"} <= columns[0] or not {"less", "than"} <= columns[1]:
            continue
        matches = [i for i, c in enumerate(columns) if field and field <= c]
        if len(matches) == 1 and cells[matches[0]].isdigit():
            return line.start(), line[0]
    return 0, ""


def lexical_query(question):
    pair = bounds(question)
    if pair and all(len(n) <= 15 for n in pair):
        return " OR ".join('"' + n + '"' for n in (pair[1], f"{int(pair[1]):,}"))
    return " OR ".join('"' + word + '"' for word in terms(question))


def fuse(dense, sparse, limit=12):
    """Reciprocal Rank Fusion with k=60. Never combine incomparable raw scores."""
    rows = {}
    for ranking in (dense, sparse):
        seen = set()
        for row in ranking:
            if row["id"] in seen:
                continue
            seen.add(row["id"])
            rank = len(seen)
            target = rows.setdefault(row["id"], dict(row, rrf=0.0))
            target["rrf"] += 1 / (60 + rank)
    return sorted(rows.values(), key=lambda r: (-r["rrf"], str(r["id"])))[:limit]


def concepts(text):
    """Normalize simple English plurals for matching only. Keep source text intact."""
    return {singular(w) for w in tokens(text)}


def singular(w):
    if (
        len(w) >= 4
        and w.isascii()
        and w.isalpha()
        and w.endswith("s")
        and not w.endswith(("ss", "us", "is", "ics"))
    ):
        return w[:-3] + "y" if w.endswith("ies") and len(w) > 5 else w[:-1]
    return w


def focus(text, weights):
    """Find the shortest supporting span within three adjacent sentences."""
    units = []
    best = (-1, 0)
    bounds = (0, 0)
    # Soft wraps in prose must not cut off the value following a matching field.
    lines = list(re.finditer(r"[^\n\f]+", text))
    spans = []
    for line in lines:
        table = " :: " in line[0] and "|" in line[0]
        if (
            spans
            and not table
            and not spans[-1][2]
            and line.start() <= spans[-1][1] + 2
            and not text[: spans[-1][1]].rstrip().endswith((".", "!", "?"))
            and (line[0][:1].islower() or spans[-1][1] - spans[-1][0] >= 35)
        ):
            spans[-1] = spans[-1][0], line.end(), False
        else:
            spans.append((line.start(), line.end(), table))
    previous_end = 0
    for base, stop, table in spans:
        if table or "\f" in text[previous_end:base]:
            units.clear()
        previous_end = stop
        pattern = r".+" if table else r".+?(?:[.!?]+(?=\s|$)|$)"
        for sentence in re.finditer(pattern, text[base:stop], re.DOTALL):
            start = base + sentence.start()
            end = base + sentence.end()
            if not screened(sentence[0]):
                units.clear()
                continue
            for left in range(start, end, 400):
                right = min(end, left + (820 if table else 640))
                found = concepts(text[left:right]) & weights.keys()
                units.append((left, found))
                units = units[-3:]
                hits = set()
                for begin, matched in reversed(units):
                    if right - begin > 820:
                        break
                    hits.update(matched)
                    if not matched and begin != left:
                        continue
                    score = (sum(weights[w] for w in sorted(hits)), begin - right)
                    if score > best and hits:
                        best = score
                        bounds = begin, right
                if right == end:
                    break
        if table:
            units.clear()
    if best[0] < 0:
        # Keep a semantic candidate for questions with no literal matches.
        return 0, text[:640].rstrip()
    left, right = bounds
    value = text[left:right]
    return left + len(value) - len(value.lstrip()), value.strip()


_PRICE = re.compile(r"[$€£¥₹]\s*\d|\d\s*(?:usd|inr|eur|dollars?|rupees?)\b", re.I)


def attribute_supported(question, passage):
    """A subject match is insufficient when the requested field is absent."""
    query = concepts(question)
    evidence = concepts(passage)
    if "example" in query and (
        "example" not in evidence and not _PRICE.search(passage)
    ):
        return False
    if {"taxable", "income"} <= query and not (
        {"taxable", "income"} <= evidence and _PRICE.search(passage)
    ):
        return False
    if "how deep" in question.casefold() and not re.search(r"\d", passage):
        return False
    # A start time alone does not establish elapsed time.
    if re.search(
        r"\b(duration|how long\b.*?\b(?:last|take|valid|remain|dry|wait|expire|stay|used))\b",
        question,
        re.I,
    ):
        if not (
            re.search(
                r"\b(?:seconds?|minutes?|hours?|days?|weeks?|months?|years?|secs?|mins?|hrs?|overnight|until|indefinitely|duration)\b|\b\d+(?:s|m|h|d)\b",
                passage,
                re.I,
            )
            or re.search(
                r"\b(?:from|between)\b.+?\b(?:to|until|and)\b", passage, re.I | re.S
            )
        ):
            return False
    if query & {"price", "cost", "fee", "premium"} and not (
        evidence
        & {
            "price",
            "cost",
            "fee",
            "premium",
            "charge",
            "fare",
            "free",
            "rate",
            "pricing",
            "priced",
            "pay",
        }
        or _PRICE.search(passage)
    ):
        return False
    if query & {"laboratory", "lab"} and not (
        evidence & {"laboratory", "lab", "tested", "analyzed", "analysed", "assayed"}
    ):
        return False
    return True


def layout_passage(question, row):
    """Resolve explicit captions, title blocks and landing locations before fuzzy matching."""
    content = row["content"]
    figure = re.search(r"\bfig(?:ure)?\.?\s+(\d+)\b", question, re.I)
    match = None
    if figure and re.search(r"\b(illustrate|show|depict)", question, re.I):
        match = re.search(
            r"(?im)^fig(?:ure)?\.?\s+" + figure[1] + r"[.:]\s*[^\n]{4,400}", content
        )
    elif (
        row.get("page") == 1
        and "\n\f\n" in content
        and re.search(r"\bauthors?\b", question, re.I)
        and re.search(r"\b(organization|affiliation|institution)\b", question, re.I)
    ):
        title = content.split("\n\f\n", 1)[0]
        match = re.search(
            r"(?im)^[^\n]{1,200}\b(?:research|university|institute|laboratory|college)\b[^\n]{0,120}",
            title,
        )
    elif re.search(r"^where did .+ land\b", question, re.I):
        subject = set(terms(question)) - {"land"}
        for candidate in re.finditer(
            r"(?i)\b(?:the\s+)?[\w -]{1,75}\blanded\s+(?:in|at|on)\s+[^.]{2,160}\.",
            content,
        ):
            if subject and subject <= set(tokens(candidate[0])):
                match = candidate
                break
    if match and screened(match[0]) == match[0]:
        return dict(row, excerpt=match[0], offset=match.start(), relevance=1.0)


def _passage_vectors(uid, candidates):
    """Reuse vectors only for identical, freshly authorized passage text."""
    vectors = {}
    missing = {}
    for row, _, value, _ in candidates:
        key = (row["document_id"], value)
        if key in vectors or key in missing:
            continue
        scope = f"passage:{key[0]}:{settings.embedding_backend}:{settings.embedding_model}"
        digest = hashlib.sha256(value.encode()).hexdigest()
        cached = query_cache.get(uid, scope, digest) if uid is not None else None
        if cached is None:
            missing[key] = (scope, digest)
        else:
            vectors[key] = cached
    if missing:
        batch = embed([value for _, value in missing])
        for key, vector in zip(missing, batch, strict=True):
            vectors[key] = vector
            if uid is not None:
                scope, digest = missing[key]
                query_cache.set(uid, scope, digest, vector)
    return vectors


def rerank(question, vector, rows, minimum, threshold, limit=5, uid=None):
    if not rows:
        return []
    if len({r.get("document_id") for r in rows}) == 1:
        for row in rows:
            if passage := layout_passage(question, row):
                return [passage]
    words = list(dict.fromkeys(singular(word) for word in terms(question)))
    identifiers = set(re.findall(r"\b[a-z]{1,12}[-_]\d+\b", question.casefold()))
    counts = Counter(w for r in rows for w in concepts(r["content"]) if w in words)
    weights = {w: 1 + log((len(rows) + 1) / (1 + counts[w])) for w in words}
    if "how deep" in question.casefold():
        weights["depth"] = weights.pop("deep", 1)
    pair = bounds(question)
    excerpts = [
        range_focus(r["content"], question, pair)
        if pair
        else focus(r["content"], weights)
        for r in rows
    ]
    if pair:
        return [
            dict(row, excerpt=value, offset=offset, relevance=1.0)
            for row, (offset, value) in zip(rows, excerpts, strict=True)
            if value and screened(value) == value
        ][:1]
    # Reject unsafe and incompatible passages before doing any second-pass inference.
    candidates = []
    for row, (offset, value) in zip(rows, excerpts, strict=True):
        if (
            not value
            or screened(value) != value
            or not attribute_supported(question, value)
        ):
            continue
        available = concepts(value)
        if identifiers and not identifiers.issubset(
            set(re.findall(r"\b[a-z]{1,12}[-_]\d+\b", value.casefold()))
        ):
            continue
        if any(w.isdigit() and w not in available for w in words):
            continue
        candidates.append((row, offset, value, available))

    vectors = _passage_vectors(uid, candidates)
    ranked = []
    columns = any("\n\f\n" in row["content"] for row in rows)
    for row, offset, value, available in candidates:
        other = vectors[row["document_id"], value]
        similarity = sum(x * y for x, y in zip(vector, other, strict=True))
        coverage = sum(weight for w, weight in weights.items() if w in available) / (
            sum(weights.values()) or 1
        )
        # Prefer a contiguous multi-word field to unrelated hits in adjacent sentences.
        phrase_text = " ".join(tokens(value))
        phrase = len(words) > 1 and " ".join(terms(question)) in phrase_text
        if columns and not phrase:
            phrase = any(
                len(a) > 3 and len(b) > 3 and f"{a} {b}" in phrase_text
                for a, b in zip(words, words[1:])
            )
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
        if (
            coverage < 0.98
            and affinity < 0.63
            and not (coverage >= 0.64 and len(available.intersection(words)) >= 3)
        ):
            continue
        if coverage < 0.35 and affinity < 0.72:
            continue
        ranked.append(dict(row, excerpt=value, offset=offset, relevance=relevance))
    # Avoid sending a competing page to the decoder when it omits an explicit qualifier.
    qualifier = None
    if "purpose" in words:
        qualifier = r"\bpurpose\b"
    elif re.search(r"how many layers\b", question, re.I):
        qualifier = r"\b\d+(?:\s+and\s+\d+)?\s+layers\b"
    elif re.search(r"how much \w+er than", question, re.I):
        qualifier = r"\d+\s*(?:×|x|times|%)"
    if qualifier:
        precise = [r for r in ranked if re.search(qualifier, r["excerpt"], re.I)]
        if precise:
            return [max(precise, key=lambda r: r["relevance"])]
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
