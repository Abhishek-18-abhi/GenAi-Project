"""Deterministic, grounded, zero-cost study and examination engine.

Operates strictly over stored document page text and extractive helpers in
`app.services.tools`. Never calls paid LLMs or external network services and
never fabricates content or guarantees future exam questions.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Any

from .tools import extract, facts
from .tools import study as tool_study
from .untrusted import screened

EXTRACTIVE_DISCLAIMER = (
    "Generated deterministically from uploaded PDF text only; "
    "verify definitions, formulas, and answer points against the source pages."
)
PYQ_DISCLAIMER = (
    "Frequency reflects past papers only and never guarantees future exam questions."
)

_STOPWORDS = frozenset(
    {
        "a", "an", "and", "are", "as", "at", "be", "been", "being", "but", "by",
        "can", "could", "did", "do", "does", "for", "from", "had", "has", "have",
        "he", "her", "here", "him", "his", "how", "i", "if", "in", "into", "is",
        "it", "its", "may", "might", "more", "most", "no", "not", "of", "on",
        "or", "other", "our", "out", "over", "should", "so", "some", "such",
        "than", "that", "the", "their", "them", "then", "there", "these", "they",
        "this", "those", "to", "under", "up", "use", "used", "using", "very",
        "was", "we", "were", "what", "when", "where", "which", "while", "who",
        "why", "will", "with", "would", "you", "your",
        "define", "explain", "describe", "discuss", "state", "write", "list",
        "briefly", "note", "short", "notes", "marks", "mark", "question",
    }
)

_FORMULA_CHARS = re.compile(r"[=∑∫√^%/±×÷≈≠≤≥αβγδεθλμνπρστφωΔΩ]")
_HEADING_RE = re.compile(
    r"^(?:(?:chapter|unit|module|section|part)\s+[\divx]+[:.\-–]?\s*.+|\d+(?:\.\d+){0,2}\s+[A-Z].+|[A-Z][A-Z0-9\s,&\-]{3,60})$"
)
_DEF_VERB_RE = re.compile(
    r"^([A-Z][A-Za-z0-9\s\-()/]{2,60}?)\s+(?:is defined as|refers to|means|is a|is an|is the)\s+(.{12,260})$",
    re.IGNORECASE,
)
_QUESTION_RE = re.compile(
    r"^(?:Q\.?\s*\d+[a-z]?[:.)\-]\s*|\d+[.)]\s+|\([a-zivx]+\)\s+)?(.{12,280}\?|(?i:(?:explain|define|describe|discuss|derive|compare|differentiate|state|list|calculate|evaluate|show that|prove that|write short notes on|what is|why is|how does)\b.{8,260}))$"
)
_TOPIC_PREFIX_RE = re.compile(
    r"^(?:(?:chapter|unit|module|section|topic)\s+[\divx]+[:.\-–]?\s*|\d+(?:\.\d+)*[:.)]?\s*|[-•*]\s*)",
    re.IGNORECASE,
)


def _clean_text(value: str) -> str:
    return screened(" ".join(str(value or "").split()))


def _tokenize(text: str) -> list[str]:
    return [
        tok
        for tok in re.findall(r"[a-zA-Z][a-zA-Z0-9\-]{2,}", text.lower())
        if tok not in _STOPWORDS and len(tok) >= 3
    ]


def _token_set(text: str) -> set[str]:
    return set(_tokenize(text))


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    union = a | b
    return len(a & b) / len(union) if union else 0.0


def _topic_from_text(text: str, fallback: str = "General") -> str:
    toks = _tokenize(text)
    if not toks:
        return fallback
    return " ".join(toks[:2]).title()


def _split_lines(pages: list[dict[str, Any]]) -> list[tuple[int, str]]:
    items: list[tuple[int, str]] = []
    for p in pages:
        page_num = int(p.get("page_number") or p.get("page") or 1)
        content = str(p.get("content") or "")
        for raw in content.splitlines():
            line = _clean_text(raw)
            if line:
                items.append((page_num, line))
    return items


def _sentences(pages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in facts(pages):
        val = _clean_text(item["value"])
        if len(val) < 12:
            continue
        rows.append(
            {
                "page_number": int(item["page"]),
                "field": _clean_text(item["field"]),
                "text": val,
            }
        )
    return rows


def _filter_by_topic(
    items: list[dict[str, Any]], topic: str | None
) -> list[dict[str, Any]]:
    if not topic or not topic.strip():
        return items
    q_tokens = _token_set(topic)
    if not q_tokens:
        return items
    matched = [
        item
        for item in items
        if q_tokens & _token_set(f"{item.get('field', '')} {item.get('text', '')}")
    ]
    return matched if matched else items


def sm2_next(
    ease: float,
    interval_days: int,
    repetitions: int,
    rating: int,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Standard SM-2 spaced repetition scheduler for ratings 1..5."""
    if not isinstance(rating, int) or rating < 1 or rating > 5:
        raise ValueError("Rating must be an integer between 1 and 5.")
    ef = max(1.3, float(ease))
    reps = max(0, int(repetitions))
    interval = max(1, int(interval_days))

    if rating < 3:
        new_reps = 0
        new_interval = 1
    else:
        if reps == 0:
            new_interval = 1
        elif reps == 1:
            new_interval = 6
        else:
            new_interval = max(1, round(interval * ef))
        new_reps = reps + 1

    new_ease = ef + (0.1 - (5 - rating) * (0.08 + (5 - rating) * 0.02))
    new_ease = max(1.3, round(new_ease, 2))
    base_time = now or datetime.now(timezone.utc)
    due_at = base_time + timedelta(days=new_interval)
    return {
        "ease": new_ease,
        "interval_days": new_interval,
        "repetitions": new_reps,
        "due_at": due_at,
    }


