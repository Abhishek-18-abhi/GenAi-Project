"""Document ingestion, PDF preview, background jobs, summarization, and RAG Q&A endpoints."""

import asyncio
import logging
import uuid

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile, status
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
    IngestJobStatus,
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
    extract_pdf_pages_with_ocr,
    sanitize_filename,
)
from app.services.qa_engine import answer_question, retrieve_evidence, stream_answer_question
from app.services.quiz_engine import generate_study_quiz
from app.services.rate_limit import enforce_rate_limit
from app.services.store import BaseStore
from app.services.summarizer import generate_document_summary

logger = logging.getLogger(__name__)
_BACKGROUND_TASKS: set[asyncio.Task] = set()

router = APIRouter(prefix="/api/documents", tags=["documents"])


@router.get("", response_model=list[DocumentInfo])
async def list_documents(
    user: AuthenticatedUser = Depends(get_current_user),
    store: BaseStore = Depends(get_store),
) -> list[DocumentInfo]:
    """List PDFs belonging to the authenticated workspace user."""
    docs = await store.list_documents(user.id)
    cols, doc_map = await store.list_collections(user.id)
    col_names = {c.id: c.name for c in cols}
    for d in docs:
        cid = doc_map.get(d.id)
        d.collection_id = cid
        d.collection_name = col_names.get(cid, "") if cid else ""
    return docs


async def _read_and_validate_upload(file: UploadFile, settings: Settings) -> tuple[str, bytes]:
    """Stream upload in 64KB chunks, validate PDF MIME/extension, size cap, and %PDF- signature."""
    fname = sanitize_filename(file.filename)
    is_pdf_mime = (file.content_type or "").lower() in {"application/pdf", "application/x-pdf"}
    if not (file.filename or "").lower().endswith(".pdf") and not is_pdf_mime:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only .pdf files are supported.",
        )

    max_bytes = settings.max_pdf_size_mb * 1024 * 1024
    buf = bytearray()
    chunk_size = 64 * 1024
    while True:
        piece = await file.read(chunk_size)
        if not piece:
            break
        buf.extend(piece)
        if len(buf) > max_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=f"PDF exceeds maximum allowed size ({settings.max_pdf_size_mb} MB).",
            )
    file_bytes = bytes(buf)
    if not file_bytes or file_bytes.lstrip()[:5] != b"%PDF-":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid PDF file: missing %PDF- header signature.",
        )
    return fname, file_bytes


async def _ingest_pdf_bytes(
    filename: str,
    file_bytes: bytes,
    user: AuthenticatedUser,
    store: BaseStore,
    ai_client: GeminiAIClient,
    settings: Settings,
    progress_cb=None,
) -> tuple[DocumentInfo, bool]:
    """Shared non-blocking ingestion pipeline with file-hash embedding cache."""
    usage = await store.get_usage(user.id)
    if usage.uploads_used >= usage.uploads_limit:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Daily Free Plan upload limit ({usage.uploads_limit} PDFs) reached.",
        )

    max_bytes = settings.max_pdf_size_mb * 1024 * 1024
    if not file_bytes or len(file_bytes) > max_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE
            if len(file_bytes) > max_bytes
            else status.HTTP_400_BAD_REQUEST,
            detail=f"PDF must be non-empty and under {settings.max_pdf_size_mb} MB.",
        )

    safe_name = sanitize_filename(filename)
    if progress_cb is not None:
        await progress_cb("extracting", 25, f"Extracting text from {safe_name}...", False)

    try:
        pages = await extract_pdf_pages_with_ocr(
            file_bytes=file_bytes,
            max_pages=settings.max_pdf_pages,
            ai_client=ai_client,
            enable_ocr=settings.rag_ocr_enabled,
            enable_tables=settings.rag_table_extraction_enabled,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc

    doc_id = str(uuid.uuid4())
    if progress_cb is not None:
        await progress_cb("chunking", 45, f"Chunking {len(pages)} pages...", False)

    chunks = await asyncio.to_thread(
        chunk_pages,
        doc_id,
        pages,
        settings.chunk_size,
        settings.chunk_overlap,
    )
    if not chunks:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Could not extract usable text chunks from this PDF.",
        )

    file_hash = compute_file_hash(file_bytes)
    embed_model_tag = (
        ai_client.settings.gemini_embedding_model if ai_client.is_configured else "local-hash-v1"
    )
    cached_payload = await store.get_cached_embeddings(
        file_hash=file_hash,
        model_name=embed_model_tag,
        chunk_size=settings.chunk_size,
        chunk_overlap=settings.chunk_overlap,
    )

    cache_hit = False
    if cached_payload and len(cached_payload) == len(chunks) and all(
        c.get("content") == ch.content and len(c.get("embedding") or []) > 0
        for c, ch in zip(cached_payload, chunks)
    ):
        cache_hit = True
        for ch, cached_item in zip(chunks, cached_payload):
            ch.embedding = list(cached_item["embedding"])
        if progress_cb is not None:
            await progress_cb("embedding", 80, "Reused cached vector embeddings (instant hit).", True)
    else:
        if progress_cb is not None:
            await progress_cb("embedding", 70, f"Generating embeddings for {len(chunks)} chunks...", False)
        embeddings, embed_degraded, _ = await ai_client.embed_texts_with_status(
            [chunk.content for chunk in chunks],
            task_type="RETRIEVAL_DOCUMENT",
        )
        for chunk, vector in zip(chunks, embeddings):
            chunk.embedding = vector
        if not embed_degraded or not ai_client.is_configured:
            cache_rows = [{"content": ch.content, "embedding": ch.embedding} for ch in chunks]
            await store.save_cached_embeddings(
                file_hash=file_hash,
                model_name=embed_model_tag,
                chunk_size=settings.chunk_size,
                chunk_overlap=settings.chunk_overlap,
                chunks_payload=cache_rows,
            )

    if progress_cb is not None:
        await progress_cb("saving", 92, "Indexing chunks & metadata...", cache_hit)

    doc = await store.save_document(
        user_id=user.id,
        filename=safe_name,
        file_bytes=file_bytes,
        file_hash=file_hash,
        page_count=len(pages),
        chunks=chunks,
        document_id=doc_id,
    )
    await store.increment_usage(user.id, "upload")
    return doc, cache_hit


