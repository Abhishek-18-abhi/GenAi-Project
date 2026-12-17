"""Grounded Question Answering with query rewriting, reranking, MMR, neighbor expansion & citation checks."""

from collections.abc import AsyncIterator
import json
import logging
import re
from typing import Literal
import uuid

from app.models import AskResponse, ChatMessageOut, SourceCitation
from app.services.llm_client import GeminiAIClient
from app.services.multilingual import (
    detect_language,
    language_prompt_instruction,
    localized_fallback_header,
    localized_no_evidence_message,
)
from app.services.nlp_engine import _detect_question_intent, synthesize_qa_answer
from app.services.retrieval import apply_mmr_diversity, rerank_sources, tokenize
from app.services.store import BaseStore

logger = logging.getLogger(__name__)

_QA_SYSTEM_INSTRUCTION = (
    "You are PaperLens, a strictly grounded document intelligence assistant.\n"
    "Rules:\n"
    "1. Answer ONLY using facts from the retrieved PDF context blocks.\n"
    "2. Cite every factual claim inline using [Page X] (or [Filename, Page X] if multiple documents).\n"
    "3. If the answer cannot be found in the retrieved context, clearly state: "
    "\"I could not find this in the uploaded document(s).\"\n"
    "4. Never fabricate statistics, names, or citations."
)

_FOLLOWUP_CUE_RE = re.compile(
    r"\b(it|its|they|them|their|that|those|this|these|above|former|latter|"
    r"elaborate|more\s+detail|explain\s+more|why\s+did|how\s+does\s+it|what\s+about)\b",
    re.IGNORECASE,
)
_CITATION_TAG_RE = re.compile(
    r"\[(?:[^\[\]\n]{1,60}?,\s*)?Pages?\s+(\d+)[^\]]*\]",
    re.IGNORECASE,
)


async def rewrite_conversational_query(
    question: str,
    history: list[ChatMessageOut],
    ai_client: GeminiAIClient | None = None,
    enabled: bool = True,
) -> str:
    """Condense a follow-up question and recent chat history into a standalone search query."""
    clean_q = question.strip()
    if not enabled or not history:
        return clean_q

    q_terms = tokenize(clean_q)
    needs_rewrite = bool(_FOLLOWUP_CUE_RE.search(clean_q)) or len(q_terms) <= 2
    if not needs_rewrite:
        return clean_q

    recent = history[-4:]
    if ai_client is not None and getattr(ai_client, "is_configured", False):
        hist_text = "\n".join(
            f"{'User' if m.role == 'user' else 'Assistant'}: {m.content[:240]}"
            for m in recent
        )
        rewrite_prompt = (
            "Rewrite the user's latest question into a single standalone search query "
            "using topic entities from the conversation. Return ONLY the rewritten query.\n\n"
            f"Conversation:\n{hist_text}\n\nLatest Question: {clean_q}\nStandalone Query:"
        )
        try:
            rewritten, _ = await ai_client.generate_text(
                prompt=rewrite_prompt,
                system_instruction="Rewrite follow-up queries cleanly without changing user intent.",
                model=getattr(ai_client.settings, "gemini_fast_model", None),
                temperature=0.0,
            )
            cleaned = rewritten.strip().strip('"').splitlines()[0].strip()
            if cleaned and len(cleaned) <= 300:
                return cleaned
        except Exception as exc:
            logger.warning("Query rewrite LLM call failed (%s); using heuristic rewrite.", type(exc).__name__)

    # Offline deterministic follow-up expansion using previous user/assistant keywords
    anchor_terms: list[str] = []
    seen = set(q_terms)
    for msg in reversed(recent):
        if msg.role == "user":
            for term in tokenize(msg.content):
                if term not in seen and len(term) > 2:
                    seen.add(term)
                    anchor_terms.append(term)
        if len(anchor_terms) >= 6:
            break
    if not anchor_terms:
        for msg in reversed(recent):
            for term in tokenize(msg.content):
                if term not in seen and len(term) > 3:
                    seen.add(term)
                    anchor_terms.append(term)
            if len(anchor_terms) >= 5:
                break

    if anchor_terms:
        return f"{clean_q} ({' '.join(anchor_terms[:6])})"
    return clean_q


