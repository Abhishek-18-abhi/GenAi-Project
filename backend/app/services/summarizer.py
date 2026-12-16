"""Adaptive PDF summarization using Direct and Map-Reduce strategies."""

from datetime import datetime, timezone

from app.models import DocumentSummary, SummaryMode
from app.services.llm_client import GeminiAIClient

_DIRECT_CHAR_THRESHOLD = 28_000
_BATCH_CHAR_LIMIT = 11_000

_MODE_INSTRUCTIONS: dict[SummaryMode, str] = {
    "executive": (
        "Write a crisp Executive Summary in Markdown with: "
        "1) One-paragraph overview, 2) Core Purpose & Thesis, 3) 4-6 Key Findings with [Page X] citations."
    ),
    "bullets": (
        "Write structured bullet-point takeaways grouped under clear topic headings. "
        "Every major point must cite its page number like [Page X]."
    ),
    "detailed": (
        "Write a comprehensive section-by-section summary covering methodology, arguments, "
        "examples, and conclusions. Cite page numbers like [Page X] throughout."
    ),
    "study_notes": (
        "Create student-friendly Study Notes in Markdown with: "
        "1) Key Concepts & Definitions, 2) Important Facts/Formulas, 3) 5 Practice Q&A Flashcards "
        "grounded strictly in the document with [Page X] references."
    ),
}

_SUMMARIZER_SYSTEM = (
    "You are an expert academic and technical document summarizer. "
    "Summarize strictly from the provided PDF excerpts. Do not invent facts or external citations. "
    "Preserve exact terminology, numbers, and [Page X] citations."
)


def _format_chunks_with_pages(chunks: list[dict]) -> str:
    """Group chunks with clear page markers for prompt grounding."""
    sections: list[str] = []
    for ch in chunks:
        sections.append(f"[Page {ch['page_number']}]\n{ch['content']}")
    return "\n\n".join(sections)


def _build_extractive_fallback(chunks: list[dict], mode: SummaryMode) -> str:
    """Build a clean structured extractive summary from document pages."""
    sample_lines = []
    seen_pages: set[int] = set()
    limit = 10 if mode == "detailed" else 8
    for ch in chunks:
        page = int(ch["page_number"])
        if page in seen_pages and len(chunks) > limit:
            continue
        seen_pages.add(page)
        excerpt = " ".join(ch["content"].split())[:260].strip()
        sample_lines.append(f"- **[Page {page}]** {excerpt}")
        if len(sample_lines) >= limit:
            break

    headings = {
        "executive": "Executive Overview",
        "bullets": "Key Takeaways",
        "detailed": "Detailed Section Breakdown",
        "study_notes": "Study Notes & Core Concepts",
    }
    heading = headings.get(mode, "Document Highlights")
    joined = "\n".join(sample_lines) or "- No readable text excerpts available."
    return f"### {heading}\n\n{joined}"


async def generate_document_summary(
    document_id: str,
    filename: str,
    chunks: list[dict],
    existing_summaries: dict[str, str],
    ai_client: GeminiAIClient,
    mode: SummaryMode = "executive",
    force_refresh: bool = False,
) -> DocumentSummary:
    """Summarize a document using Direct synthesis or Map-Reduce for large PDFs."""
    now_iso = datetime.now(timezone.utc).isoformat()
    if not force_refresh and mode in existing_summaries and existing_summaries[mode]:
        return DocumentSummary(
            document_id=document_id,
            mode=mode,
            content=existing_summaries[mode],
            model_used=ai_client.settings.gemini_model,
            strategy="direct",
            cached=True,
            generated_at=now_iso,
        )

    if not ai_client.is_configured:
        content = _build_extractive_fallback(chunks, mode)
        return DocumentSummary(
            document_id=document_id,
            mode=mode,
            content=content,
            model_used="extractive_fallback",
            strategy="extractive_fallback",
            cached=False,
            generated_at=now_iso,
        )

    total_chars = sum(len(ch["content"]) for ch in chunks)
    mode_prompt = _MODE_INSTRUCTIONS[mode]

    if total_chars <= _DIRECT_CHAR_THRESHOLD:
        context = _format_chunks_with_pages(chunks)
        prompt = (
            f"Document: {filename}\n"
            f"Task: {mode_prompt}\n\n"
            f"PDF Content:\n{context}"
        )
        content, model_used = await ai_client.generate_text(
            prompt=prompt,
            system_instruction=_SUMMARIZER_SYSTEM,
            model=ai_client.settings.gemini_model,
            temperature=0.2,
        )
        strategy = "direct"
    else:
        # Map phase: condense manageable page batches using the fast model
        batches: list[list[dict]] = []
        current_batch: list[dict] = []
        current_len = 0
        for ch in chunks:
            ch_len = len(ch["content"])
            if current_batch and current_len + ch_len > _BATCH_CHAR_LIMIT:
                batches.append(current_batch)
                current_batch = []
                current_len = 0
            current_batch.append(ch)
            current_len += ch_len
        if current_batch:
            batches.append(current_batch)

        partial_summaries: list[str] = []
        for idx, batch in enumerate(batches, start=1):
            p_start = batch[0]["page_number"]
            p_end = batch[-1]["page_number"]
            batch_text = _format_chunks_with_pages(batch)
            map_prompt = (
                f"Document: {filename} (Part {idx}/{len(batches)}, Pages {p_start}-{p_end})\n"
                f"Extract the core points, definitions, data, and conclusions with [Page X] citations.\n\n"
                f"{batch_text}"
            )
            partial, _ = await ai_client.generate_text(
                prompt=map_prompt,
                system_instruction=_SUMMARIZER_SYSTEM,
                model=ai_client.settings.gemini_fast_model,
                temperature=0.15,
            )
            partial_summaries.append(f"### Section {idx} (Pages {p_start}-{p_end})\n{partial}")

        # Reduce phase: synthesize final cohesive summary
        combined_notes = "\n\n".join(partial_summaries)
        reduce_prompt = (
            f"Document: {filename}\n"
            f"Task: Combine these section summaries into one cohesive final output.\n"
            f"{mode_prompt}\n\n"
            f"Section Summaries:\n{combined_notes}"
        )
        content, model_used = await ai_client.generate_text(
            prompt=reduce_prompt,
            system_instruction=_SUMMARIZER_SYSTEM,
            model=ai_client.settings.gemini_model,
            temperature=0.2,
        )
        strategy = "map_reduce"

    return DocumentSummary(
        document_id=document_id,
        mode=mode,
        content=content,
        model_used=model_used,
        strategy=strategy,
        cached=False,
        generated_at=now_iso,
    )
