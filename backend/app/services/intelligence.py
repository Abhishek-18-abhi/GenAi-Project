"""Pure deterministic Phase 8 document intelligence engine (zero network/paid AI)."""

from __future__ import annotations

import difflib
import re
from collections import defaultdict

from .tools import extract

_NOT_FOUND_RE = re.compile(
    r"\b(not found|not mentioned|no evidence|unable to find|insufficient evidence|cannot find|not stated)\b",
    re.IGNORECASE,
)
_DATE_RE = re.compile(
    r"\b(?:\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{2,4}|"
    r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
    r"\s+\d{1,2},?\s+\d{4})\b",
    re.IGNORECASE,
)
_FIGURE_RE = re.compile(
    r"(?:[$€£₹]\s?\d[\d,]*(?:\.\d+)?(?:\s?(?:k|m|b|bn|mn|thousand|million|billion))?|"
    r"\b\d[\d,]*(?:\.\d+)?\s?%|"
    r"\b\d[\d,]*(?:\.\d+)?\s?(?:USD|EUR|GBP|INR|kg|km|ms|MB|GB|TB|MHz|GHz)\b)",
    re.IGNORECASE,
)
_EMAIL_RE = re.compile(r"\b[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}\b")
_CODE_RE = re.compile(r"\b[A-Z]{2,6}-\d{2,6}\b")
_ENTITY_RE = re.compile(r"\b[A-Z][a-z]+(?:\s+[A-Z][a-z]+){1,3}\b")
_DEF_RE = re.compile(
    r"^([A-Za-z][A-Za-z0-9\s/-]{1,50}?)\s+(?:is defined as|refers to|means|is a|is an|is the)\s+(.{10,240})",
    re.IGNORECASE,
)
_EQUATION_MARKERS = ("=", "∑", "∫", "√", "^", "Δ", "α", "β", "γ", "λ", "μ", "σ", "θ", "η", "π")
_STOP_ENTITIES = frozenset(
    {
        "The First",
        "This Document",
        "Section One",
        "Page One",
        "United States",
    }
)


def _evidence_tokens(text: str) -> list[str]:
    text = re.sub(r"(?<=\d),(?=\d)", "", text.casefold())
    return re.findall(r"\d+(?:\.\d+)?%?|[^\W\d_]+", text)


def evidence_status(citations: list | None, answer_text: str | None) -> str:
    """Conservative excerpt matching, not an estimate of factual correctness."""
    cites = [c for c in (citations or []) if isinstance(c, dict)]
    text = (answer_text or "").strip()
    if not cites:
        return "unsupported"
    if not text or _NOT_FOUND_RE.search(text):
        return "partial"
    excerpts = {
        str(c.get("number", i)): _evidence_tokens(str(c.get("snippet") or ""))
        for i, c in enumerate(cites, 1)
    }
    decisions = []
    # Citation scope is one answer line. A line without a source cannot
    # borrow a matching passage from an unrelated claim in the response.
    for line in text.splitlines():
        numbers = re.findall(r"\[(\d+)\]", line)
        words = _evidence_tokens(re.sub(r"\[\d+\]", "", line))
        if not words:
            continue
        if not numbers or any(n not in excerpts for n in numbers):
            decisions.append("unsupported")
            continue
        candidates = [excerpts[n] for n in numbers]
        facts = {w for w in words if w[0].isdigit()}
        # Do not combine unrelated snippets to corroborate one numeric claim.
        valid = [tokens for tokens in candidates if tokens and facts.issubset(tokens)]
        if not valid:
            decisions.append("unsupported")
        elif any(" " + " ".join(words) + " " in " " + " ".join(tokens) + " " for tokens in valid):
            decisions.append("supported")
        elif any(set(words).intersection(tokens) - {"is", "of", "in", "the", "a", "an"} for tokens in valid):
            decisions.append("partial")
        else:
            decisions.append("unsupported")
    if decisions and all(d == "supported" for d in decisions):
        return "supported"
    return "partial" if any(d != "unsupported" for d in decisions) else "unsupported"