def verify_answer_citations(
    answer: str,
    sources: list[SourceCitation],
    neighbor_pages: set[int] | None = None,
    enabled: bool = True,
) -> tuple[str, list[int]]:
    """Verify every [Page X] citation exists in retrieved/neighbor pages; remove unsupported tags."""
    if not enabled or not answer:
        return answer, []

    allowed_pages = {s.page_number for s in sources} | set(neighbor_pages or ())
    if not allowed_pages:
        return answer, []

    unsupported: list[int] = []

    def _check_match(match: re.Match[str]) -> str:
        page_no = int(match.group(1))
        if page_no in allowed_pages:
            return match.group(0)
        if page_no not in unsupported:
            unsupported.append(page_no)
        return "[unverified citation removed]"

    verified_text = _CITATION_TAG_RE.sub(_check_match, answer)
    if unsupported:
        logger.warning(
            "Removed unsupported page citation(s) %s not present in retrieved pages %s",
            unsupported,
            sorted(allowed_pages),
        )
    return verified_text, sorted(unsupported)


def _is_below_relevance_threshold(
    query: str,
    sources: list[SourceCitation],
    min_semantic_score: float = 0.16,
) -> bool:
    """Return True when specific factual query has insufficient lexical and semantic match."""
    if not sources:
        return True
    intent = _detect_question_intent(query)
    if intent in {"exam_quiz", "limitations", "findings", "how"}:
        return False
    terms = tokenize(query)
    if len(terms) < 2:
        return False
    max_kw = max((s.keyword_score for s in sources), default=0.0)
    max_sem = max((s.semantic_score for s in sources), default=0.0)
    return max_kw == 0.0 and max_sem < min_semantic_score


def _format_qa_prompt(
    question: str,
    sources: list[SourceCitation],
    history: list[ChatMessageOut],
    multi_doc: bool,
) -> str:
    """Build grounded prompt with retrieved evidence and short conversation history."""
    context_blocks = []
    for idx, src in enumerate(sources, start=1):
        section_tag = f" | Section: {src.section_heading}" if src.section_heading else ""
        header = (
            f"[Source {idx} | File: {src.filename} | Page {src.page_number}{section_tag} | "
            f"Hybrid Score: {src.hybrid_score:.4f}]"
            if multi_doc
            else f"[Source {idx} | Page {src.page_number}{section_tag} | Hybrid Score: {src.hybrid_score:.4f}]"
        )
        passage = src.full_text or src.snippet
        context_blocks.append(f"{header}\n{passage}")

    history_lines = []
    for msg in history[-6:]:
        label = "User" if msg.role == "user" else "Assistant"
        history_lines.append(f"{label}: {msg.content[:500]}")

    history_section = (
        "Recent Conversation:\n" + "\n".join(history_lines) + "\n\n"
        if history_lines
        else ""
    )
    context_section = "\n\n".join(context_blocks) if context_blocks else "No matching context found."

    return (
        f"{history_section}"
        f"Retrieved PDF Context:\n{context_section}\n\n"
        f"User Question: {question}\n"
        f"Answer (with inline [Page X] citations):"
    )


def _extractive_qa_fallback(sources: list[SourceCitation], question: str = "") -> str:
    """Return a clean question-aware grounded response using PaperLens trained NLP."""
    return synthesize_qa_answer(question or "Summarize key relevant facts", sources)


def _sse_event(event: str, data: dict) -> str:
    """Format a Server-Sent Event frame."""
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


