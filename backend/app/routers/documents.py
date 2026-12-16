"""Document ingestion, PDF preview, summarization, and RAG Q&A endpoints."""

import uuid
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from fastapi.responses import Response, StreamingResponse

from app.config import Settings, get_settings
from app.dependencies import (
    AuthenticatedUser,
    get_ai_client,
    get_current_user,
    get_store,
)
from app.models import (
    AskRequest,
    AskResponse,
    ChatMessageOut,
    DocumentInfo,
    DocumentSummary,
    QuizResponse,
    SourceCitation,
    SummarizeRequest,
    WorkspaceSearchRequest,
)
from app.services.llm_client import GeminiAIClient
from app.services.pdf_processor import (
    build_sample_pdf_bytes,
    chunk_pages,
    compute_file_hash,
    extract_pdf_pages,
)
from app.services.qa_engine import answer_question, retrieve_evidence, stream_answer_question
from app.services.quiz_engine import generate_study_quiz
from app.services.store import BaseStore
from app.services.summarizer import generate_document_summary

router = APIRouter(prefix="/api/documents", tags=["documents"])


@router.get("", response_model=list[DocumentInfo])
async def list_documents(
    user: AuthenticatedUser = Depends(get_current_user),
    store: BaseStore = Depends(get_store),
) -> list[DocumentInfo]:
    """List PDFs belonging to the authenticated workspace user."""
    return await store.list_documents(user.id)


async def _ingest_pdf_bytes(
    filename: str,
    file_bytes: bytes,
    user: AuthenticatedUser,
    store: BaseStore,
    ai_client: GeminiAIClient,
    settings: Settings,
) -> DocumentInfo:
    """Shared ingestion pipeline for uploaded PDFs and 1-click sample demos."""
    usage = await store.get_usage(user.id)
    if usage.uploads_used >= usage.uploads_limit:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Daily Free Plan upload limit ({usage.uploads_limit} PDFs) reached.",
        )

    max_bytes = settings.max_pdf_size_mb * 1024 * 1024
    if not file_bytes or len(file_bytes) > max_bytes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"PDF must be non-empty and under {settings.max_pdf_size_mb} MB.",
        )

    try:
        pages = extract_pdf_pages(file_bytes)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc

    doc_id = str(uuid.uuid4())
    chunks = chunk_pages(
        document_id=doc_id,
        pages=pages,
        chunk_size=settings.chunk_size,
        overlap=settings.chunk_overlap,
    )
    if not chunks:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Could not extract usable text chunks from this PDF.",
        )

    embeddings = await ai_client.embed_texts(
        [chunk.content for chunk in chunks],
        task_type="RETRIEVAL_DOCUMENT",
    )
    for chunk, vector in zip(chunks, embeddings):
        chunk.embedding = vector

    doc = await store.save_document(
        user_id=user.id,
        filename=filename,
        file_bytes=file_bytes,
        file_hash=compute_file_hash(file_bytes),
        page_count=len(pages),
        chunks=chunks,
        document_id=doc_id,
    )
    await store.increment_usage(user.id, "upload")
    return doc


@router.post("/upload", response_model=DocumentInfo, status_code=status.HTTP_201_CREATED)
async def upload_pdf(
    file: UploadFile = File(...),
    user: AuthenticatedUser = Depends(get_current_user),
    store: BaseStore = Depends(get_store),
    ai_client: GeminiAIClient = Depends(get_ai_client),
    settings: Settings = Depends(get_settings),
) -> DocumentInfo:
    """Ingest a PDF: extract pages, chunk, embed, and store in vector index."""
    fname = (file.filename or "document.pdf").strip() or "document.pdf"
    is_pdf_mime = (file.content_type or "").lower() in {"application/pdf", "application/x-pdf"}
    if not fname.lower().endswith(".pdf") and not is_pdf_mime:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only .pdf files are supported.",
        )
    if not fname.lower().endswith(".pdf"):
        fname = f"{fname}.pdf"
    file_bytes = await file.read()
    return await _ingest_pdf_bytes(fname, file_bytes, user, store, ai_client, settings)


@router.post("/sample", response_model=DocumentInfo, status_code=status.HTTP_201_CREATED)
async def load_sample_pdf(
    user: AuthenticatedUser = Depends(get_current_user),
    store: BaseStore = Depends(get_store),
    ai_client: GeminiAIClient = Depends(get_ai_client),
    settings: Settings = Depends(get_settings),
) -> DocumentInfo:
    """Generate and ingest a 3-page Gen AI sample PDF for instant workspace demos."""
    sample_bytes = build_sample_pdf_bytes()
    return await _ingest_pdf_bytes(
        "PaperLens_RAG_Guide.pdf", sample_bytes, user, store, ai_client, settings
    )


@router.post("/search", response_model=list[SourceCitation])
async def search_workspace(
    body: WorkspaceSearchRequest,
    user: AuthenticatedUser = Depends(get_current_user),
    store: BaseStore = Depends(get_store),
    ai_client: GeminiAIClient = Depends(get_ai_client),
) -> list[SourceCitation]:
    """Run hybrid semantic + BM25 RRF search across all PDFs in user workspace."""
    return await retrieve_evidence(
        store=store,
        ai_client=ai_client,
        user_id=user.id,
        question=body.query,
        document_id=None,
        top_k=body.top_k,
    )


@router.get("/{document_id}", response_model=DocumentInfo)
async def get_document(
    document_id: str,
    user: AuthenticatedUser = Depends(get_current_user),
    store: BaseStore = Depends(get_store),
) -> DocumentInfo:
    """Fetch metadata for one uploaded PDF."""
    doc = await store.get_document(user.id, document_id)
    if not doc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")
    return doc