def _extract_heading(line: str) -> bool:
    if len(line) < 4 or len(line) > 85 or line.endswith("."):
        return False
    return bool(_HEADING_RE.match(line))


def _build_notes(pages: list[dict[str, Any]], topic: str | None) -> dict[str, Any]:
    sections: list[dict[str, Any]] = []
    q_tokens = _token_set(topic) if topic else set()
    for p in pages:
        page_num = int(p.get("page_number") or 1)
        lines = [_clean_text(ln) for ln in str(p.get("content") or "").splitlines()]
        lines = [ln for ln in lines if ln]
        if not lines:
            continue
        heading = f"Page {page_num}"
        bullets: list[str] = []
        for ln in lines:
            if q_tokens and not (q_tokens & _token_set(ln)) and not _extract_heading(ln):
                continue
            if _extract_heading(ln) and not bullets:
                heading = ln
                continue
            if len(ln) >= 12:
                bullets.append(ln[:260])
        if not bullets and not q_tokens:
            bullets = [ln[:260] for ln in lines[:6]]
        if bullets:
            sections.append(
                {
                    "heading": heading,
                    "page_number": page_num,
                    "bullets": bullets[:8],
                }
            )
    return {"sections": sections[:40]}


def _build_concepts(pages: list[dict[str, Any]], topic: str | None) -> dict[str, Any]:
    term_counts: Counter[str] = Counter()
    term_pages: dict[str, set[int]] = defaultdict(set)
    term_examples: dict[str, str] = {}
    q_tokens = _token_set(topic) if topic else set()

    for page_num, line in _split_lines(pages):
        if q_tokens and not (q_tokens & _token_set(line)):
            continue
        toks = _tokenize(line)
        for tok in toks:
            if len(tok) < 4:
                continue
            term_counts[tok] += 1
            term_pages[tok].add(page_num)
            term_examples.setdefault(tok, line[:180])

    items = [
        {
            "term": term.title(),
            "frequency": count,
            "pages": sorted(term_pages[term])[:6],
            "context": term_examples[term],
        }
        for term, count in term_counts.most_common(30)
    ]
    return {"concepts": items}


