"""Adaptive PDF summarization using Direct and parallel Map-Reduce strategies."""

import asyncio
from datetime import UTC, datetime
import logging
from typing import Literal

from app.models import DocumentSummary, SummaryMode
from app.services.llm_client import GeminiAIClient
from app.services.multilingual import (
    detect_language,
    language_prompt_instruction,
    localized_fallback_header,
)
from app.services.nlp_engine import synthesize_summary

logger = logging.getLogger(__name__)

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


def _build_extractive_fallback(
    chunks: list[dict], mode: SummaryMode, filename: str = "document.pdf"
) -> str:
    """Build a structured summary using the trained PaperLens ML classifier and TextRank/MMR."""
    return synthesize_summary(chunks=chunks, mode=mode, filename=filename)


async def generate_document_summary(
    document_id: str,
    filename: str,
    chunks: list[dict],
    existing_summaries: dict[str, str],
    ai_client: GeminiAIClient,
    mode: SummaryMode = "executive",
    force_refresh: bool = False,
    language: str = "auto",
) -> DocumentSummary:
    """Summarize a document using Direct synthesis or Map-Reduce for large PDFs."""
    now_iso = datetime.now(UTC).isoformat()
    lang = detect_language(filename, explicit=language)
    is_gemini = getattr(ai_client, "provider_name", "gemini") == "gemini"
    primary_model = ai_client.settings.gemini_model if is_gemini else None
    fast_model = ai_client.settings.gemini_fast_model if is_gemini else None
    sys_instruction = (
        f"{_SUMMARIZER_SYSTEM}\n{language_prompt_instruction(lang)}"
        if lang != "en"
        else _SUMMARIZER_SYSTEM
    )

    if not force_refresh and lang == "en" and mode in existing_summaries and existing_summaries[mode]:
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
        content = synthesize_summary(chunks=chunks, mode=mode, filename=filename)
        if lang != "en":
            content = f"### {localized_fallback_header(lang, 'summary')}\n\n{content}"
        return DocumentSummary(
            document_id=document_id,
            mode=mode,
            content=content,
            model_used="paperlens-ml-v1",
            strategy="trained_nlp",
            cached=False,
            degraded=True,
            degraded_reason="Answered by local fallback model (AI service unconfigured).",
            generated_at=now_iso,
        )

    total_chars = sum(len(ch["content"]) for ch in chunks)
    mode_prompt = _MODE_INSTRUCTIONS[mode]
    degraded = False
    degraded_reason = ""
    strategy: Literal["direct", "map_reduce", "trained_nlp", "extractive_fallback"] = "direct"

    try:
        if total_chars <= _DIRECT_CHAR_THRESHOLD:
            context = _format_chunks_with_pages(chunks)
            prompt = (
                f"Document: {filename}\n"
                f"Task: {mode_prompt}\n\n"
                f"PDF Content:\n{context}"
            )
            content, model_used = await ai_client.generate_text(
                prompt=prompt,
                system_instruction=sys_instruction,
                model=primary_model,
                temperature=0.2,
            )
            strategy = "direct"
        else:
            # Map phase: partition into batches and execute concurrently with bounded semaphore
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

            concurrency = max(1, int(getattr(ai_client.settings, "map_reduce_concurrency", 4)))
            semaphore = asyncio.Semaphore(concurrency)

            async def _map_batch(idx: int, batch: list[dict]) -> str:
                p_start = batch[0]["page_number"]
                p_end = batch[-1]["page_number"]
                batch_text = _format_chunks_with_pages(batch)
                map_prompt = (
                    f"Document: {filename} (Part {idx}/{len(batches)}, Pages {p_start}-{p_end})\n"
                    f"Extract the core points, definitions, data, and conclusions with [Page X] citations.\n\n"
                    f"{batch_text}"
                )
                async with semaphore:
                    partial, _ = await ai_client.generate_text(
                        prompt=map_prompt,
                        system_instruction=sys_instruction,
                        model=fast_model,
                        temperature=0.15,
                    )
                return f"### Section {idx} (Pages {p_start}-{p_end})\n{partial}"

            partial_summaries = list(
                await asyncio.gather(
                    *(_map_batch(idx, batch) for idx, batch in enumerate(batches, start=1))
                )
            )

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
                system_instruction=sys_instruction,
                model=primary_model,
                temperature=0.2,
            )
            strategy = "map_reduce"
    except Exception as exc:
        logger.warning(
            "Gemini summarization failed for document %s (%s); falling back to local model: %s",
            document_id,
            type(exc).__name__,
            exc,
            exc_info=True,
        )
        content = synthesize_summary(chunks=chunks, mode=mode, filename=filename)
        model_used = "paperlens-ml-v1"
        strategy = "trained_nlp"
        degraded = True
        degraded_reason = f"Answered by local fallback model ({type(exc).__name__})."

    return DocumentSummary(
        document_id=document_id,
        mode=mode,
        content=content,
        model_used=model_used,
        strategy=strategy,
        cached=False,
        degraded=degraded,
        degraded_reason=degraded_reason,
        generated_at=now_iso,
    )