@router.get("/{document_id}/file")
async def download_document_file(
    document_id: str,
    user: AuthenticatedUser = Depends(get_current_user),
    store: BaseStore = Depends(get_store),
) -> Response:
    """Serve raw PDF bytes for in-browser citation preview."""
    found = await store.get_document_file(user.id, document_id)
    if not found:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="PDF file not found.")
    filename, pdf_bytes = found
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{filename}"'},
    )


@router.get("/{document_id}/pages")
async def get_document_pages(
    document_id: str,
    user: AuthenticatedUser = Depends(get_current_user),
    store: BaseStore = Depends(get_store),
) -> list[dict]:
    """Return extracted text grouped by page number for fallback/accessible page preview."""
    doc = await store.get_document(user.id, document_id)
    if not doc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")

    chunks = await store.get_document_chunks(user.id, document_id)
    by_page: dict[int, list[str]] = {}
    for ch in chunks:
        page_no = int(ch["page_number"])
        by_page.setdefault(page_no, []).append(ch["content"])

    return [
        {"page_number": page_no, "text": "\n\n".join(parts)}
        for page_no, parts in sorted(by_page.items())
    ]


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(
    document_id: str,
    user: AuthenticatedUser = Depends(get_current_user),
    store: BaseStore = Depends(get_store),
) -> None:
    """Delete a PDF document and all its indexed chunks and chat history."""
    deleted = await store.delete_document(user.id, document_id)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")


@router.post("/{document_id}/summarize", response_model=DocumentSummary)
async def summarize_document(
    document_id: str,
    body: SummarizeRequest,
    user: AuthenticatedUser = Depends(get_current_user),
    store: BaseStore = Depends(get_store),
    ai_client: GeminiAIClient = Depends(get_ai_client),
) -> DocumentSummary:
    """Generate (or return cached) summary in the requested format."""
    doc = await store.get_document(user.id, document_id)
    if not doc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")

    chunks = await store.get_document_chunks(user.id, document_id)
    summary = await generate_document_summary(
        document_id=doc.id,
        filename=doc.filename,
        chunks=chunks,
        existing_summaries=doc.summaries,
        ai_client=ai_client,
        mode=body.mode,
        force_refresh=body.force_refresh,
    )
    if not summary.cached and summary.strategy != "extractive_fallback":
        await store.save_summary(user.id, doc.id, body.mode, summary.content)
    return summary


@router.get("/{document_id}/messages", response_model=list[ChatMessageOut])
async def get_chat_history(
    document_id: str,
    user: AuthenticatedUser = Depends(get_current_user),
    store: BaseStore = Depends(get_store),
) -> list[ChatMessageOut]:
    """Retrieve persisted chat turns for a document."""
    doc = await store.get_document(user.id, document_id)
    if not doc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")
    return await store.list_chat_messages(user.id, document_id)


@router.delete("/{document_id}/messages", status_code=status.HTTP_204_NO_CONTENT)
async def clear_chat_history(
    document_id: str,
    user: AuthenticatedUser = Depends(get_current_user),
    store: BaseStore = Depends(get_store),
) -> None:
    """Clear conversation history for a document."""
    doc = await store.get_document(user.id, document_id)
    if not doc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")
    await store.clear_chat_messages(user.id, document_id)


@router.post("/{document_id}/quiz", response_model=QuizResponse)
async def create_document_quiz(
    document_id: str,
    user: AuthenticatedUser = Depends(get_current_user),
    store: BaseStore = Depends(get_store),
    ai_client: GeminiAIClient = Depends(get_ai_client),
) -> QuizResponse:
    """Generate interactive study flashcards grounded in PDF pages."""
    doc = await store.get_document(user.id, document_id)
    if not doc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")
    chunks = await store.get_document_chunks(user.id, document_id)
    return await generate_study_quiz(
        document_id=doc.id,
        filename=doc.filename,
        chunks=chunks,
        ai_client=ai_client,
    )


@router.post("/{document_id}/ask", response_model=AskResponse)
async def ask_document(
    document_id: str,
    body: AskRequest,
    user: AuthenticatedUser = Depends(get_current_user),
    store: BaseStore = Depends(get_store),
    ai_client: GeminiAIClient = Depends(get_ai_client),
) -> AskResponse:
    """Synchronous grounded Q&A endpoint returning answer + retrieved sources."""
    doc = await store.get_document(user.id, document_id)
    if not doc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")

    usage = await store.get_usage(user.id)
    if usage.queries_used >= usage.queries_limit:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Daily Free Plan query limit ({usage.queries_limit} questions) reached.",
        )

    return await answer_question(
        store=store,
        ai_client=ai_client,
        user_id=user.id,
        document_id=doc.id,
        question=body.question,
        top_k=body.top_k,
        scope=body.scope,
    )


@router.post("/{document_id}/ask/stream")
async def ask_document_stream(
    document_id: str,
    body: AskRequest,
    user: AuthenticatedUser = Depends(get_current_user),
    store: BaseStore = Depends(get_store),
    ai_client: GeminiAIClient = Depends(get_ai_client),
) -> StreamingResponse:
    """Server-Sent Events endpoint streaming sources, tokens, and completion metadata."""
    doc = await store.get_document(user.id, document_id)
    if not doc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")

    usage = await store.get_usage(user.id)
    if usage.queries_used >= usage.queries_limit:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Daily Free Plan query limit ({usage.queries_limit} questions) reached.",
        )

    return StreamingResponse(
        stream_answer_question(
            store=store,
            ai_client=ai_client,
            user_id=user.id,
            document_id=doc.id,
            question=body.question,
            top_k=body.top_k,
            scope=body.scope,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