def _build_definitions(pages: list[dict[str, Any]], topic: str | None) -> dict[str, Any]:
    defs: list[dict[str, Any]] = []
    seen: set[str] = set()
    q_tokens = _token_set(topic) if topic else set()

    for page_num, line in _split_lines(pages):
        if q_tokens and not (q_tokens & _token_set(line)):
            continue
        m = _DEF_VERB_RE.match(line)
        if m:
            term, definition = m.group(1).strip(), m.group(2).strip()
        else:
            colon = re.fullmatch(r"([A-Za-z][A-Za-z0-9\s\-()/]{1,55})\s*[:\-–]\s*(.{12,260})", line)
            if not colon or re.search(r"\d:\d", line[: colon.start(2)]):
                continue
            term, definition = colon.group(1).strip(), colon.group(2).strip()
        key = term.casefold()
        if key in seen or len(term.split()) > 7:
            continue
        seen.add(key)
        defs.append(
            {
                "term": term,
                "definition": definition,
                "page_number": page_num,
            }
        )
        if len(defs) >= 40:
            break
    return {"definitions": defs}


def _build_formulas(pages: list[dict[str, Any]], topic: str | None) -> dict[str, Any]:
    formulas: list[dict[str, Any]] = []
    seen: set[str] = set()
    q_tokens = _token_set(topic) if topic else set()

    for page_num, line in _split_lines(pages):
        if q_tokens and not (q_tokens & _token_set(line)):
            continue
        if len(line) < 5 or len(line) > 220:
            continue
        if "http://" in line or "https://" in line:
            continue
        if _FORMULA_CHARS.search(line) and (
            any(ch.isdigit() for ch in line) or any(op in line for op in ("=", "∑", "∫", "√", "^", "±"))
        ):
            key = line.casefold()
            if key in seen:
                continue
            seen.add(key)
            formulas.append(
                {
                    "expression": line,
                    "page_number": page_num,
                    "topic": _topic_from_text(line),
                }
            )
        if len(formulas) >= 40:
            break
    return {"formulas": formulas}


def _build_mindmap(
    pages: list[dict[str, Any]], filename: str, topic: str | None
) -> dict[str, Any]:
    root = topic.strip() if topic and topic.strip() else re.sub(r"\.pdf$", "", filename, flags=re.I)
    children: list[dict[str, Any]] = []
    q_tokens = _token_set(topic) if topic else set()

    for p in pages[:12]:
        page_num = int(p.get("page_number") or 1)
        lines = [_clean_text(ln) for ln in str(p.get("content") or "").splitlines()]
        lines = [ln for ln in lines if ln]
        if q_tokens:
            lines = [ln for ln in lines if q_tokens & _token_set(ln)]
        if not lines:
            continue
        label = next((ln for ln in lines if _extract_heading(ln)), f"Page {page_num}")
        subnodes = []
        for ln in lines:
            if ln == label or len(ln) < 12:
                continue
            subnodes.append({"label": ln[:90], "page": page_num})
            if len(subnodes) >= 4:
                break
        children.append(
            {
                "label": label[:80],
                "page": page_num,
                "children": subnodes,
            }
        )
    return {"root": root[:80], "children": children}


def _build_revision(pages: list[dict[str, Any]], topic: str | None) -> dict[str, Any]:
    sents = _filter_by_topic(_sentences(pages), topic)
    ranked = sorted(
        sents,
        key=lambda s: (
            s["field"] != "Passage",
            bool(re.search(r"\d", s["text"])),
            len(_tokenize(s["text"])),
        ),
        reverse=True,
    )
    bullets = [
        {
            "text": s["text"][:200],
            "page_number": s["page_number"],
            "topic": _topic_from_text(s["text"]),
        }
        for s in ranked[:20]
    ]
    return {"bullets": bullets}