@router.post("/upload", response_model=DocumentInfo, status_code=status.HTTP_201_CREATED)
async def upload_pdf(
    request: Request,
    file: UploadFile = File(...),
    user: AuthenticatedUser = Depends(get_current_user),
    store: BaseStore = Depends(get_store),
    ai_client: GeminiAIClient = Depends(get_ai_client),
    settings: Settings = Depends(get_settings),
) -> DocumentInfo:
    """Ingest a PDF: validate signature & streamed size limit, chunk, embed/cache, and index."""
    await enforce_rate_limit(
        request, store, settings, "doc_upload", settings.rate_limit_upload_max, user_id=user.id
    )
    fname, file_bytes = await _read_and_validate_upload(file, settings)
    doc, _ = await _ingest_pdf_bytes(fname, file_bytes, user, store, ai_client, settings)
    return doc


@router.post("/upload/async", response_model=IngestJobStatus, status_code=status.HTTP_202_ACCEPTED)
async def upload_pdf_async(
    request: Request,
    file: UploadFile = File(...),
    user: AuthenticatedUser = Depends(get_current_user),
    store: BaseStore = Depends(get_store),
    ai_client: GeminiAIClient = Depends(get_ai_client),
    settings: Settings = Depends(get_settings),
) -> IngestJobStatus:
    """Queue a PDF for background ingestion with persisted progress & embedding caching."""
    await enforce_rate_limit(
        request, store, settings, "doc_upload", settings.rate_limit_upload_max, user_id=user.id
    )
    fname, file_bytes = await _read_and_validate_upload(file, settings)
    job_id = str(uuid.uuid4())
    initial = await store.create_ingest_job(user.id, job_id, fname)

    async def _worker() -> None:
        async def _progress(stage, pct: int, msg: str, hit: bool) -> None:
            await store.update_ingest_job(
                user.id,
                job_id,
                status=stage,
                progress_pct=pct,
                message=msg,
                cache_hit=hit,
            )

        try:
            doc, cache_hit = await _ingest_pdf_bytes(
                fname,
                file_bytes,
                user,
                store,
                ai_client,
                settings,
                progress_cb=_progress,
            )
            await store.update_ingest_job(
                user.id,
                job_id,
                status="completed",
                progress_pct=100,
                message=f"Indexed {doc.filename} ({doc.page_count} pages)"
                + (" [embedding cache hit]" if cache_hit else ""),
                cache_hit=cache_hit,
                document=doc,
            )
        except HTTPException as exc:
            await store.update_ingest_job(
                user.id,
                job_id,
                status="failed",
                progress_pct=100,
                message="Ingestion rejected.",
                error=str(exc.detail),
            )
        except Exception as exc:
            logger.exception("Background PDF ingestion job %s failed", job_id)
            await store.update_ingest_job(
                user.id,
                job_id,
                status="failed",
                progress_pct=100,
                message="Background ingestion failed.",
                error=f"Internal error during PDF processing ({type(exc).__name__}).",
            )

    task = asyncio.create_task(_worker())
    _BACKGROUND_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_TASKS.discard)
    registry = getattr(request.app.state, "ingest_tasks", None)
    if registry is not None:
        registry.add(task)
        task.add_done_callback(registry.discard)
    return initial


