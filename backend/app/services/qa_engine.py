"""Grounded Question Answering service with hybrid retrieval and SSE streaming."""

from collections.abc import AsyncIterator
import json

from app.models import AskResponse, ChatMessageOut, SourceCitation
from app.services.llm_client import GeminiAIClient
from app.services.nlp_engine import synthesize_qa_answer
from app.services.store import BaseStore

_QA_SYSTEM_INSTRUCTION = (
    "You are PaperLens, a strictly grounded document intelligence assistant.\n"
    "Rules:\n"
    "1. Answer ONLY using facts from the retrieved PDF context blocks.\n"
    "2. Cite every factual claim inline using [Page X] (or [Filename, Page X] if multiple documents).\n"
    "3. If the answer cannot be found in the retrieved context, clearly state: "
    "\"I could not find that information in the uploaded document(s).\"\n"
    "4. Never fabricate statistics, names, or citations."
)


def _format_qa_prompt(
    question: str,
    sources: list[SourceCitation],
    history: list[ChatMessageOut],
    multi_doc: bool,
) -> str:
    """Build grounded prompt with retrieved evidence and short conversation history."""
    context_blocks = []
    for idx, src in enumerate(sources, start=1):
        header = (
            f"[Source {idx} | File: {src.filename} | Page {src.page_number} | "
            f"Hybrid Score: {src.hybrid_score:.4f}]"
            if multi_doc
            else f"[Source {idx} | Page {src.page_number} | Hybrid Score: {src.hybrid_score:.4f}]"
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


async def retrieve_evidence(
    store: BaseStore,
    ai_client: GeminiAIClient,
    user_id: str,
    question: str,
    document_id: str | None,
    top_k: int,
) -> list[SourceCitation]:
    """Embed question and execute hybrid semantic + keyword search."""
    embeddings = await ai_client.embed_texts([question], task_type="RETRIEVAL_QUERY")
    query_vec = embeddings[0] if embeddings else []
    return await store.search_chunks_hybrid(
        user_id=user_id,
        query=question,
        query_embedding=query_vec,
        document_id=document_id,
        top_k=top_k,
    )


async def answer_question(
    store: BaseStore,
    ai_client: GeminiAIClient,
    user_id: str,
    document_id: str,
    question: str,
    top_k: int = 5,
    scope: str = "document",
) -> AskResponse:
    """Synchronous grounded Q&A with database history persistence."""
    target_doc = None if scope == "workspace" else document_id
    history = await store.list_chat_messages(user_id, document_id, limit=12)
    sources = await retrieve_evidence(store, ai_client, user_id, question, target_doc, top_k)

    await store.add_chat_message(user_id, document_id, "user", question)

    if not ai_client.is_configured:
        answer = synthesize_qa_answer(question, sources)
        model_used = "paperlens-ml-v1"
    elif not sources:
        answer = "I could not find relevant passages in the uploaded document(s)."
        model_used = ai_client.settings.gemini_model
    else:
        try:
            prompt = _format_qa_prompt(question, sources, history, multi_doc=(scope == "workspace"))
            answer, model_used = await ai_client.generate_text(
                prompt=prompt,
                system_instruction=_QA_SYSTEM_INSTRUCTION,
                temperature=0.15,
            )
        except Exception:
            answer = synthesize_qa_answer(question, sources)
            model_used = "paperlens-ml-v1"

    saved = await store.add_chat_message(user_id, document_id, "assistant", answer, sources)
    await store.increment_usage(user_id, "query")
    return AskResponse(
        answer=answer,
        sources=sources,
        model_used=model_used,
        message_id=saved.id,
    )


async def stream_answer_question(
    store: BaseStore,
    ai_client: GeminiAIClient,
    user_id: str,
    document_id: str,
    question: str,
    top_k: int = 5,
    scope: str = "document",
) -> AsyncIterator[str]:
    """Stream sources first, then live LLM answer tokens as SSE frames."""
    try:
        target_doc = None if scope == "workspace" else document_id
        history = await store.list_chat_messages(user_id, document_id, limit=12)
        sources = await retrieve_evidence(store, ai_client, user_id, question, target_doc, top_k)

        await store.add_chat_message(user_id, document_id, "user", question)

        yield _sse_event(
            "sources",
            {"sources": [src.model_dump() for src in sources]},
        )

        full_tokens: list[str] = []
        if not ai_client.is_configured:
            fallback = synthesize_qa_answer(question, sources)
            words = fallback.split(" ")
            for i in range(0, len(words), 8):
                piece = " ".join(words[i : i + 8])
                if i + 8 < len(words):
                    piece += " "
                full_tokens.append(piece)
                yield _sse_event("token", {"text": piece})
            model_used = "paperlens-ml-v1"
        elif not sources:
            msg = "I could not find relevant passages in the uploaded document(s)."
            full_tokens.append(msg)
            yield _sse_event("token", {"text": msg})
            model_used = ai_client.settings.gemini_model
        else:
            prompt = _format_qa_prompt(
                question, sources, history, multi_doc=(scope == "workspace")
            )
            model_used = ai_client.settings.gemini_model
            try:
                async for delta in ai_client.stream_text(
                    prompt=prompt,
                    system_instruction=_QA_SYSTEM_INSTRUCTION,
                    model=model_used,
                    temperature=0.15,
                ):
                    full_tokens.append(delta)
                    yield _sse_event("token", {"text": delta})
            except Exception:
                if not full_tokens:
                    fallback = synthesize_qa_answer(question, sources)
                    full_tokens.append(fallback)
                    yield _sse_event("token", {"text": fallback})
                    model_used = "paperlens-ml-v1"

        final_answer = "".join(full_tokens).strip()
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
            },
        )
    except Exception as exc:
        yield _sse_event("error", {"message": str(exc), "detail": str(exc)})
