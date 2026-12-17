"""Phase 4 routes: Feedback/Eval review, PyMuPDF highlight, Compare PDFs, Collections, Share, Insights, Export."""

from __future__ import annotations

import asyncio
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import Response

from app.config import Settings, get_settings
from app.dependencies import AuthenticatedUser, get_ai_client, get_current_user, get_store
from app.models import (
    CitationHighlightResponse,
    CollectionCreateRequest,
    CollectionOut,
    CompareRequest,
    CompareResponse,
    DocumentInsightsResponse,
    DocumentMoveCollectionRequest,
    EvalFeedbackReport,
    FeedbackCreateRequest,
    FeedbackItem,
    ShareCreateRequest,
    ShareLinkOut,
    SharedDocumentView,
)
from app.services.comparator import compare_documents
from app.services.exporter import build_export_markdown, build_export_pdf
from app.services.insights import extract_document_insights
from app.services.llm_provider import BaseLLMProvider
from app.services.pdf_processor import chunk_pages, extract_pdf_pages, find_citation_highlights
from app.services.rate_limit import enforce_rate_limit
from app.services.store import BaseStore

router = APIRouter(prefix="/api", tags=["Features"])


async def _load_chunks_or_reextract(store: BaseStore, user_id: str, document_id: str) -> list[dict]:
    chunks = await store.get_document_chunks(user_id, document_id)
    if chunks:
        return chunks
    file_data = await store.get_document_file(user_id, document_id)
    if not file_data:
        return []
    _, pdf_bytes = file_data
    pages = await asyncio.to_thread(extract_pdf_pages, pdf_bytes)
    text_chunks = await asyncio.to_thread(chunk_pages, document_id, pages)
    return [
        {
            "page_number": c.page_number,
            "chunk_index": c.chunk_index,
            "section_heading": c.section_heading,
            "content": c.content,
        }
        for c in text_chunks
    ]


@router.post("/documents/{document_id}/feedback", response_model=FeedbackItem)
async def submit_answer_feedback(
    document_id: str,
    body: FeedbackCreateRequest,
    user: AuthenticatedUser = Depends(get_current_user),
    store: BaseStore = Depends(get_store),
) -> FeedbackItem:
    """Persist thumbs up/down + optional comment for an assistant message."""
    try:
        return await store.save_answer_feedback(
            user_id=user.id,
            document_id=document_id,
            message_id=body.message_id,
            rating=body.rating,
            comment=body.comment,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.get("/eval/feedback", response_model=EvalFeedbackReport)
async def get_eval_feedback_review(
    limit: int = Query(default=100, ge=1, le=500),
    user: AuthenticatedUser = Depends(get_current_user),
    store: BaseStore = Depends(get_store),
) -> EvalFeedbackReport:
    """Return user answer feedback metrics and review items for the Eval Review dashboard."""
    return await store.list_eval_feedback(user.id, limit=limit)


@router.get("/documents/{document_id}/highlight", response_model=CitationHighlightResponse)
async def highlight_document_citation(
    document_id: str,
    page: int = Query(default=1, ge=1),
    q: str = Query(default="", max_length=500),
    render: bool = Query(default=False),
    user: AuthenticatedUser = Depends(get_current_user),
    store: BaseStore = Depends(get_store),
) -> CitationHighlightResponse:
    """Locate citation bounding boxes on the target PDF page using PyMuPDF text search."""
    doc = await store.get_document(user.id, document_id)
    if not doc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")
    file_data = await store.get_document_file(user.id, document_id)
    if not file_data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="PDF file not found.")
    _, pdf_bytes = file_data
    res = await asyncio.to_thread(
        find_citation_highlights,
        pdf_bytes,
        page,
        q,
        render_image=render,
    )
    return CitationHighlightResponse(document_id=document_id, **res)


@router.post("/documents/compare", response_model=CompareResponse)
async def compare_two_documents(
    body: CompareRequest,
    request: Request,
    user: AuthenticatedUser = Depends(get_current_user),
    store: BaseStore = Depends(get_store),
    ai_client: BaseLLMProvider = Depends(get_ai_client),
    settings: Settings = Depends(get_settings),
) -> CompareResponse:
    """Compare two workspace PDFs for similarities, differences, and contradictions."""
    if body.document_id_a == body.document_id_b:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please choose two different documents to compare.",
        )
    await enforce_rate_limit(
        request,
        store,
        settings,
        scope="ask",
        limit=settings.rate_limit_ask_max,
        user_id=user.id,
    )
    doc_a = await store.get_document(user.id, body.document_id_a)
    doc_b = await store.get_document(user.id, body.document_id_b)
    if not doc_a or not doc_b:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="One or both documents not found.")

    chunks_a = await _load_chunks_or_reextract(store, user.id, doc_a.id)
    chunks_b = await _load_chunks_or_reextract(store, user.id, doc_b.id)
    result = await compare_documents(
        doc_a.model_dump(),
        chunks_a,
        doc_b.model_dump(),
        chunks_b,
        ai_client=ai_client,
        focus_query=body.focus_query,
        language=body.language,
    )
    await store.increment_usage(user.id, "query")
    return result


