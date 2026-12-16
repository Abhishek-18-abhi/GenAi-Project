"""Authenticated Neon Realtime sealed live query endpoints."""

from datetime import date
import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from app.config import Settings, get_settings
from app.dependencies import AuthenticatedUser, get_current_user, get_store
from app.services.realtime import PgParam, seal_live_query
from app.services.store import BaseStore

router = APIRouter(prefix="/api/realtime", tags=["realtime"])


class SealedLiveQueryOut(BaseModel):
    """Sealed live query capability consumed by `@neon/realtime/client`."""

    capability: str
    queryFingerprint: str
    expiresAt: int


class DocumentMessagesLiveRequest(BaseModel):
    """Request body for sealing a document's live chat query."""

    document_id: str = Field(..., min_length=1, max_length=128)


def _require_realtime_settings(settings: Settings) -> tuple[str, str]:
    if not settings.is_neon_realtime_enabled:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Neon Realtime is not enabled in the current environment.",
        )
    return settings.neon_realtime_secret.strip(), settings.resolved_realtime_db


@router.post("/documents-live", response_model=SealedLiveQueryOut)
async def seal_documents_live_query(
    user: AuthenticatedUser = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> SealedLiveQueryOut:
    """Seal an authorized live SQL query for the caller's documents."""
    secret, database = _require_realtime_settings(settings)
    sealed = seal_live_query(
        sql=(
            "SELECT id, user_id, filename, file_size_bytes, page_count, "
            "chunk_count, file_hash, summaries, created_at "
            "FROM public.documents "
            "WHERE user_id = $1 "
            "ORDER BY created_at DESC"
        ),
        parameters=[user.id],
        database=database,
        secret=secret,
    )
    return SealedLiveQueryOut(**sealed)


@router.post("/messages-live", response_model=SealedLiveQueryOut)
async def seal_messages_live_query(
    payload: DocumentMessagesLiveRequest,
    user: AuthenticatedUser = Depends(get_current_user),
    store: BaseStore = Depends(get_store),
    settings: Settings = Depends(get_settings),
) -> SealedLiveQueryOut:
    """Seal an authorized live SQL query for a document's chat history."""
    secret, database = _require_realtime_settings(settings)
    try:
        doc_uuid = str(uuid.UUID(payload.document_id.strip()))
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid document ID.",
        ) from exc

    doc = await store.get_document(user.id, doc_uuid)
    if not doc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")

    sealed = seal_live_query(
        sql=(
            "SELECT c.id, c.document_id, c.role, c.content, c.sources, c.created_at "
            "FROM public.chat_messages c "
            "INNER JOIN public.documents d ON d.id = c.document_id "
            "WHERE d.user_id = $1 AND c.user_id = $1 AND c.document_id = $2::uuid "
            "ORDER BY c.created_at ASC "
            "LIMIT 40"
        ),
        parameters=[user.id, doc_uuid],
        database=database,
        secret=secret,
    )
    return SealedLiveQueryOut(**sealed)


@router.post("/usage-live", response_model=SealedLiveQueryOut)
async def seal_usage_live_query(
    user: AuthenticatedUser = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> SealedLiveQueryOut:
    """Seal an authorized live SQL query for today's user quota counters."""
    secret, database = _require_realtime_settings(settings)
    today = date.today().isoformat()
    sealed = seal_live_query(
        sql=(
            "SELECT user_id, usage_date, uploads_count, queries_count "
            "FROM public.daily_usage "
            "WHERE user_id = $1 AND usage_date = $2"
        ),
        parameters=[user.id, PgParam.date(today)],
        database=database,
        secret=secret,
    )
    return SealedLiveQueryOut(**sealed)