def extract_entities(pages: list[dict]) -> dict:
    """Extract dates, figures, emails, codes, entities, definitions, and equations."""
    dates: list[dict] = []
    figures: list[dict] = []
    emails: list[dict] = []
    codes: list[dict] = []
    entities: list[dict] = []
    definitions: list[dict] = []
    equations: list[dict] = []

    seen: dict[str, set[str]] = defaultdict(set)

    def _add(bucket: list[dict], kind: str, value: str, page_number: int, limit: int = 50) -> None:
        cleaned = " ".join(value.split()).strip(" .,;:")
        if not cleaned or len(bucket) >= limit:
            return
        key = cleaned.casefold()
        if key in seen[kind]:
            return
        seen[kind].add(key)
        bucket.append({"value": cleaned, "page_number": page_number})

    for page in pages:
        pno = int(page.get("page_number") or 1)
        content = str(page.get("content") or "")
        for raw_line in content.splitlines():
            line = " ".join(raw_line.split())
            if not line:
                continue

            for m in _DATE_RE.finditer(line):
                _add(dates, "dates", m.group(0), pno)
            for m in _FIGURE_RE.finditer(line):
                _add(figures, "figures", m.group(0), pno)
            for m in _EMAIL_RE.finditer(line):
                _add(emails, "emails", m.group(0), pno)
            for m in _CODE_RE.finditer(line):
                _add(codes, "codes", m.group(0), pno)
            for m in _ENTITY_RE.finditer(line):
                val = m.group(0).strip()
                if val not in _STOP_ENTITIES:
                    _add(entities, "entities", val, pno)

            def_match = _DEF_RE.match(line)
            if def_match and len(definitions) < 40:
                term = def_match.group(1).strip()
                defn = def_match.group(2).strip()
                key = term.casefold()
                if key not in seen["definitions"]:
                    seen["definitions"].add(key)
                    definitions.append(
                        {"term": term, "definition": defn, "page_number": pno}
                    )

            if any(sym in line for sym in _EQUATION_MARKERS) and len(line) <= 180:
                # Filter out plain prose colons/URLs/headers without math structure.
                if "://" in line or re.match(r"^https?:", line, re.IGNORECASE):
                    continue
                if re.search(r"[A-Za-z0-9Δαβγλμσθηπ)\]]\s*[=∑∫√^]\s*[A-Za-z0-9Δαβγλμσθηπ(\[-]", line) or any(
                    sym in line for sym in ("∑", "∫", "√", "Δ", "α", "β", "γ", "λ", "μ", "σ", "θ", "η", "π")
                ):
                    key = line.casefold()
                    if key not in seen["equations"] and len(equations) < 40:
                        seen["equations"].add(key)
                        equations.append({"expression": line, "page_number": pno})

    return {
        "dates": dates,
        "figures": figures,
        "emails": emails,
        "codes": codes,
        "entities": entities,
        "definitions": definitions,
        "equations": equations,
    }


# Only compare simple assertions with the same subject, verb and time qualifier.
_CLAIM = re.compile(
    r"^(?:the\s+)?(?P<subject>[\w &'/-]{2,80}?)\s+"
    r"(?P<verb>moved to|relocated to|is located in|is based in|was|is|were|are|"
    r"totalled|totaled|reached|amounted to|equals)\s+"
    r"(?P<value>[^:|]{1,100}?)(?P<time>\s+(?:in|for|during)\s+\d{4})?$",
    re.IGNORECASE,
)


def _doc_field_map(pages: list[dict]) -> dict[str, dict]:
    rows, _ = extract(pages, fields_only=True)
    field_map: dict[str, dict] = {}
    ambiguous = set()
    for row in rows:
        key = row["field"].strip().casefold()
        if not key:
            continue
        if key in field_map and field_map[key]["value"].casefold() != row["value"].strip().casefold():
            ambiguous.add(key)
        if key not in field_map:
            field_map[key] = {
                "field": row["field"].strip(),
                "value": row["value"].strip(),
                "page_number": int(row["page"]),
            }
    for page in pages:
        for sentence in re.split(r"\n+|(?<=[.!?])\s+", page["content"]):
            match = _CLAIM.fullmatch(sentence.strip().rstrip(".!?"))
            if not match:
                continue
            label = " ".join((match["subject"] + " " + match["verb"] + (match["time"] or "")).split())
            key = "statement:" + label.casefold()
            value = match["value"].strip()
            if key in field_map and field_map[key]["value"].casefold() != value.casefold():
                ambiguous.add(key)
            field_map[key] = dict(field=label, value=value, page_number=int(page["page_number"]))
    for key in ambiguous:
        field_map.pop(key)
    return field_map


