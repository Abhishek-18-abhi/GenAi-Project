"""Interactive Study Flashcards & Self-Test Quiz generator grounded in PDF chunks."""

import json
import re
import uuid

from app.models import QuizCard, QuizResponse
from app.services.llm_client import GeminiAIClient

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


def _fallback_cards(chunks: list[dict], num_cards: int) -> list[QuizCard]:
    """Build clean preview flashcards directly from PDF chunks when LLM key is unset."""
    cards: list[QuizCard] = []
    seen_pages: set[int] = set()

    for ch in chunks:
        page_num = int(ch["page_number"])
        if page_num in seen_pages and len(chunks) > num_cards:
            continue
        seen_pages.add(page_num)
        sentences = [
            s.strip()
            for s in re.split(r"(?<=[.!?])\s+", ch["content"].replace("\n", " "))
            if len(s.strip()) > 35
        ]
        if not sentences:
            continue
        lead = sentences[0]
        body = " ".join(sentences[:2])[:320]
        first_line = ch["content"].splitlines()[0][:60].strip(" :-")
        topic = first_line if len(first_line) > 5 else f"Page {page_num} Summary"
        cards.append(
            QuizCard(
                id=str(uuid.uuid4()),
                question=f"What key concept is explained on Page {page_num} regarding \"{topic}\"?",
                answer=body,
                page_number=page_num,
                topic=f"Page {page_num}",
            )
        )
        if len(cards) >= num_cards:
            break

    return cards or [
        QuizCard(
            id=str(uuid.uuid4()),
            question=f"What is the main topic covered in {chunks[0]['filename']}?",
            answer=chunks[0]["content"][:260],
            page_number=int(chunks[0]["page_number"]),
            topic="Overview",
        )
    ]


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
            cards=_fallback_cards(chunks, num_cards),
            model_used="extractive_fallback",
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
            return QuizResponse(document_id=document_id, cards=cards, model_used=model_used)
    except Exception:
        pass

    return QuizResponse(
        document_id=document_id,
        cards=_fallback_cards(chunks, num_cards),
        model_used="extractive_fallback",
    )