def _build_level(
    pages: list[dict[str, Any]], kind: str, topic: str | None
) -> dict[str, Any]:
    sents = _filter_by_topic(_sentences(pages), topic)
    if kind == "beginner":
        ordered = sorted(sents, key=lambda s: len(s["text"]))
        items = [
            {
                "summary": s["text"][:180],
                "page_number": s["page_number"],
                "plain_tip": f"Key idea on page {s['page_number']}: focus on {s['field'] if s['field'] != 'Passage' else _topic_from_text(s['text'])}.",
            }
            for s in ordered[:12]
        ]
        return {"level": "beginner", "points": items}
    ordered = sorted(
        sents,
        key=lambda s: (
            bool(_FORMULA_CHARS.search(s["text"])),
            len(_tokenize(s["text"])),
            len(s["text"]),
        ),
        reverse=True,
    )
    items = [
        {
            "detail": s["text"][:320],
            "field": s["field"],
            "page_number": s["page_number"],
            "keywords": _tokenize(s["text"])[:6],
        }
        for s in ordered[:16]
    ]
    return {"level": "advanced", "points": items}


def _build_marks_outline(
    pages: list[dict[str, Any]], marks: int, topic: str | None
) -> dict[str, Any]:
    if marks not in (2, 5, 8, 10):
        raise ValueError("marks must be one of 2, 5, 8, or 10.")
    sents = _filter_by_topic(_sentences(pages), topic)
    defs = _build_definitions(pages, topic)["definitions"]
    lead_def = defs[0] if defs else None
    focus_topic = topic.strip() if topic and topic.strip() else (
        lead_def["term"] if lead_def else _topic_from_text(sents[0]["text"]) if sents else "Topic"
    )

    sections: list[dict[str, Any]] = []
    if marks == 2:
        intro = (
            f"{lead_def['term']}: {lead_def['definition']}"
            if lead_def
            else (sents[0]["text"] if sents else "No matching passage found.")
        )
        intro_page = lead_def["page_number"] if lead_def else (sents[0]["page_number"] if sents else 1)
        sections.append(
            {
                "heading": "Definition / Core Fact",
                "points": [{"text": intro[:220], "page_number": intro_page}],
            }
        )
        if len(sents) > 1:
            sections.append(
                {
                    "heading": "Key Fact",
                    "points": [{"text": sents[1]["text"][:180], "page_number": sents[1]["page_number"]}],
                }
            )
    elif marks == 5:
        intro_src = lead_def or (sents[0] if sents else None)
        sections.append(
            {
                "heading": "Introduction",
                "points": [
                    {
                        "text": (
                            f"{intro_src['term']}: {intro_src['definition']}"
                            if lead_def
                            else intro_src["text"]
                        )[:220],
                        "page_number": intro_src["page_number"],
                    }
                ]
                if intro_src
                else [],
            }
        )
        sections.append(
            {
                "heading": "Key Points",
                "points": [
                    {"text": s["text"][:220], "page_number": s["page_number"]}
                    for s in sents[1:5]
                ],
            }
        )
        conclusion = sents[-1] if sents else None
        if conclusion:
            sections.append(
                {
                    "heading": "Conclusion",
                    "points": [{"text": conclusion["text"][:200], "page_number": conclusion["page_number"]}],
                }
            )
    else:
        # 8 or 10 marks
        point_cap = 5 if marks == 8 else 7
        intro_src = lead_def or (sents[0] if sents else None)
        sections.append(
            {
                "heading": "Introduction & Definition",
                "points": [
                    {
                        "text": (
                            f"{intro_src['term']}: {intro_src['definition']}"
                            if lead_def
                            else intro_src["text"]
                        )[:260],
                        "page_number": intro_src["page_number"],
                    }
                ]
                if intro_src
                else [],
            }
        )
        sections.append(
            {
                "heading": "Detailed Explanation",
                "points": [
                    {"text": s["text"][:280], "page_number": s["page_number"]}
                    for s in sents[1 : 1 + point_cap]
                ],
            }
        )
        evidence_quotes = [
            s for s in sents if s["field"] != "Passage" or re.search(r"\d", s["text"])
        ][:3]
        sections.append(
            {
                "heading": "Evidence Quotes & Examples",
                "points": [
                    {"text": s["text"][:260], "page_number": s["page_number"]}
                    for s in (evidence_quotes or sents[:2])
                ],
            }
        )
        if sents:
            sections.append(
                {
                    "heading": "Summary & Exam Takeaways",
                    "points": [
                        {"text": sents[-1]["text"][:220], "page_number": sents[-1]["page_number"]}
                    ],
                }
            )

    return {
        "marks": marks,
        "topic": focus_topic,
        "sections": sections,
        "disclaimer": EXTRACTIVE_DISCLAIMER,
    }