async def retrieve_evidence_with_status(
    store: BaseStore,
    ai_client: GeminiAIClient,
    user_id: str,
    question: str,
    document_id: str | None,
    top_k: int,
    *,
    rerank_mode: Literal["none", "lexical_cross", "llm"] | None = None,
    enable_mmr: bool | None = None,
    neighbor_window: int | None = None,
) -> tuple[list[SourceCitation], bool, str, set[int]]:
    """Run hybrid RRF over candidate pool -> rerank -> MMR diversity -> neighbor chunk expansion."""
    settings = ai_client.settings
    eff_rerank = rerank_mode if rerank_mode is not None else settings.rag_rerank_mode
    eff_mmr = enable_mmr if enable_mmr is not None else settings.rag_mmr_enabled
    eff_window = neighbor_window if neighbor_window is not None else settings.rag_neighbor_window
    pool_k = (
        max(top_k, settings.rag_rerank_pool_k)
        if (eff_rerank != "none" or eff_mmr)
        else top_k
    )

    embeddings, embed_degraded, embed_reason = await ai_client.embed_texts_with_status(
        [question], task_type="RETRIEVAL_QUERY"
    )
    query_vec = embeddings[0] if embeddings else []
    hits = await store.search_chunks_hybrid(
        user_id=user_id,
        query=question,
        query_embedding=query_vec,
        document_id=document_id,
        top_k=pool_k,
    )

    if hits and eff_rerank != "none":
        hits = await rerank_sources(question, hits, mode=eff_rerank, ai_client=ai_client)

    if hits and eff_mmr:
        hits = apply_mmr_diversity(hits, top_k=top_k, lambda_mult=settings.rag_mmr_lambda)
    else:
        hits = hits[:top_k]

    neighbor_pages: set[int] = {s.page_number for s in hits}
    if hits and eff_window > 0:
        targets = [(s.document_id, s.chunk_index) for s in hits]
        neighbor_map = await store.get_neighbor_chunks(user_id, targets, window=eff_window)
        expanded: list[SourceCitation] = []
        for s in hits:
            bundle = neighbor_map.get((s.document_id, s.chunk_index))
            if bundle:
                merged_parts: list[str] = []
                for item in bundle:
                    pg = int(item["page_number"])
                    neighbor_pages.add(pg)
                    if int(item["chunk_index"]) == s.chunk_index:
                        merged_parts.append(item["content"])
                    else:
                        merged_parts.append(f"[Neighbor context, Page {pg}] {item['content']}")
                expanded.append(s.model_copy(update={"full_text": "\n\n".join(merged_parts)}))
            else:
                expanded.append(s)
        hits = expanded

    return hits, embed_degraded, embed_reason, neighbor_pages


async def retrieve_evidence(
    store: BaseStore,
    ai_client: GeminiAIClient,
    user_id: str,
    question: str,
    document_id: str | None,
    top_k: int,
) -> list[SourceCitation]:
    """Embed question and execute hybrid semantic + keyword search."""
    hits, _, _, _ = await retrieve_evidence_with_status(
        store, ai_client, user_id, question, document_id, top_k
    )
    return hits