@router.get("/collections")
async def get_collections(
    user: AuthenticatedUser = Depends(get_current_user),
    store: BaseStore = Depends(get_store),
) -> dict:
    """List workspace folders/collections and document assignments."""
    collections, doc_map = await store.list_collections(user.id)
    return {
        "collections": [c.model_dump() for c in collections],
        "document_map": doc_map,
    }


@router.post("/collections", response_model=CollectionOut, status_code=status.HTTP_201_CREATED)
async def create_collection(
    body: CollectionCreateRequest,
    user: AuthenticatedUser = Depends(get_current_user),
    store: BaseStore = Depends(get_store),
) -> CollectionOut:
    """Create a folder / collection for organizing workspace PDFs."""
    return await store.create_collection(user.id, body.name, color=body.color)


@router.delete("/collections/{collection_id}")
async def delete_collection(
    collection_id: str,
    user: AuthenticatedUser = Depends(get_current_user),
    store: BaseStore = Depends(get_store),
) -> dict[str, bool]:
    """Delete a collection without deleting its assigned PDFs."""
    deleted = await store.delete_collection(user.id, collection_id)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Collection not found.")
    return {"deleted": True}


@router.patch("/documents/{document_id}/collection")
async def assign_document_collection(
    document_id: str,
    body: DocumentMoveCollectionRequest,
    user: AuthenticatedUser = Depends(get_current_user),
    store: BaseStore = Depends(get_store),
) -> dict[str, str | None]:
    """Move a document into a collection folder or clear its collection."""
    try:
        return await store.set_document_collection(user.id, document_id, body.collection_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.post("/documents/{document_id}/share", response_model=ShareLinkOut)
async def create_document_share_link(
    document_id: str,
    body: ShareCreateRequest,
    user: AuthenticatedUser = Depends(get_current_user),
    store: BaseStore = Depends(get_store),
) -> ShareLinkOut:
    """Create a read-only share URL for a document's summary and/or Q&A transcript."""
    try:
        return await store.create_share_link(
            user_id=user.id,
            document_id=document_id,
            include_summary=body.include_summary,
            include_chat=body.include_chat,
            summary_mode=body.summary_mode,
            expires_hours=body.expires_hours,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.delete("/documents/{document_id}/share/{token}")
async def revoke_document_share_link(
    document_id: str,
    token: str,
    user: AuthenticatedUser = Depends(get_current_user),
    store: BaseStore = Depends(get_store),
) -> dict[str, bool]:
    """Revoke an active read-only share link."""
    revoked = await store.revoke_share_link(user.id, document_id, token)
    if not revoked:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Share link not found.")
    return {"revoked": True}


@router.get("/share/{token}", response_model=SharedDocumentView)
async def fetch_shared_document_json(
    token: str,
    store: BaseStore = Depends(get_store),
) -> SharedDocumentView:
    """Public read-only snapshot endpoint for a shared summary/transcript token."""
    view = await store.get_shared_document(token)
    if not view:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Shared link is invalid, expired, or revoked.",
        )
    return view


@router.post("/documents/{document_id}/insights", response_model=DocumentInsightsResponse)
async def generate_document_insights(
    document_id: str,
    user: AuthenticatedUser = Depends(get_current_user),
    store: BaseStore = Depends(get_store),
    ai_client: BaseLLMProvider = Depends(get_ai_client),
) -> DocumentInsightsResponse:
    """Auto-extract key terms glossary and hierarchical document outline / mind-map."""
    doc = await store.get_document(user.id, document_id)
    if not doc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")
    chunks = await _load_chunks_or_reextract(store, user.id, document_id)
    file_data = await store.get_document_file(user.id, document_id)
    pages: list[dict] = []
    if file_data:
        extracted = await asyncio.to_thread(extract_pdf_pages, file_data[1])
        pages = [{"page_number": p.page_number, "text": p.text} for p in extracted]
    return await extract_document_insights(doc.model_dump(), chunks, pages, ai_client=ai_client)


@router.get("/documents/{document_id}/export")
async def export_document_bundle(
    document_id: str,
    format: Literal["md", "pdf"] = Query(default="md"),
    user: AuthenticatedUser = Depends(get_current_user),
    store: BaseStore = Depends(get_store),
) -> Response:
    """Export document summaries and Q&A transcript as downloadable Markdown or PDF."""
    doc = await store.get_document(user.id, document_id)
    if not doc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")
    messages = await store.list_chat_messages(user.id, document_id, limit=200)
    doc_dict = doc.model_dump()
    msg_dicts = [m.model_dump() for m in messages]
    stem = (doc.filename or "document").rsplit(".", 1)[0]

    if format == "pdf":
        pdf_bytes = await asyncio.to_thread(build_export_pdf, doc_dict, msg_dicts)
        return Response(
            content=pdf_bytes,
            media_type="application/pdf",
            headers={"Content-Disposition": f'attachment; filename="{stem}_study_export.pdf"'},
        )

    md_text = await asyncio.to_thread(build_export_markdown, doc_dict, msg_dicts)
    return Response(
        content=md_text.encode("utf-8"),
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{stem}_study_export.md"'},
    )