def compare_matrix(docs: list[dict]) -> dict:
    """Build a multi-document comparison matrix across 2-5 documents."""
    if not (2 <= len(docs) <= 5):
        raise ValueError("Compare matrix requires between 2 and 5 documents.")

    doc_meta = [
        {"document_id": str(d["document_id"]), "filename": str(d["filename"]), "source_format": d.get("source_format", "pdf")}
        for d in docs
    ]
    maps = [_doc_field_map(d.get("pages") or []) for d in docs]

    all_keys: list[str] = []
    seen_keys: set[str] = set()
    labels: dict[str, str] = {}
    for fmap in maps:
        for key, entry in fmap.items():
            if key not in seen_keys:
                seen_keys.add(key)
                all_keys.append(key)
                labels[key] = entry["field"]

    fields_out: list[dict] = []
    shared_count = 0
    differing_count = 0
    # Prefer comparable evidence before applying the response size bound.
    all_keys.sort(key=lambda key: -sum(key in mapping for mapping in maps))
    for key in all_keys[:100]:
        values_out: list[dict] = []
        present_values: set[str] = set()
        for meta, fmap in zip(doc_meta, maps, strict=True):
            entry = fmap.get(key)
            if entry is None:
                values_out.append(
                    {
                        "document_id": meta["document_id"],
                        "filename": meta["filename"],
                        "source_format": meta["source_format"],
                        "value": None,
                        "page_number": None,
                        "present": False,
                    }
                )
            else:
                present_values.add(entry["value"].casefold())
                values_out.append(
                    {
                        "document_id": meta["document_id"],
                        "filename": meta["filename"],
                        "source_format": meta["source_format"],
                        "value": entry["value"],
                        "page_number": entry["page_number"],
                        "present": True,
                    }
                )
        present_count = sum(1 for v in values_out if v["present"])
        if present_count >= 2:
            shared_count += 1
            if len(present_values) > 1:
                differing_count += 1
                row_status = "differs"
            else:
                row_status = "matches"
        else:
            row_status = "unique"

        fields_out.append(
            {"field": labels[key], "status": row_status, "values": values_out}
        )

    order = {"differs": 0, "matches": 1, "unique": 2}
    fields_out.sort(key=lambda item: (order[item["status"]], item["field"].casefold()))
    return {
        "documents": doc_meta,
        "fields": fields_out,
        "summary": {
            "total_fields": len(fields_out),
            "shared_fields": shared_count,
            "differing_fields": differing_count,
        },
    }


def _pages_to_indexed_lines(pages: list[dict]) -> list[tuple[str, int]]:
    indexed: list[tuple[str, int]] = []
    for page in pages:
        pno = int(page.get("page_number") or 1)
        for line in str(page.get("content") or "").splitlines():
            clean = " ".join(line.split())
            if clean:
                indexed.append((clean, pno))
    return indexed


def version_diff(left_pages: list[dict], right_pages: list[dict]) -> dict:
    """Compute a unified line-level diff summary with page references."""
    left_indexed = _pages_to_indexed_lines(left_pages)
    right_indexed = _pages_to_indexed_lines(right_pages)

    left_lines = [line for line, _ in left_indexed]
    right_lines = [line for line, _ in right_indexed]

    matcher = difflib.SequenceMatcher(a=left_lines, b=right_lines, autojunk=max(len(left_lines), len(right_lines)) > 1000)
    added: list[dict] = []
    removed: list[dict] = []
    unchanged_count = 0

    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            unchanged_count += i2 - i1
        elif tag in ("delete", "replace"):
            for idx in range(i1, i2):
                text, pno = left_indexed[idx]
                removed.append({"line": text, "page_number": pno})
            if tag == "replace":
                for idx in range(j1, j2):
                    text, pno = right_indexed[idx]
                    added.append({"line": text, "page_number": pno})
        elif tag == "insert":
            for idx in range(j1, j2):
                text, pno = right_indexed[idx]
                added.append({"line": text, "page_number": pno})

    total_ops = unchanged_count + len(added) + len(removed)
    change_ratio = round(((len(added) + len(removed)) / total_ops), 4) if total_ops else 0.0
    summary = (
        f"{len(added)} added, {len(removed)} removed, {unchanged_count} unchanged "
        f"({round(change_ratio * 100, 1)}% changed)."
    )
    return {
        "added": added[:200],
        "removed": removed[:200],
        "added_count": len(added),
        "removed_count": len(removed),
        "unchanged_count": unchanged_count,
        "change_ratio": change_ratio,
        "summary": summary,
    }


