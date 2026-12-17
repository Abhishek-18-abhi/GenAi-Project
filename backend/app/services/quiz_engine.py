"""Interactive Study Flashcards & Self-Test Quiz generator grounded in PDF chunks."""

import json
import logging
import re
import uuid

from app.models import QuizCard, QuizResponse
from app.services.llm_client import GeminiAIClient
from app.services.nlp_engine import synthesize_flashcards

logger = logging.getLogger(__name__)

_QUIZ_SYSTEM = (
    "You generate accurate study flashcards strictly from the provided PDF content. "
    "Return ONLY valid JSON: an array of objects with keys "
    '"question", "answer", "page_number", and "topic". '
    "Keep questions concise, answers factual (1-3 sentences), and page_number an integer."
)


def _extract_json_array(raw_text: str) -> list[dict]:
    """Parse JSON array even if wrapped in markdown code fences."""
    cleaned = raw_text.strip()
    fence_match = re.search(r"```(?:json)?\s*(\[[\s\S]*\])\s*```", cleaned)
    if fence_match:
        cleaned = fence_match.group(1)
    else:
        bracket_start = cleaned.find("[")
        bracket_end = cleaned.rfind("]")
        if bracket_start != -1 and bracket_end > bracket_start:
            cleaned = cleaned[bracket_start : bracket_end + 1]
    parsed = json.loads(cleaned)
    if not isinstance(parsed, list):
        raise ValueError("Expected JSON list")
    return [item for item in parsed if isinstance(item, dict)]


def _fallback_cards(chunks: list[dict], num_cards: int, filename: str = "document.pdf") -> list[QuizCard]:
    """Generate clean active-recall flashcards using PaperLens trained ML + concept extraction."""
    return synthesize_flashcards(chunks=chunks, filename=filename, num_cards=num_cards)


async def generate_study_quiz(
    document_id: str,
    filename: str,
    chunks: list[dict],
    ai_client: GeminiAIClient,
    num_cards: int = 6,
) -> QuizResponse:
    """Generate grounded flashcards from document chunks."""
    if not chunks:
        return QuizResponse(document_id=document_id, cards=[], model_used="none")

    if not ai_client.is_configured:
        return QuizResponse(
            document_id=document_id,
            cards=synthesize_flashcards(chunks=chunks, filename=filename, num_cards=num_cards),
            model_used="paperlens-ml-v1",
            degraded=True,
            degraded_reason="Answered by local fallback model (AI service unconfigured).",
        )

    # Sample evenly across document so long PDFs cover multiple sections
    step = max(1, len(chunks) // 18)
    sampled = chunks[::step][:18]
    context = "\n\n".join(f"[Page {c['page_number']}]\n{c['content']}" for c in sampled)
    prompt = (
        f"Document: {filename}\n"
        f"Create {num_cards} study flashcards covering the most important concepts.\n"
        f"Return ONLY a JSON array.\n\n{context}"
    )

    degraded_reason = "Answered by local fallback model (empty model output)."
    try:
        raw, model_used = await ai_client.generate_text(
            prompt=prompt,
            system_instruction=_QUIZ_SYSTEM,
            temperature=0.25,
        )
        items = _extract_json_array(raw)
        cards = [
            QuizCard(
                id=str(uuid.uuid4()),
                question=str(item.get("question", "")).strip(),
                answer=str(item.get("answer", "")).strip(),
                page_number=max(1, int(item.get("page_number", 1))),
                topic=str(item.get("topic", "Key Concept")).strip()[:48],
            )
            for item in items[:num_cards]
            if item.get("question") and item.get("answer")
        ]
        if cards:
            return QuizResponse(
                document_id=document_id,
                cards=cards,
                model_used=model_used,
                degraded=False,
                degraded_reason="",
            )
        logger.warning("Gemini returned no valid flashcards for document %s; using fallback.", document_id)
    except Exception as exc:
        logger.warning(
            "Gemini flashcard generation failed for document %s (%s): %s",
            document_id,
            type(exc).__name__,
            exc,
            exc_info=True,
        )
        degraded_reason = f"Answered by local fallback model ({type(exc).__name__})."

    return QuizResponse(
        document_id=document_id,
        cards=synthesize_flashcards(chunks=chunks, filename=filename, num_cards=num_cards),
        model_used="paperlens-ml-v1",
        degraded=True,
        degraded_reason=degraded_reason,
    )
