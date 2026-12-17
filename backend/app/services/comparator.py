"""Cross-document comparison service identifying similarities, differences, and contradictions."""

from __future__ import annotations

import logging
import re
from typing import Any

from app.models import CompareResponse, SourceCitation
from app.services.llm_provider import BaseLLMProvider, CircuitOpenError
from app.services.multilingual import (
    detect_language,
    language_prompt_instruction,
    localized_fallback_header,
)
from app.services.retrieval import lexical_cross_score, tokenize

logger = logging.getLogger(__name__)


def _select_doc_passages(chunks: list[dict[str, Any]], focus_query: str, limit: int = 6) -> list[dict[str, Any]]:
    if not chunks:
        return []
    if focus_query.strip():
        ranked = sorted(
            chunks,
            key=lambda c: (
                lexical_cross_score(focus_query, c.get("content", ""), c.get("section_heading", "")),
                -int(c.get("page_number", 1)),
            ),
            reverse=True,
        )
        return ranked[:limit]
    # Spread across beginning, middle, and end pages when no focus query is given.
    if len(chunks) <= limit:
        return chunks
    step = max(1, len(chunks) // limit)
    picked = chunks[::step][:limit]
    return picked


def _build_citations(doc: dict[str, Any], passages: list[dict[str, Any]]) -> list[SourceCitation]:
    return [
        SourceCitation(
            chunk_id=str(p.get("id") or f"{doc['id']}:{int(p.get('chunk_index', 0))}"),
            document_id=str(doc["id"]),
            filename=str(doc["filename"]),
            page_number=int(p.get("page_number", 1)),
            chunk_index=int(p.get("chunk_index", 0)),
            section_heading=str(p.get("section_heading") or ""),
            snippet=str(p.get("content") or "")[:240],
            hybrid_score=float(
                round(lexical_cross_score(p.get("content", ""), p.get("content", "")), 4)
            ),
        )
        for p in passages[:4]
    ]


def _extract_bullet_section(text: str, heading: str) -> list[str]:
    pattern = re.compile(
        rf"#{{1,3}}\s*{re.escape(heading)}[^\n]*\n(.*?)(?=\n#{{1,3}}\s|\Z)",
        re.I | re.S,
    )
    match = pattern.search(text or "")
    if not match:
        return []
    lines = [re.sub(r"^[-*\d.)\s]+", "", ln).strip() for ln in match.group(1).splitlines()]
    return [ln for ln in lines if len(ln) >= 6][:6]


def _offline_compare(
    doc_a: dict[str, Any],
    passages_a: list[dict[str, Any]],
    doc_b: dict[str, Any],
    passages_b: list[dict[str, Any]],
    lang: str,
    model_used: str,
    degraded: bool,
    degraded_reason: str,
) -> CompareResponse:
    text_a = " ".join(p.get("content", "") for p in passages_a)
    text_b = " ".join(p.get("content", "") for p in passages_b)
    tokens_a = set(tokenize(text_a))
    tokens_b = set(tokenize(text_b))
    shared = sorted([t for t in (tokens_a & tokens_b) if len(t) >= 4])[:8]
    only_a = sorted([t for t in (tokens_a - tokens_b) if len(t) >= 5])[:6]
    only_b = sorted([t for t in (tokens_b - tokens_a) if len(t) >= 5])[:6]

    p_a = passages_a[0]["page_number"] if passages_a else 1
    p_b = passages_b[0]["page_number"] if passages_b else 1
    name_a = doc_a["filename"]
    name_b = doc_b["filename"]

    similarities = [
        f"Both documents cover overlapping concepts ({', '.join(shared)}) across [{name_a}, Page {p_a}] and [{name_b}, Page {p_b}]."
        if shared
        else f"Both [{name_a}, Page {p_a}] and [{name_b}, Page {p_b}] discuss technical subjects in the workspace."
    ]
    differences = [
        f"{name_a} emphasizes terms such as {', '.join(only_a) or 'domain specifics'} [{name_a}, Page {p_a}].",
        f"{name_b} emphasizes terms such as {', '.join(only_b) or 'alternative topics'} [{name_b}, Page {p_b}].",
    ]
    contradictions = [
        f"Check quantitative figures and assumptions separately: {passages_a[0].get('content', '')[:120]}... [{name_a}, Page {p_a}] vs. {passages_b[0].get('content', '')[:120]}... [{name_b}, Page {p_b}]."
        if passages_a and passages_b
        else "No explicit numerical contradiction detected from sampled excerpts."
    ]

    header = localized_fallback_header(lang, "compare")
    md = "\n".join(
        [
            f"## {header}: {name_a} vs {name_b}",
            "",
            "### Similarities",
            *[f"- {item}" for item in similarities],
            "",
            "### Key Differences",
            *[f"- {item}" for item in differences],
            "",
            "### Potential Contradictions & Nuances",
            *[f"- {item}" for item in contradictions],
        ]
    )
    return CompareResponse(
        document_id_a=str(doc_a["id"]),
        filename_a=name_a,
        document_id_b=str(doc_b["id"]),
        filename_b=name_b,
        language=lang,
        comparison_markdown=md,
        similarities=similarities,
        differences=differences,
        contradictions=contradictions,
        citations_a=_build_citations(doc_a, passages_a),
        citations_b=_build_citations(doc_b, passages_b),
        model_used=model_used,
        degraded=degraded,
        degraded_reason=degraded_reason,
    )


async def compare_documents(
    doc_a: dict[str, Any],
    chunks_a: list[dict[str, Any]],
    doc_b: dict[str, Any],
    chunks_b: list[dict[str, Any]],
    ai_client: BaseLLMProvider,
    focus_query: str = "",
    language: str = "auto",
) -> CompareResponse:
    """Compare two PDFs across similarities, differences, and contradictions with dual citations."""
    lang = detect_language(focus_query, explicit=language)
    passages_a = _select_doc_passages(chunks_a, focus_query, limit=6)
    passages_b = _select_doc_passages(chunks_b, focus_query, limit=6)

    if not ai_client.is_configured:
        return _offline_compare(
            doc_a,
            passages_a,
            doc_b,
            passages_b,
            lang=lang,
            model_used="offline-comparator",
            degraded=True,
            degraded_reason="LLM provider is not configured; using local comparison analysis.",
        )

    excerpts_a = "\n".join(
        f"[{doc_a['filename']}, Page {p['page_number']}]: {p['content'][:650]}" for p in passages_a
    )
    excerpts_b = "\n".join(
        f"[{doc_b['filename']}, Page {p['page_number']}]: {p['content'][:650]}" for p in passages_b
    )
    focus_line = f"Comparison focus: {focus_query}\n" if focus_query.strip() else ""
    system_instruction = (
        "You compare two PDF documents rigorously using only the supplied excerpts. "
        "Cite every claim with literal [Filename, Page X] markers from the excerpts. "
        + language_prompt_instruction(lang)
    )
    prompt = (
        f"{focus_line}"
        f"Document A ({doc_a['filename']}):\n{excerpts_a}\n\n"
        f"Document B ({doc_b['filename']}):\n{excerpts_b}\n\n"
        "Structure your response with these exact Markdown headings:\n"
        "### Similarities\n(bullets with citations)\n"
        "### Differences\n(bullets with citations)\n"
        "### Contradictions\n(bullets noting conflicting claims/metrics, or state none observed in retrieved pages)\n"
    )
    try:
        answer, model_used = await ai_client.generate_text(
            prompt=prompt,
            system_instruction=system_instruction,
            temperature=0.2,
        )
        return CompareResponse(
            document_id_a=str(doc_a["id"]),
            filename_a=str(doc_a["filename"]),
            document_id_b=str(doc_b["id"]),
            filename_b=str(doc_b["filename"]),
            language=lang,
            comparison_markdown=answer.strip(),
            similarities=_extract_bullet_section(answer, "Similarities"),
            differences=_extract_bullet_section(answer, "Differences"),
            contradictions=_extract_bullet_section(answer, "Contradictions"),
            citations_a=_build_citations(doc_a, passages_a),
            citations_b=_build_citations(doc_b, passages_b),
            model_used=model_used,
            degraded=False,
            degraded_reason="",
        )
    except (CircuitOpenError, Exception) as exc:
        logger.warning("Document comparison LLM failed; returning local comparator: %s", exc, exc_info=True)
        return _offline_compare(
            doc_a,
            passages_a,
            doc_b,
            passages_b,
            lang=lang,
            model_used="offline-comparator",
            degraded=True,
            degraded_reason=f"LLM comparison failed ({type(exc).__name__}); answered by local fallback.",
        )