def detect_conflicts(docs: list[dict]) -> dict:
    """Detect candidate contradictions and agreements on shared labeled fields."""
    if not (2 <= len(docs) <= 5):
        raise ValueError("Conflict detection requires between 2 and 5 documents.")

    matrix = compare_matrix(docs)
    conflicts: list[dict] = []
    agreements: list[dict] = []

    for row in matrix["fields"]:
        present = [v for v in row["values"] if v["present"]]
        if len(present) < 2:
            continue
        if row["status"] == "differs":
            conflicts.append(
                {
                    "field": row["field"],
                    "kind": "candidate_contradiction",
                    "values": present,
                }
            )
        elif row["status"] == "matches":
            agreements.append(
                {
                    "field": row["field"],
                    "kind": "agreement",
                    "value": present[0]["value"],
                    "citations": present,
                }
            )

    return {
        "conflicts": conflicts,
        "agreements": agreements,
        "summary": {
            "conflict_count": len(conflicts),
            "agreement_count": len(agreements),
        },
    }


def cross_summary(docs: list[dict]) -> dict:
    """Build an extractive cross-document synthesis with [doc:page] citations."""
    if not (2 <= len(docs) <= 5):
        raise ValueError("Cross-document summary requires between 2 and 5 documents.")

    points: list[dict] = []
    seen_text: set[str] = set()

    # First surface key shared/differing labeled facts.
    matrix = compare_matrix(docs)
    for row in matrix["fields"][:6]:
        present = [v for v in row["values"] if v["present"]]
        if not present:
            continue
        if row["status"] == "differs":
            parts = [
                f"{v['value']} [{v['filename']}:p{v['page_number']}]"
                for v in present
            ]
            text = f"{row['field']} varies across documents: " + "; ".join(parts) + "."
        else:
            text = f"{row['field']}: {present[0]['value']}."
        citations = [
            {
                "document_id": v["document_id"],
                "filename": v["filename"],
                "source_format": v["source_format"],
                "page_number": v["page_number"],
                "tag": f"[{v['filename']}:p{v['page_number']}]",
            }
            for v in present
        ]
        seen_text.add(text.casefold())
        points.append({"text": text, "kind": row["status"], "citations": citations})

    # Add top representative passages from each document.
    for doc in docs:
        doc_id = str(doc["document_id"])
        filename = str(doc["filename"])
        added_for_doc = 0
        for page in doc.get("pages") or []:
            pno = int(page.get("page_number") or 1)
            for raw_line in str(page.get("content") or "").splitlines():
                line = " ".join(raw_line.split())
                if len(line) < 30 or len(line) > 260:
                    continue
                key = line.casefold()
                if key in seen_text:
                    continue
                seen_text.add(key)
                points.append(
                    {
                        "text": line,
                        "kind": "passage",
                        "citations": [
                            {
                                "document_id": doc_id,
                                "filename": filename,
                                "source_format": doc.get("source_format", "pdf"),
                                "page_number": pno,
                                "tag": f"[{filename}:p{pno}]",
                            }
                        ],
                    }
                )
                added_for_doc += 1
                if added_for_doc >= 2:
                    break
            if added_for_doc >= 2:
                break

    return {
        "documents_count": len(docs),
        "summary_points": points[:20],
        "disclaimer": "Extractive synthesis assembled directly from uploaded document text.",
    }


def suggest_prompts(pages: list[dict], filename: str) -> list[str]:
    """Generate document-specific suggested questions from headings, fields, and entities."""
    prompts: list[str] = []
    seen: set[str] = set()

    def _push(q: str) -> None:
        cleaned = q.strip()
        key = cleaned.casefold()
        if cleaned and key not in seen and len(prompts) < 8:
            seen.add(key)
            prompts.append(cleaned)

    rows, _ = extract(pages, fields_only=True)
    for row in rows[:4]:
        field = row["field"].strip()
        if 2 <= len(field) <= 60:
            _push(f"What is listed for {field} in {filename}?")

    ent = extract_entities(pages)
    if ent["definitions"]:
        _push(f"How is {ent['definitions'][0]['term']} defined in this document?")
    if ent["equations"]:
        _push("What equations or formulas appear in this document and what do they express?")
    if ent["dates"]:
        _push("List the key dates and milestones mentioned in this document.")
    if ent["figures"]:
        _push("Summarize all monetary values, percentages, and key figures.")
    if ent["entities"]:
        _push(f"What role does {ent['entities'][0]['value']} play in this document?")

    _push(f"Summarize the main points of {filename} with page citations.")
    return prompts