def build_study_material(
    pages: list[dict[str, Any]],
    filename: str,
    kind: str,
    marks: int = 5,
    topic: str | None = None,
) -> dict[str, Any]:
    """Build deterministic, extractive study material from stored PDF pages."""
    safe_pages = [
        {"page_number": int(p.get("page_number") or 1), "content": str(p.get("content") or "")}
        for p in pages
    ]
    if kind == "notes":
        data = _build_notes(safe_pages, topic)
    elif kind == "concepts":
        data = _build_concepts(safe_pages, topic)
    elif kind == "definitions":
        data = _build_definitions(safe_pages, topic)
    elif kind == "formulas":
        data = _build_formulas(safe_pages, topic)
    elif kind == "mindmap":
        data = _build_mindmap(safe_pages, filename, topic)
    elif kind == "revision":
        data = _build_revision(safe_pages, topic)
    elif kind in ("beginner", "advanced"):
        data = _build_level(safe_pages, kind, topic)
    elif kind == "marks":
        data = _build_marks_outline(safe_pages, marks, topic)
    else:
        raise ValueError(f"Unsupported study material kind: {kind}")

    return {
        "kind": kind,
        "filename": filename,
        "topic": topic.strip() if topic else None,
        "disclaimer": EXTRACTIVE_DISCLAIMER,
        **data,
    }


def _extract_syllabus_topics(syllabus_pages: list[dict[str, Any]]) -> list[str]:
    topics: list[str] = []
    seen: set[str] = set()
    for _, line in _split_lines(syllabus_pages):
        cleaned = _TOPIC_PREFIX_RE.sub("", line).strip(" :.-–")
        if len(cleaned) < 4 or len(cleaned) > 120:
            continue
        if len(_tokenize(cleaned)) == 0:
            continue
        key = cleaned.casefold()
        if key in seen:
            continue
        seen.add(key)
        topics.append(cleaned)
        if len(topics) >= 60:
            break
    return topics


def map_syllabus(
    syllabus_pages: list[dict[str, Any]],
    reference_docs: list[dict[str, Any]],
) -> dict[str, Any]:
    """Map syllabus topics against reference PDF pages via normalized token overlap."""
    topics = _extract_syllabus_topics(syllabus_pages)
    indexed_pages: list[dict[str, Any]] = []
    for doc in reference_docs:
        doc_id = str(doc.get("document_id") or "")
        fname = str(doc.get("filename") or "Document.pdf")
        for p in doc.get("pages") or []:
            content = _clean_text(str(p.get("content") or ""))
            toks = _token_set(content)
            if not toks:
                continue
            indexed_pages.append(
                {
                    "document_id": doc_id,
                    "filename": fname,
                    "page_number": int(p.get("page_number") or 1),
                    "tokens": toks,
                }
            )

    mapped: list[dict[str, Any]] = []
    counts = {"covered": 0, "partial": 0, "missing": 0}
    for topic in topics:
        t_tokens = _token_set(topic)
        best_score = 0.0
        matches: list[dict[str, Any]] = []
        for page in indexed_pages:
            overlap = len(t_tokens & page["tokens"]) / len(t_tokens) if t_tokens else 0.0
            if overlap > best_score:
                best_score = overlap
            if overlap >= 0.2:
                matches.append(
                    {
                        "document_id": page["document_id"],
                        "filename": page["filename"],
                        "page_number": page["page_number"],
                        "overlap": round(overlap, 2),
                    }
                )
        matches.sort(key=lambda m: m["overlap"], reverse=True)
        if best_score >= 0.5:
            status = "covered"
        elif best_score >= 0.2:
            status = "partial"
        else:
            status = "missing"
        counts[status] += 1
        mapped.append(
            {
                "topic": topic,
                "status": status,
                "coverage": round(best_score, 2),
                "matches": matches[:5],
            }
        )

    total = len(mapped)
    readiness_pct = round(
        ((counts["covered"] + 0.5 * counts["partial"]) / total) * 100, 1
    ) if total else 0.0
    return {
        "topics": mapped,
        "summary": {
            "total": total,
            **counts,
            "readiness_pct": readiness_pct,
        },
        "disclaimer": EXTRACTIVE_DISCLAIMER,
    }


