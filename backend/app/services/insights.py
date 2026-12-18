"""Auto-extracted Glossary / Key Terms and Hierarchical Document Outline (Mind-Map)."""

from __future__ import annotations

from collections import Counter
import json
import logging
import re
from typing import Any

from app.models import DocumentInsightsResponse, GlossaryItem, OutlineNode
from app.services.llm_provider import BaseLLMProvider, CircuitOpenError

logger = logging.getLogger(__name__)

_SURFACE_WORD_RE = re.compile(r"\b[A-Za-z][A-Za-z0-9\-]{3,}\b")
_GLOSSARY_STOPWORDS = {
    "about", "above", "across", "after", "against", "among", "another", "around", "based", "because",
    "before", "being", "below", "between", "could", "different", "document", "does", "during", "each",
    "either", "every", "first", "found", "from", "further", "given", "having", "however", "important",
    "include", "includes", "including", "into", "large", "later", "many", "more", "most", "other",
    "others", "overall", "page", "pages", "paper", "part", "section", "several", "should", "shown",
    "shows", "since", "some", "specific", "study", "such", "than", "that", "their", "them", "then",
    "there", "these", "they", "this", "those", "through", "under", "used", "using", "very", "what",
    "when", "where", "which", "while", "with", "within", "without", "would",
}

_ACRONYM_DEF_RE = re.compile(
    r"\b([A-Z][A-Za-z0-9\-/]{2,}(?:\s+[A-Z][A-Za-z0-9\-/]{2,}){0,3})\s+\(([A-Z]{2,8})\)"
)
_REVERSE_ACRONYM_RE = re.compile(
    r"\b([A-Z][A-Za-z0-9\-]{1,8})\s+\(([A-Z][A-Za-z0-9\-/\s]{4,48})\)"
)
_INLINE_DEF_RE = re.compile(
    r"\b([A-Z][A-Za-z0-9\-]{2,}(?:\s+[A-Za-z0-9\-]{2,}){0,2})\s+(?:is defined as|refers to|means|represents)\s+([^.;:\n]{15,160})"
)


def build_document_outline(
    filename: str,
    chunks: list[dict[str, Any]],
    pages: list[dict[str, Any]],
) -> OutlineNode:
    """Build a deterministic hierarchical outline / mind-map tree from headings and sections."""
    sections: dict[str, list[dict[str, Any]]] = {}
    for ch in chunks:
        heading = str(ch.get("section_heading") or "").strip()
        if not heading:
            heading = f"Page {int(ch.get('page_number', 1))} Section"
        sections.setdefault(heading, []).append(ch)

    children: list[OutlineNode] = []
    for heading, sec_chunks in list(sections.items())[:14]:
        first_page = min(int(c.get("page_number", 1)) for c in sec_chunks)
        sub_nodes: list[OutlineNode] = []
        for ch in sec_chunks[:3]:
            sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", str(ch.get("content", ""))) if len(s.strip()) >= 28]
            snippet = sentences[0][:120] if sentences else str(ch.get("content", ""))[:120]
            if snippet:
                sub_nodes.append(
                    OutlineNode(
                        title=snippet,
                        page_number=int(ch.get("page_number", first_page)),
                        children=[],
                    )
                )
        children.append(
            OutlineNode(
                title=heading,
                page_number=first_page,
                children=sub_nodes,
            )
        )

    if not children and pages:
        children = [
            OutlineNode(
                title=(p.get("text") or f"Page {p.get('page_number', 1)}")[:90],
                page_number=int(p.get("page_number", 1)),
                children=[],
            )
            for p in pages[:8]
        ]

    return OutlineNode(title=filename, page_number=1, children=children)