async def answer_question(
    store: BaseStore,
    ai_client: GeminiAIClient,
    user_id: str,
    document_id: str,
    question: str,
    top_k: int = 5,
    scope: str = "document",
    *,
    language: str = "auto",
    enable_rewrite: bool | None = None,
    rerank_mode: Literal["none", "lexical_cross", "llm"] | None = None,
    enable_mmr: bool | None = None,
    neighbor_window: int | None = None,
) -> AskResponse:
    """Synchronous grounded Q&A with query rewriting, reranking, citation check, and persistence."""
    lang = detect_language(question, explicit=language)
    sys_instruction = (
        f"{_QA_SYSTEM_INSTRUCTION}\n{language_prompt_instruction(lang)}"
        if lang != "en"
        else _QA_SYSTEM_INSTRUCTION
    )
    target_doc = None if scope == "workspace" else document_id
    history = await store.list_chat_messages(user_id, document_id, limit=12)
    eff_rewrite = (
        enable_rewrite if enable_rewrite is not None else ai_client.settings.rag_query_rewrite_enabled
    )
    standalone_query = await rewrite_conversational_query(
        question, history, ai_client=ai_client, enabled=eff_rewrite
    )
    sources, embed_degraded, embed_reason, neighbor_pages = await retrieve_evidence_with_status(
        store,
        ai_client,
        user_id,
        standalone_query,
        target_doc,
        top_k,
        rerank_mode=rerank_mode,
        enable_mmr=enable_mmr,
        neighbor_window=neighbor_window,
    )

    await store.add_chat_message(user_id, document_id, "user", question)
    degraded = embed_degraded
    degraded_reason = embed_reason
    unsupported_citations: list[int] = []

    if _is_below_relevance_threshold(
        standalone_query, sources, min_semantic_score=ai_client.settings.rag_min_semantic_score
    ):
        answer = localized_no_evidence_message(lang)
        model_used = (
            ai_client.settings.gemini_model
            if (ai_client.is_configured and getattr(ai_client, "provider_name", "gemini") == "gemini")
            else ("paperlens-ml-v1" if not ai_client.is_configured else getattr(ai_client, "provider_name", "llm"))
        )
        if not ai_client.is_configured:
            degraded = True
            degraded_reason = "Answered by local fallback model (AI service unconfigured)."
    elif not ai_client.is_configured:
        answer = synthesize_qa_answer(question, sources)
        if lang != "en":
            answer = f"**{localized_fallback_header(lang, 'qa')}**\n\n{answer}"
        model_used = "paperlens-ml-v1"
        degraded = True
        degraded_reason = "Answered by local fallback model (AI service unconfigured)."
    else:
        try:
            prompt = _format_qa_prompt(question, sources, history, multi_doc=(scope == "workspace"))
            answer, model_used = await ai_client.generate_text(
                prompt=prompt,
                system_instruction=sys_instruction,
                temperature=0.15,
            )
        except Exception as exc:
            logger.warning(
                "Gemini Q&A generation failed for document %s (%s); using local fallback: %s",
                document_id,
                type(exc).__name__,
                exc,
                exc_info=True,
            )
            answer = synthesize_qa_answer(question, sources)
            model_used = "paperlens-ml-v1"
            degraded = True
            degraded_reason = f"Answered by local fallback model ({type(exc).__name__})."

    answer, unsupported_citations = verify_answer_citations(
        answer,
        sources,
        neighbor_pages=neighbor_pages,
        enabled=ai_client.settings.rag_verify_citations,
    )

    saved = await store.add_chat_message(user_id, document_id, "assistant", answer, sources)
    await store.increment_usage(user_id, "query")
    return AskResponse(
        answer=answer,
        sources=sources,
        model_used=model_used,
        message_id=saved.id,
        degraded=degraded,
        degraded_reason=degraded_reason,
        standalone_query=standalone_query if standalone_query != question.strip() else "",
        unsupported_citations=unsupported_citations,
    )