def analyze_pyq(papers: list[dict[str, Any]]) -> dict[str, Any]:
    """Extract and cluster repeated questions across past papers."""
    extracted: list[dict[str, Any]] = []
    for paper in papers:
        doc_id = str(paper.get("document_id") or "")
        fname = str(paper.get("filename") or "Paper.pdf")
        for page_num, line in _split_lines(paper.get("pages") or []):
            if len(line) < 12 or len(line) > 320:
                continue
            m = _QUESTION_RE.match(line)
            if not m:
                continue
            q_text = m.group(1).strip()
            toks = _token_set(q_text)
            if len(toks) < 2:
                continue
            extracted.append(
                {
                    "question": q_text,
                    "tokens": toks,
                    "topic": _topic_from_text(q_text),
                    "document_id": doc_id,
                    "filename": fname,
                    "page_number": page_num,
                }
            )

    clusters: list[dict[str, Any]] = []
    for item in extracted:
        placed = False
        for cluster in clusters:
            if _jaccard(item["tokens"], cluster["tokens"]) >= 0.45:
                cluster["occurrences"].append(
                    {
                        "question": item["question"],
                        "document_id": item["document_id"],
                        "filename": item["filename"],
                        "page_number": item["page_number"],
                    }
                )
                cluster["tokens"] |= item["tokens"]
                placed = True
                break
        if not placed:
            clusters.append(
                {
                    "representative": item["question"],
                    "topic": item["topic"],
                    "tokens": set(item["tokens"]),
                    "occurrences": [
                        {
                            "question": item["question"],
                            "document_id": item["document_id"],
                            "filename": item["filename"],
                            "page_number": item["page_number"],
                        }
                    ],
                }
            )

    topic_freq: Counter[str] = Counter()
    formatted_clusters: list[dict[str, Any]] = []
    for c in clusters:
        freq = len(c["occurrences"])
        papers_seen = len({o["document_id"] or o["filename"] for o in c["occurrences"]})
        priority = "high" if (freq >= 3 or papers_seen >= 2) else ("medium" if freq == 2 else "low")
        topic_freq[c["topic"]] += freq
        formatted_clusters.append(
            {
                "question": c["representative"],
                "topic": c["topic"],
                "frequency": freq,
                "papers_count": papers_seen,
                "priority": priority,
                "occurrences": c["occurrences"][:10],
            }
        )
    formatted_clusters.sort(key=lambda c: (c["frequency"], c["papers_count"]), reverse=True)

    topics_summary = [
        {
            "topic": t,
            "frequency": count,
            "priority": "high" if count >= 3 else ("medium" if count == 2 else "low"),
        }
        for t, count in topic_freq.most_common(25)
    ]

    return {
        "total_questions": len(extracted),
        "papers_analyzed": len(papers),
        "clusters": formatted_clusters[:40],
        "topics": topics_summary,
        "disclaimer": PYQ_DISCLAIMER,
    }