def extract_offline_glossary(chunks: list[dict[str, Any]], max_terms: int = 12) -> list[GlossaryItem]:
    """Extract glossary definitions & high-salience domain terms deterministically."""
    items: list[GlossaryItem] = []
    seen: set[str] = set()
    term_counts: Counter[str] = Counter()
    display_case: dict[str, str] = {}

    for ch in chunks:
        text = str(ch.get("content") or "")
        page_num = int(ch.get("page_number", 1))
        for full_name, acr in _ACRONYM_DEF_RE.findall(text):
            key = acr.lower()
            if key in seen:
                continue
            seen.add(key)
            items.append(
                GlossaryItem(
                    term=f"{acr} ({full_name.strip()})",
                    definition=f"{full_name.strip()}, abbreviated as {acr} in this document.",
                    page_number=page_num,
                    category="Acronym",
                )
            )
        for acr, expansion in _REVERSE_ACRONYM_RE.findall(text):
            key = acr.strip().lower()
            if key in seen or len(expansion.split()) < 2:
                continue
            seen.add(key)
            items.append(
                GlossaryItem(
                    term=f"{acr.strip()} ({expansion.strip()})",
                    definition=f"{acr.strip()} stands for {expansion.strip()}.",
                    page_number=page_num,
                    category="Acronym",
                )
            )
        for term, defn in _INLINE_DEF_RE.findall(text):
            key = term.strip().lower()
            if key in seen or len(key) < 3:
                continue
            seen.add(key)
            items.append(
                GlossaryItem(
                    term=term.strip(),
                    definition=defn.strip().rstrip(".") + ".",
                    page_number=page_num,
                    category="Definition",
                )
            )
        for raw_tok in _SURFACE_WORD_RE.findall(text):
            low = raw_tok.lower()
            if len(low) >= 5 and low not in _GLOSSARY_STOPWORDS and not low.isdigit():
                term_counts[low] += 1
                if low not in display_case or raw_tok[0].isupper():
                    display_case[low] = raw_tok

    if len(items) < max_terms:
        for tok, _freq in term_counts.most_common(30):
            if tok in seen:
                continue
            ctx_chunk = next((c for c in chunks if tok in str(c.get("content", "")).lower()), None)
            if not ctx_chunk:
                continue
            seen.add(tok)
            snippet = str(ctx_chunk.get("content") or "").replace("\n", " ")[:150]
            label = display_case.get(tok, tok.capitalize())
            if label.islower():
                label = label.capitalize()
            items.append(
                GlossaryItem(
                    term=label,
                    definition=f"Key recurring concept discussed in context: \"{snippet}...\"",
                    page_number=int(ctx_chunk.get("page_number", 1)),
                    category="Key Term",
                )
            )
            if len(items) >= max_terms:
                break

    return items[:max_terms]


def _parse_glossary_json(raw: str) -> list[GlossaryItem]:
    match = re.search(r"\[.*\]", raw or "", re.S)
    if not match:
        return []
    try:
        parsed = json.loads(match.group(0))
    except json.JSONDecodeError:
        return []
    out: list[GlossaryItem] = []
    for item in parsed:
        if isinstance(item, dict) and item.get("term") and item.get("definition"):
            out.append(
                GlossaryItem(
                    term=str(item["term"])[:100],
                    definition=str(item["definition"])[:360],
                    page_number=max(1, int(item.get("page_number") or 1)),
                    category=str(item.get("category") or "Concept")[:40],
                )
            )
    return out[:14]


async def extract_document_insights(
    document: dict[str, Any],
    chunks: list[dict[str, Any]],
    pages: list[dict[str, Any]],
    ai_client: BaseLLMProvider,
) -> DocumentInsightsResponse:
    """Return glossary terms + hierarchical outline/mind-map tree for a document."""
    outline = build_document_outline(str(document["filename"]), chunks, pages)
    offline_glossary = extract_offline_glossary(chunks, max_terms=12)

    if not ai_client.is_configured:
        return DocumentInsightsResponse(
            document_id=str(document["id"]),
            filename=str(document["filename"]),
            glossary=offline_glossary,
            outline=outline,
            model_used="local-nlp-insights",
            degraded=True,
            degraded_reason="LLM provider not configured; extracted glossary & outline locally.",
        )

    sample = "\n".join(
        f"[Page {c['page_number']}] ({c.get('section_heading') or 'Section'}): {str(c.get('content', ''))[:450]}"
        for c in chunks[:10]
    )
    prompt = (
        f"Extract 8 to 12 key terms and concise definitions from \"{document['filename']}\".\n"
        "Return ONLY valid JSON: "
        '[{"term": "...", "definition": "...", "page_number": 1, "category": "Concept"}]\n\n'
        f"Excerpts:\n{sample}"
    )
    try:
        raw, model_used = await ai_client.generate_text(
            prompt=prompt,
            system_instruction="You extract precise technical glossary entries grounded in the supplied pages.",
            temperature=0.15,
        )
        parsed = _parse_glossary_json(raw)
        return DocumentInsightsResponse(
            document_id=str(document["id"]),
            filename=str(document["filename"]),
            glossary=parsed or offline_glossary,
            outline=outline,
            model_used=model_used,
            degraded=False if parsed else True,
            degraded_reason="" if parsed else "LLM glossary JSON invalid; used local extraction.",
        )
    except (CircuitOpenError, Exception) as exc:
        logger.warning("Insights LLM extraction failed; using local extractor: %s", exc, exc_info=True)
        return DocumentInsightsResponse(
            document_id=str(document["id"]),
            filename=str(document["filename"]),
            glossary=offline_glossary,
            outline=outline,
            model_used="local-nlp-insights",
            degraded=True,
            degraded_reason=f"LLM insights failed ({type(exc).__name__}); using local fallback.",
        )