async def stream_answer_question(
    store: BaseStore,
    ai_client: GeminiAIClient,
    user_id: str,
    document_id: str,
    question: str,
    top_k: int = 5,
    scope: str = "document",
    *,
    language: str = "auto",
    enable_rewrite: bool | None = None,
    rerank_mode: Literal["none", "lexical_cross", "llm"] | None = None,
    enable_mmr: bool | None = None,
    neighbor_window: int | None = None,
) -> AsyncIterator[str]:
    """Stream sources first, then live LLM answer tokens and verification metadata as SSE."""
    try:
        lang = detect_language(question, explicit=language)
        sys_instruction = (
            f"{_QA_SYSTEM_INSTRUCTION}\n{language_prompt_instruction(lang)}"
            if lang != "en"
            else _QA_SYSTEM_INSTRUCTION
        )
        target_doc = None if scope == "workspace" else document_id
        history = await store.list_chat_messages(user_id, document_id, limit=12)
        eff_rewrite = (
            enable_rewrite
            if enable_rewrite is not None
            else ai_client.settings.rag_query_rewrite_enabled
        )
        standalone_query = await rewrite_conversational_query(
            question, history, ai_client=ai_client, enabled=eff_rewrite
        )
        sources, embed_degraded, embed_reason, neighbor_pages = await retrieve_evidence_with_status(
            store,
            ai_client,
            user_id,
            standalone_query,
            target_doc,
            top_k,
            rerank_mode=rerank_mode,
            enable_mmr=enable_mmr,
            neighbor_window=neighbor_window,
        )

        await store.add_chat_message(user_id, document_id, "user", question)
        degraded = embed_degraded
        degraded_reason = embed_reason

        yield _sse_event(
            "sources",
            {
                "sources": [src.model_dump() for src in sources],
                "degraded": degraded,
                "degraded_reason": degraded_reason,
                "standalone_query": standalone_query if standalone_query != question.strip() else "",
            },
        )

        full_tokens: list[str] = []
        if _is_below_relevance_threshold(
            standalone_query, sources, min_semantic_score=ai_client.settings.rag_min_semantic_score
        ):
            msg = localized_no_evidence_message(lang)
            full_tokens.append(msg)
            yield _sse_event("token", {"text": msg})
            model_used = (
                ai_client.settings.gemini_model
                if (ai_client.is_configured and getattr(ai_client, "provider_name", "gemini") == "gemini")
                else ("paperlens-ml-v1" if not ai_client.is_configured else getattr(ai_client, "provider_name", "llm"))
            )
            if not ai_client.is_configured:
                degraded = True
                degraded_reason = "Answered by local fallback model (AI service unconfigured)."
        elif not ai_client.is_configured:
            fallback = synthesize_qa_answer(question, sources)
            if lang != "en":
                fallback = f"**{localized_fallback_header(lang, 'qa')}**\n\n{fallback}"
            words = fallback.split(" ")
            for i in range(0, len(words), 8):
                piece = " ".join(words[i : i + 8])
                if i + 8 < len(words):
                    piece += " "
                full_tokens.append(piece)
                yield _sse_event("token", {"text": piece})
            model_used = "paperlens-ml-v1"
            degraded = True
            degraded_reason = "Answered by local fallback model (AI service unconfigured)."
        else:
            prompt = _format_qa_prompt(
                question, sources, history, multi_doc=(scope == "workspace")
            )
            is_gemini = getattr(ai_client, "provider_name", "gemini") == "gemini"
            chosen_model = (
                ai_client.settings.gemini_model
                if is_gemini
                else getattr(ai_client, "provider_name", "llm")
            )
            model_used = chosen_model
            try:
                async for delta in ai_client.stream_text(
                    prompt=prompt,
                    system_instruction=sys_instruction,
                    model=ai_client.settings.gemini_model if is_gemini else None,
                    temperature=0.15,
                ):
                    full_tokens.append(delta)
                    yield _sse_event("token", {"text": delta})
            except Exception as exc:
                logger.warning(
                    "Gemini Q&A streaming failed for document %s (%s); using local fallback: %s",
                    document_id,
                    type(exc).__name__,
                    exc,
                    exc_info=True,
                )
                degraded = True
                degraded_reason = f"Answered by local fallback model ({type(exc).__name__})."
                if not full_tokens:
                    fallback = synthesize_qa_answer(question, sources)
                    full_tokens.append(fallback)
                    yield _sse_event("token", {"text": fallback})
                    model_used = "paperlens-ml-v1"

        raw_answer = "".join(full_tokens).strip()
        final_answer, unsupported_citations = verify_answer_citations(
            raw_answer,
            sources,
            neighbor_pages=neighbor_pages,
            enabled=ai_client.settings.rag_verify_citations,
        )
        saved = await store.add_chat_message(
            user_id, document_id, "assistant", final_answer, sources
        )
        usage = await store.increment_usage(user_id, "query")
        yield _sse_event(
            "done",
            {
                "message_id": saved.id,
                "model_used": model_used,
                "usage": usage.model_dump(),
                "answer": final_answer,
                "degraded": degraded,
                "degraded_reason": degraded_reason,
                "standalone_query": standalone_query if standalone_query != question.strip() else "",
                "unsupported_citations": unsupported_citations,
            },
        )
    except Exception:
        req_id = uuid.uuid4().hex[:12]
        logger.exception("Streaming Q&A failed [request_id=%s] doc=%s", req_id, document_id)
        safe_msg = f"Unable to complete streaming answer right now. Reference ID: {req_id}"
        yield _sse_event("error", {"message": safe_msg, "detail": safe_msg, "request_id": req_id})