def generate_exam(
    pages: list[dict[str, Any]],
    filename: str,
    mode: str = "mcq",
    difficulty: str = "medium",
    count: int = 10,
) -> dict[str, Any]:
    """Generate grounded MCQ, short, descriptive, viva, or mixed mock exam prompts."""
    safe_count = max(1, min(30, int(count)))
    rows, _ = extract(pages)
    cards = tool_study(rows)
    sents = _sentences(pages)

    questions: list[dict[str, Any]] = []
    idx = 0

    def _next_mcq(card: dict[str, Any]) -> dict[str, Any]:
        nonlocal idx
        idx += 1
        return {
            "id": f"q{idx}",
            "type": "mcq",
            "prompt": card["prompt"],
            "choices": card["choices"],
            "answer": card["answer"],
            "evidence": card["evidence"],
            "page_number": int(card["page"]),
            "topic": _topic_from_text(card["evidence"]),
            "difficulty": difficulty,
        }

    def _next_open(sent: dict[str, Any], q_type: str) -> dict[str, Any]:
        nonlocal idx
        idx += 1
        topic = sent["field"] if sent["field"] != "Passage" else _topic_from_text(sent["text"])
        if q_type == "short":
            prompt = f"Briefly explain the key point about {topic} referenced on page {sent['page_number']}."
        elif q_type == "descriptive":
            prompt = f"Discuss {topic} in detail using supporting facts from the document (page {sent['page_number']})."
        else:
            prompt = f"Viva: How would you concisely defend or explain '{topic}'?"
        return {
            "id": f"q{idx}",
            "type": q_type,
            "prompt": prompt,
            "choices": [],
            "answer": sent["text"][:320],
            "evidence": sent["text"][:320],
            "page_number": sent["page_number"],
            "topic": topic,
            "difficulty": difficulty,
        }

    if mode == "mcq":
        for card in cards[:safe_count]:
            questions.append(_next_mcq(card))
        for sent in sents:
            if len(questions) >= safe_count:
                break
            questions.append(_next_open(sent, "short"))
    elif mode in ("short", "descriptive", "viva"):
        ordered = (
            sorted(sents, key=lambda s: len(s["text"]), reverse=(difficulty == "hard"))
            if difficulty in ("easy", "hard")
            else sents
        )
        for sent in ordered[:safe_count]:
            questions.append(_next_open(sent, mode))
    else:
        # mock: mix of MCQ, short, descriptive
        mcq_target = max(1, round(safe_count * 0.5))
        for card in cards[:mcq_target]:
            questions.append(_next_mcq(card))
        open_types = ["short", "descriptive", "viva"]
        for i, sent in enumerate(sents):
            if len(questions) >= safe_count:
                break
            questions.append(_next_open(sent, open_types[i % len(open_types)]))

    stem = re.sub(r"\.pdf$", "", filename, flags=re.I)
    return {
        "title": f"{stem} — {mode.upper()} Exam",
        "mode": mode,
        "difficulty": difficulty,
        "questions": questions[:safe_count],
        "disclaimer": EXTRACTIVE_DISCLAIMER,
    }


def score_exam(
    questions: list[dict[str, Any]],
    answers: dict[str, Any],
) -> dict[str, Any]:
    """Score MCQ answers exactly and open-ended answers via extractive keyword overlap."""
    results: list[dict[str, Any]] = []
    total = len(questions)
    earned = 0.0
    weak_counter: Counter[str] = Counter()

    for q in questions:
        qid = str(q.get("id") or "")
        qtype = str(q.get("type") or "mcq")
        expected = str(q.get("answer") or "").strip()
        given = str(answers.get(qid, "") or "").strip()
        topic = str(q.get("topic") or "General")

        if qtype == "mcq":
            is_correct = bool(given) and given.casefold() == expected.casefold()
            pts = 1.0 if is_correct else 0.0
            rubric_note = "Exact objective match."
        else:
            exp_tokens = _token_set(expected)
            giv_tokens = _token_set(given)
            if not giv_tokens:
                pts = 0.0
            elif not exp_tokens:
                pts = 1.0 if given else 0.0
            else:
                overlap = len(exp_tokens & giv_tokens) / len(exp_tokens)
                pts = round(min(1.0, overlap / 0.55), 2)
            is_correct = pts >= 0.6
            rubric_note = "Extractive keyword-overlap rubric (self-check against evidence quote)."

        earned += pts
        if not is_correct:
            weak_counter[topic] += 1

        results.append(
            {
                "id": qid,
                "type": qtype,
                "topic": topic,
                "page_number": int(q.get("page_number") or 1),
                "given": given,
                "expected": expected,
                "evidence": str(q.get("evidence") or expected),
                "score": pts,
                "correct": is_correct,
                "rubric": rubric_note,
            }
        )

    earned_rounded = round(earned, 2)
    pct = round((earned_rounded / total) * 100, 1) if total else 0.0
    return {
        "score": earned_rounded,
        "total": total,
        "percentage": pct,
        "results": results,
        "weak_topics": [topic for topic, _ in weak_counter.most_common(6)],
        "rubric": "MCQs use exact matching; open-ended answers use transparent extractive keyword overlap.",
    }