@router.get("/jobs/{job_id}", response_model=IngestJobStatus)
async def get_ingest_job_status(
    job_id: str,
    user: AuthenticatedUser = Depends(get_current_user),
    store: BaseStore = Depends(get_store),
) -> IngestJobStatus:
    """Poll background ingestion status and resulting DocumentInfo."""
    job = await store.get_ingest_job(user.id, job_id)
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ingestion job not found.")
    return job


@router.get("/jobs/{job_id}/stream")
async def stream_ingest_job_status(
    job_id: str,
    user: AuthenticatedUser = Depends(get_current_user),
    store: BaseStore = Depends(get_store),
) -> StreamingResponse:
    """Stream real-time Server-Sent Events progress for a background PDF ingestion job."""
    job = await store.get_ingest_job(user.id, job_id)
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ingestion job not found.")

    async def _events():
        last_signature = ""
        for _ in range(180):
            cur = await store.get_ingest_job(user.id, job_id)
            if not cur:
                break
            sig = f"{cur.status}:{cur.progress_pct}:{cur.message}"
            if sig != last_signature:
                last_signature = sig
                yield f"event: progress\ndata: {cur.model_dump_json()}\n\n"
            if cur.status in ("completed", "failed"):
                break
            await asyncio.sleep(0.35)

    return StreamingResponse(
        _events(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/sample", response_model=DocumentInfo, status_code=status.HTTP_201_CREATED)
async def load_sample_pdf(
    request: Request,
    user: AuthenticatedUser = Depends(get_current_user),
    store: BaseStore = Depends(get_store),
    ai_client: GeminiAIClient = Depends(get_ai_client),
    settings: Settings = Depends(get_settings),
) -> DocumentInfo:
    """Generate and ingest a multi-page Gen AI sample PDF for instant workspace demos."""
    await enforce_rate_limit(
        request, store, settings, "doc_upload", settings.rate_limit_upload_max, user_id=user.id
    )
    sample_bytes = await asyncio.to_thread(build_sample_pdf_bytes)
    doc, _ = await _ingest_pdf_bytes(
        "PaperLens_RAG_Guide.pdf", sample_bytes, user, store, ai_client, settings
    )
    return doc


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
        language=body.language,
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
    request: Request,
    user: AuthenticatedUser = Depends(get_current_user),
    store: BaseStore = Depends(get_store),
    ai_client: GeminiAIClient = Depends(get_ai_client),
    settings: Settings = Depends(get_settings),
) -> AskResponse:
    """Synchronous grounded Q&A endpoint returning answer + retrieved sources."""
    await enforce_rate_limit(
        request, store, settings, "doc_ask", settings.rate_limit_ask_max, user_id=user.id
    )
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
        language=body.language,
        enable_rewrite=body.enable_rewrite,
        rerank_mode=body.rerank_mode,
        enable_mmr=body.enable_mmr,
        neighbor_window=body.neighbor_window,
    )


@router.post("/{document_id}/ask/stream")
async def ask_document_stream(
    document_id: str,
    body: AskRequest,
    request: Request,
    user: AuthenticatedUser = Depends(get_current_user),
    store: BaseStore = Depends(get_store),
    ai_client: GeminiAIClient = Depends(get_ai_client),
    settings: Settings = Depends(get_settings),
) -> StreamingResponse:
    """Server-Sent Events endpoint streaming sources, tokens, and completion metadata."""
    await enforce_rate_limit(
        request, store, settings, "doc_ask", settings.rate_limit_ask_max, user_id=user.id
    )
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
            language=body.language,
            enable_rewrite=body.enable_rewrite,
            rerank_mode=body.rerank_mode,
            enable_mmr=body.enable_mmr,
            neighbor_window=body.neighbor_window,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
