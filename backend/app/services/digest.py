"""Bounded, page-preserving extractive map/reduce for CPU inference."""

import re
from collections import Counter
from dataclasses import dataclass

from .untrusted import screened

# The parser preserves lines for tables, numbered outlines and chapter headings.
_HEADING = re.compile(
    r"^(?:(?:chapter|part|section|unit|appendix)\s+(?:[0-9]+(?:\.[0-9]+)*|[ivxlcdm]+|[a-z]|one|two|three|four|five|six|seven|eight|nine|ten)\b"
    r"|(?:\d+(?:\.\d+)+[.)]?|\d+[.)])\s+(?=[^\W\d])|#{1,4}\s+\S)",
    re.IGNORECASE,
)
_IMPORTANT = re.compile(
    r"\b(?:conclu\w+|outcome|result\w*|total|required|must|only if|unless|deadline|finding\w*|recommend\w*|risk\w*|approved|decision\w*)\b",
    re.IGNORECASE,
)
_WRAP = re.compile(r"(?<![.!?])(?<!\n)\n(?!\n|[^\n]* :: |[^:\n]{1,60}:)(?=[a-z0-9])")


def sentences(content):
    """Keep individual table rows and join only likely prose wraps."""
    for line in _WRAP.sub(" ", content).splitlines():
        parts = [line] if " :: " in line else re.split(r"(?<=[.!?।])\s+", line)
        for part in parts:
            value = " ".join(part.split())
            if value and screened(value) == value:
                yield value


@dataclass(frozen=True)
class Fact:
    page: int
    value: str
    order: int

    @property
    def weight(self):
        return (
            3 * bool(_IMPORTANT.search(self.value))
            + 2 * bool(re.search(r"\d", self.value))
            + int(15 <= len(self.value) <= 260)
            + int(" :: " in self.value)
        )

    def render(self):
        return f"{self.value} [Page {self.page}]"


def reduce_facts(items, limit):
    """Keep high-value statements across the full source, in reading order."""
    unique = {}
    for fact in items:
        unique.setdefault(fact.value.casefold(), fact)
    ordered = list(unique.values())
    if len(ordered) <= limit:
        return ordered
    # One winner per interval prevents a dense introduction crowding out later pages.
    return [
        max(
            ordered[i * len(ordered) // limit : (i + 1) * len(ordered) // limit],
            key=lambda x: (x.weight, x.order if i == limit - 1 else -x.order),
        )
        for i in range(limit)
    ]


def map_pages(pages):
    """Map each page to small sets of facts while retaining explicit section breaks."""
    groups = []
    first = None
    span = 1 if len(pages) <= 20 else 5
    explicit = False
    serial = 0

    def flush(number, current):
        nonlocal serial
        if current:
            batch = []
            for text in sentences("\n".join(current)):
                if not any(c.isalnum() for c in text):
                    continue
                serial += 1
                batch.append(
                    Fact(
                        number,
                        text[:420] + ("…" if len(text) > 420 else ""),
                        serial,
                    )
                )
            groups[-1][1].extend(reduce_facts(batch, 6))
            current.clear()

    for page in pages:
        number = page["page_number"]
        current = []

        if not groups or (not explicit and number - first >= span):
            groups.append(("", []))
            first = number
        for line in page["content"].splitlines():
            heading = line.strip()
            if (
                len(groups) < 600
                and len(heading) <= 110
                and _HEADING.match(heading)
                and screened(heading) == heading
                and " :: " not in heading
                and not heading.endswith((".", "?", "!"))
            ):
                flush(number, current)
                explicit = True
                groups.append((heading, []))
                continue
            # Defer splitting until the section boundary so soft wraps survive.
            current.append(line)
        flush(number, current)
    return groups


def digest(pages, mode):
    groups = map_pages(pages)
    candidates = [f for _, rows in groups for f in rows]
    if not candidates:
        return "No usable text remained after document safety checks."
    repeated = Counter(f.value.casefold() for f in candidates)
    filtered = []
    for title, rows in groups:
        if not rows:
            continue
        # Downweight repeated running headers and footers without losing a page
        # whose only extractable content is repeated.
        useful = [
            f for f in rows if repeated[f.value.casefold()] <= max(2, len(pages) // 3)
        ]
        filtered.append((title, useful or rows))
    if mode == "sections":
        parts = []
        for title, rows in filtered:
            head = title or (
                f"Page {rows[0].page}"
                if rows[0].page == rows[-1].page
                else f"Pages {rows[0].page}–{rows[-1].page}"
            )
            part = (
                head
                + "\n"
                + "\n".join("• " + f.render() for f in reduce_facts(rows, 4))
            )
            parts.append(part)
        return bounded(parts)
    limit = {"short": 4, "bullets": 10, "detailed": 24}[mode]
    facts = reduce_facts(
        [fact for _, rows in filtered for fact in reduce_facts(rows, limit)], limit
    )
    if mode == "short":
        return " ".join(f.render() for f in facts)
    if mode == "bullets":
        return "\n".join("• " + f.render() for f in facts)
    return bounded(
        [
            f"Pages {batch[0].page}–{batch[-1].page}\n"
            + "\n".join(f.render() for f in batch)
            for i in range(0, len(facts), 4)
            if (batch := facts[i : i + 4])
        ]
    )


def bounded(parts):
    limit = 59900
    if sum(len(p) + 2 for p in parts) <= limit:
        return "\n\n".join(parts)
    kept = []
    for part in parts:
        if len(part) + 2 > limit:
            break
        kept.append(part)
        limit -= len(part) + 2
    return "\n\n".join(
        kept + ["Partial summary. The remaining sections exceed the output limit."]
    )