def compute_achievements(stats: dict[str, Any]) -> list[dict[str, Any]]:
    """Compute earned/locked study badges from aggregate user stats."""
    cards_total = int(stats.get("flashcards_count") or 0)
    streak = int(stats.get("streak_days") or 0)
    best_mock = float(stats.get("best_mock_pct") or 0.0)
    syllabus_maps = int(stats.get("syllabus_maps_count") or 0)
    pyq_analyses = int(stats.get("pyq_analyses_count") or 0)

    return [
        {
            "id": "first_deck",
            "title": "First Deck",
            "description": "Generate your first flashcard deck from a PDF.",
            "earned": cards_total >= 1,
            "progress": min(cards_total, 1),
            "target": 1,
        },
        {
            "id": "streak_7",
            "title": "7-Day Streak",
            "description": "Study flashcards or complete exams for 7 consecutive days.",
            "earned": streak >= 7,
            "progress": min(streak, 7),
            "target": 7,
        },
        {
            "id": "mock_master",
            "title": "Mock Master",
            "description": "Score 80% or higher on an exam attempt.",
            "earned": best_mock >= 80.0,
            "progress": round(min(best_mock, 80.0), 1),
            "target": 80,
        },
        {
            "id": "syllabus_mapped",
            "title": "Syllabus Mapped",
            "description": "Map a syllabus PDF against your reference notes.",
            "earned": syllabus_maps >= 1,
            "progress": min(syllabus_maps, 1),
            "target": 1,
        },
        {
            "id": "pyq_analyst",
            "title": "PYQ Analyst",
            "description": "Analyze past-year question papers for repeated topics.",
            "earned": pyq_analyses >= 1,
            "progress": min(pyq_analyses, 1),
            "target": 1,
        },
    ]


def build_schedule(
    topics: list[Any],
    exam_date: date | str | None,
    daily_goal_minutes: int = 45,
    *,
    completed_topics: list[str] | None = None,
    today: date | None = None,
) -> list[dict[str, Any]]:
    """Distribute uncompleted topics across remaining days until exam_date."""
    completed = {t.casefold() for t in (completed_topics or [])}
    pending: list[str] = []
    for t in topics:
        label = t.get("topic") if isinstance(t, dict) else str(t)
        label = str(label or "").strip()
        if label and label.casefold() not in completed:
            pending.append(label)
    if not pending:
        return []

    start = today or date.today()
    target = exam_date
    if isinstance(target, str) and target:
        target = date.fromisoformat(target)
    if isinstance(target, date) and target >= start:
        days_left = max(1, (target - start).days + 1)
    else:
        days_left = max(1, min(len(pending), 7))

    days_used = min(days_left, len(pending))
    schedule: list[dict[str, Any]] = []
    per_day_base, extra = divmod(len(pending), days_used)
    cursor = 0
    goal = max(10, min(600, int(daily_goal_minutes or 45)))
    for day_idx in range(days_used):
        take = per_day_base + (1 if day_idx < extra else 0)
        batch = pending[cursor : cursor + take]
        cursor += take
        if not batch:
            continue
        schedule.append(
            {
                "date": (start + timedelta(days=day_idx)).isoformat(),
                "minutes": goal,
                "topics": batch,
            }
        )
    return schedule
