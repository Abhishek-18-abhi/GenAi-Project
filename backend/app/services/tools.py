"""Bounded extractive tools over stored page text. No prompt execution or network."""

import csv
import io
import random
import re
import unicodedata
from collections import Counter, defaultdict

from .untrusted import screened

MAX_ROWS = 500


def facts(pages):
    for p in pages:
        page = p["page_number"]
        for n, line in enumerate(p["content"].splitlines(), 1):
            line = " ".join(line.split())
            if not line:
                continue
            header, sep, values = line.partition(" :: ")
            if sep and "|" in header:
                labels = [s.strip() for s in header.split("|")]
                cells = [s.strip() for s in values.split("|")]
                if len(labels) == len(cells):
                    for i, (label, cell) in enumerate(zip(labels, cells, strict=True)):
                        if cell:
                            field = label or f"Column {i + 1}"
                            if i and cells[0]:
                                field = f"{cells[0]} / {field}"
                            yield {
                                "page": page,
                                "row": n,
                                "field": field,
                                "value": cell,
                            }
                    continue
            match = re.fullmatch(r"([^:=]{1,80}?)\s*(?::(?!/)|=)\s*(.+)", line)
            # A clock inside prose ("Arrive at 09:30") is not a field.
            if (
                match
                and any(c.isalpha() for c in match[1])
                and not re.search(r"\d:\d", line[: match.start(2) + 1])
            ):
                yield {
                    "page": page,
                    "row": n,
                    "field": match[1].strip(),
                    "value": match[2].strip(),
                }
                continue
            for sentence in re.split(r"(?<=[.!?])\s+", line):
                if len(sentence) >= 12:
                    yield {
                        "page": page,
                        "row": n,
                        "field": "Passage",
                        "value": sentence,
                    }


def extract(pages, fields_only=False):
    rows = []
    size = 0
    for item in facts(pages):
        if fields_only and item["field"] == "Passage":
            continue
        size += len(item["field"]) + len(item["value"])
        if len(rows) >= MAX_ROWS or size > 120000:
            return rows, True
        rows.append(item)
    return rows, False


_FORMULA_TRIGGERS = ("=", "+", "-", "@", "＝", "＋", "－", "＠")


def _strip_leading_ignorable(value: str) -> str:
    idx = 0
    length = len(value)
    while idx < length:
        ch = value[idx]
        code = ord(ch)
        if (
            code < 32
            or 0x7F <= code <= 0x9F
            or ch.isspace()
            or unicodedata.category(ch) == "Cf"
        ):
            idx += 1
        else:
            break
    return value[idx:]


def spreadsheet(rows):
    def safe(v):
        if not isinstance(v, str):
            return v
        v = v.replace("\x00", "")
        if v.startswith(("\t", "\r", "\n")):
            return "'" + v
        normalized = unicodedata.normalize("NFKC", v)
        if _strip_leading_ignorable(normalized).startswith(_FORMULA_TRIGGERS):
            return "'" + v
        return v

    buf = io.StringIO(newline="")
    writer = csv.writer(buf, quoting=csv.QUOTE_ALL)
    writer.writerow(["page", "row", "field", "value"])
    for r in rows:
        writer.writerow([safe(r[k]) for k in ("page", "row", "field", "value")])
    return buf.getvalue()


def study(rows, *, limit=20):
    pool = {}
    evidence = {}

    def numeric(value):
        return bool(re.search(r"\d", value))

    for r in rows:
        field, answer = r["field"], r["value"]
        if (
            len(field) > 120
            or len(answer) > 350
            or screened(field) != field
            or screened(answer) != answer
        ):
            continue
        if field == "Passage":
            words = list(re.finditer(r"\b(?:\d+(?:[.,]\d+)*|[^\W\d_]{5,})\b", answer))
            if not words or len(answer.split()) < 4:
                continue
            word = max(words, key=lambda w: (w[0][0].isdigit(), len(w[0])))
            prompt = answer[: word.start()] + "____" + answer[word.end() :]
            answer = word[0]
        else:
            prompt = f"What value is listed for {field}?"
        if answer.casefold() in prompt.casefold() and len(answer) > 2:
            continue
        key = (r["page"], prompt)
        evidence[key] = r["value"] if field == "Passage" else f"{field} — {answer}"
        if key in pool and pool[key] != answer:
            pool[key] = None
        else:
            pool[key] = answer
    rng = random.SystemRandom()
    pairs = [(k, v) for k, v in pool.items() if v]
    rng.shuffle(pairs)
    cards = []
    for (page, prompt), answer in pairs[:max(0, min(30, limit))]:
        others = {
            v.casefold(): v
            for _, v in pairs
            if v.casefold() != answer.casefold()
            and v.casefold() not in prompt.casefold()
        }

        # Prefer distractors of the same type so numbers do not stand out.

        similar = [v for v in others.values() if numeric(v) == numeric(answer)]
        candidates = similar or list(others.values())
        choices = [answer] + rng.sample(candidates, min(3, len(candidates)))
        rng.shuffle(choices)
        cards.append(
            {
                "page": page,
                "prompt": prompt,
                "answer": answer,
                "choices": choices,
                "evidence": evidence[(page, prompt)],
            }
        )
    return cards


def compare(left, right):
    groups = defaultdict(lambda: [[], []])
    for side, rows in enumerate((left, right)):
        for r in rows:
            key = r["field"].casefold()
            if key == "passage":
                key = ("text", r["value"].casefold())
            groups[key][side].append(r)
    result = []
    for a, b in groups.values():
        if not a or not b:
            status = "Left only" if a else "Right only"
        elif sorted(r["value"] for r in a) == sorted(r["value"] for r in b):
            status = "Same"
        else:
            status = "Changed"
        entry = {"field": (a or b)[0]["field"], "left": a, "right": b, "status": status}
        if status == "Changed":
            # Preserve duplicates. One unchanged occurrence cancels just one peer.
            for name, source, peer in (("removed", a, b), ("added", b, a)):
                unchanged = Counter(r["value"] for r in peer)
                entry[name] = []
                for r in source:
                    if unchanged[r["value"]]:
                        unchanged[r["value"]] -= 1
                    else:
                        entry[name].append(r)
        result.append(entry)
    return sorted(
        result,
        key=lambda x: ["Changed", "Left only", "Right only", "Same"].index(x["status"]),
    )
