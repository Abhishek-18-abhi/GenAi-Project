"""Pydantic models for API requests, responses, and internal domain objects."""

from datetime import datetime, UTC
from typing import Any, Literal
from pydantic import BaseModel, Field


SummaryMode = Literal["executive", "bullets", "detailed", "study_notes"]


class PageText(BaseModel):
    """Extracted text for a single PDF page."""

    page_number: int
    text: str


class TextChunk(BaseModel):
    """Chunked segment of a PDF page with positional and section metadata."""

    document_id: str
    page_number: int
    chunk_index: int
    content: str
    section_heading: str = ""
    embedding: list[float] = Field(default_factory=list)


class SourceCitation(BaseModel):
    """Retrieved source passage attached to an assistant answer."""

    chunk_id: str
    document_id: str
    filename: str
    page_number: int
    chunk_index: int
    snippet: str
    full_text: str = Field(default="", exclude=True)
    section_heading: str = ""
    semantic_score: float = 0.0
    keyword_score: float = 0.0
    hybrid_score: float = 0.0
    rerank_score: float = 0.0


class DocumentSummary(BaseModel):
    """Cached or freshly generated summary for a document and mode."""

    document_id: str
    mode: SummaryMode
    content: str
    model_used: str
    strategy: Literal["direct", "map_reduce", "trained_nlp", "extractive_fallback"]
    cached: bool = False
    degraded: bool = False
    degraded_reason: str = ""
    generated_at: str


class DocumentInfo(BaseModel):
    """Metadata for an uploaded PDF document."""

    id: str
    user_id: str
    filename: str
    file_size_bytes: int
    page_count: int
    chunk_count: int
    file_hash: str
    collection_id: str | None = None
    collection_name: str = ""
    summaries: dict[str, str] = Field(default_factory=dict)
    created_at: str


class ChatMessageOut(BaseModel):
    """Persisted chat turn for a document or workspace."""

    id: str
    document_id: str
    role: Literal["user", "assistant"]
    content: str
    sources: list[SourceCitation] = Field(default_factory=list)
    degraded: bool = False
    degraded_reason: str = ""
    created_at: str


class SummarizeRequest(BaseModel):
    """Request body for generating a PDF summary."""

    mode: SummaryMode = "executive"
    force_refresh: bool = False
    language: str = Field(default="auto", max_length=16)


class AskRequest(BaseModel):
    """Request body for grounded question answering with optional RAG controls."""

    question: str = Field(..., min_length=1, max_length=2000)
    top_k: int = Field(default=5, ge=1, le=12)
    scope: Literal["document", "workspace"] = "document"
    language: str = Field(default="auto", max_length=16)
    enable_rewrite: bool | None = None
    rerank_mode: Literal["none", "lexical_cross", "llm"] | None = None
    enable_mmr: bool | None = None
    neighbor_window: int | None = Field(default=None, ge=0, le=3)


class AskResponse(BaseModel):
    """Synchronous Q&A response with citations and verification metadata."""

    answer: str
    sources: list[SourceCitation]
    model_used: str
    message_id: str
    degraded: bool = False
    degraded_reason: str = ""
    standalone_query: str = ""
    unsupported_citations: list[int] = Field(default_factory=list)


class UsageStats(BaseModel):
    """Daily SaaS quota status for the active user."""

    plan: str = "Free Plan"
    date: str
    uploads_used: int
    uploads_limit: int
    queries_used: int
    queries_limit: int


class UserProfile(BaseModel):
    """Authenticated user profile."""

    id: str
    email: str
    phone: str = ""
    email_verified: bool = True
    phone_verified: bool = True
    mode: Literal["neon_auth", "local_auth"]
    usage: UsageStats


class AuthCredentials(BaseModel):
    """Email and password credentials for sign-in."""

    email: str = Field(..., min_length=3, max_length=254)
    password: str = Field(..., min_length=6, max_length=128)


class RegisterStartRequest(BaseModel):
    """Registration payload requiring valid email, phone, and matching passwords."""

    email: str = Field(..., min_length=5, max_length=254)
    phone: str = Field(..., min_length=10, max_length=24)
    password: str = Field(..., min_length=8, max_length=128)
    confirm_password: str = Field(..., min_length=8, max_length=128)


class RegisterStartResponse(BaseModel):
    """Response after sending email authorization and phone OTP codes."""

    challenge_id: str
    email: str
    phone: str
    message: str
    email_delivery: Literal["smtp", "preview"]
    phone_delivery: Literal["sms", "email_fallback", "preview"]
    preview_email_code: str | None = None
    preview_phone_code: str | None = None


class RegisterVerifyRequest(BaseModel):
    """Verification payload containing email and phone OTP codes."""

    challenge_id: str = Field(..., min_length=6, max_length=128)
    email_code: str = Field(..., min_length=6, max_length=12)
    phone_code: str = Field(..., min_length=6, max_length=12)


class ForgotPasswordStartRequest(BaseModel):
    """Step 1: Request password reset for a registered email."""

    email: str = Field(..., min_length=5, max_length=254)


class ForgotPasswordStartResponse(BaseModel):
    """Step 1 response confirming reset OTP sent to registered email."""

    challenge_id: str
    email: str
    message: str
    email_delivery: Literal["smtp", "preview"]
    preview_code: str | None = None


class ForgotPasswordSubmitRequest(BaseModel):
    """Step 2: Validate reset OTP and create + confirm a new password."""

    challenge_id: str = Field(..., min_length=6, max_length=128)
    reset_code: str = Field(..., min_length=6, max_length=12)
    new_password: str = Field(..., min_length=8, max_length=128)
    confirm_password: str = Field(..., min_length=8, max_length=128)


class ForgotPasswordSubmitResponse(BaseModel):
    """Step 2 response requesting final email verification after creating new password."""

    verify_challenge_id: str
    email: str
    message: str
    email_delivery: Literal["smtp", "preview"]
    preview_code: str | None = None


class ForgotPasswordVerifyRequest(BaseModel):
    """Step 3: Verify email confirmation code to activate the new password."""

    verify_challenge_id: str = Field(..., min_length=6, max_length=128)
    verification_code: str = Field(..., min_length=6, max_length=12)


class MessageResponse(BaseModel):
    """Simple status message response."""

    message: str


class PhoneOtpStartRequest(BaseModel):
    """Phone OTP request for cloud/Supabase registration."""

    phone: str = Field(..., min_length=10, max_length=24)
    email: str | None = None


class PhoneOtpStartResponse(BaseModel):
    """Stateless HMAC phone OTP challenge response."""

    challenge_token: str
    phone: str
    message: str
    phone_delivery: Literal["sms", "email_fallback", "preview"]
    preview_phone_code: str | None = None


class PhoneOtpVerifyRequest(BaseModel):
    """Verify phone OTP against stateless HMAC challenge token."""

    challenge_token: str = Field(..., min_length=10)
    code: str = Field(..., min_length=6, max_length=12)


class PhoneOtpVerifyResponse(BaseModel):
    """Confirmation of verified phone number."""

    verified: bool
    phone: str


class AuthTokenResponse(BaseModel):
    """Bearer token response for authenticated sessions."""

    access_token: str
    token_type: str = "bearer"
    user: UserProfile


class WorkspaceBootstrapResponse(BaseModel):
    """Combined initial workspace payload (profile + documents) for single-round-trip startup."""

    user: UserProfile
    documents: list[DocumentInfo]


class SystemStatus(BaseModel):
    """Public capability flags for frontend UI state."""

    app_name: str
    version: str
    storage_backend: Literal["local_sqlite", "neon_postgres"]
    llm_configured: bool
    byok_active: bool = False
    llm_model: str
    embedding_model: str
    neon_auth_enabled: bool
    neon_realtime_enabled: bool = False
    neon_object_storage_enabled: bool = False
    model_health: dict[str, Any] = Field(default_factory=dict)
    timestamp: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())


class IngestJobStatus(BaseModel):
    """Background PDF ingestion job state with progress percentage and cache metadata."""

    job_id: str
    status: Literal[
        "queued", "extracting", "chunking", "embedding", "saving", "completed", "failed"
    ]
    progress_pct: int = 0
    message: str = ""
    filename: str = ""
    cache_hit: bool = False
    document: DocumentInfo | None = None
    error: str = ""
    created_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())
    updated_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())


class QuizCard(BaseModel):
    """Interactive flashcard / self-test question grounded in a PDF page."""

    id: str
    question: str
    answer: str
    page_number: int
    topic: str = "Key Concept"


class QuizResponse(BaseModel):
    """Collection of generated study flashcards for a PDF."""

    document_id: str
    cards: list[QuizCard]
    model_used: str
    degraded: bool = False
    degraded_reason: str = ""


class WorkspaceSearchRequest(BaseModel):
    """Cross-workspace hybrid semantic + keyword search query."""

    query: str = Field(..., min_length=1, max_length=500)
    top_k: int = Field(default=8, ge=1, le=20)


class AuthModeResponse(BaseModel):
    """Public authentication capability flags for Python-served UI."""

    neon_auth_enabled: bool
    twilio_sms_enabled: bool


class NeonRegisterRequest(BaseModel):
    """Verify phone OTP + register Neon Auth account + email OTP."""

    email: str = Field(..., min_length=3, max_length=254)
    password: str = Field(..., min_length=8, max_length=128)
    confirm_password: str = Field(..., min_length=8, max_length=128)
    phone_challenge_token: str = Field(..., min_length=10)
    phone_code: str = Field(..., min_length=4, max_length=24)


class NeonVerifyEmailRequest(BaseModel):
    """Complete Neon Auth email OTP verification and optional immediate sign-in."""

    email: str = Field(..., min_length=3, max_length=254)
    otp: str = Field(..., min_length=4, max_length=12)
    password: str | None = Field(default=None, min_length=8, max_length=128)


class NeonForgotResetRequest(BaseModel):
    """Reset Neon Auth password with email OTP and issue final email verify code."""

    email: str = Field(..., min_length=3, max_length=254)
    otp: str = Field(..., min_length=4, max_length=12)
    new_password: str = Field(..., min_length=8, max_length=128)
    confirm_password: str = Field(..., min_length=8, max_length=128)


class NeonForgotVerifyRequest(BaseModel):
    """Final email verification after Neon Auth password reset."""

    email: str = Field(..., min_length=3, max_length=254)
    otp: str = Field(..., min_length=4, max_length=12)


class FeedbackCreateRequest(BaseModel):
    """Submit thumbs up/down feedback on an assistant answer."""

    message_id: str = Field(..., min_length=1, max_length=128)
    rating: Literal["up", "down"]
    comment: str = Field(default="", max_length=1000)


class FeedbackItem(BaseModel):
    """Persisted user feedback row for eval review."""

    id: str
    document_id: str
    filename: str = ""
    message_id: str
    rating: Literal["up", "down"]
    comment: str = ""
    question: str = ""
    answer_excerpt: str = ""
    created_at: str


class EvalFeedbackReport(BaseModel):
    """Aggregated feedback metrics and recent reviews."""

    total: int
    thumbs_up: int
    thumbs_down: int
    approval_rate: float
    items: list[FeedbackItem] = Field(default_factory=list)


class HighlightBox(BaseModel):
    """Normalized percentage bounding box (0..100) for a highlighted PDF citation."""

    x0: float
    y0: float
    x1: float
    y1: float
    width: float
    height: float


class CitationHighlightResponse(BaseModel):
    """PyMuPDF citation search highlight coordinates + optional rendered page image."""

    document_id: str
    page_number: int
    query: str
    matched_terms: list[str] = Field(default_factory=list)
    boxes: list[HighlightBox] = Field(default_factory=list)
    snippet: str = ""
    image_data_url: str = ""
    highlighter: str = "pymupdf"


class CompareRequest(BaseModel):
    """Compare two uploaded documents side-by-side."""

    document_id_a: str = Field(..., min_length=1, max_length=128)
    document_id_b: str = Field(..., min_length=1, max_length=128)
    focus_query: str = Field(default="", max_length=500)
    language: str = Field(default="auto", max_length=16)


class CompareResponse(BaseModel):
    """Structured two-document comparison with citations from both PDFs."""

    document_id_a: str
    filename_a: str
    document_id_b: str
    filename_b: str
    language: str = "en"
    comparison_markdown: str
    similarities: list[str] = Field(default_factory=list)
    differences: list[str] = Field(default_factory=list)
    contradictions: list[str] = Field(default_factory=list)
    citations_a: list[SourceCitation] = Field(default_factory=list)
    citations_b: list[SourceCitation] = Field(default_factory=list)
    model_used: str
    degraded: bool = False
    degraded_reason: str = ""


class CollectionCreateRequest(BaseModel):
    """Create a folder / collection for organizing documents."""

    name: str = Field(..., min_length=1, max_length=80)
    color: str = Field(default="#6366f1", max_length=24)


class CollectionOut(BaseModel):
    """Document collection / folder summary."""

    id: str
    name: str
    color: str
    document_count: int = 0
    created_at: str


class DocumentMoveCollectionRequest(BaseModel):
    """Assign or clear a document's collection folder."""

    collection_id: str | None = Field(default=None, max_length=128)


class ShareCreateRequest(BaseModel):
    """Create a read-only public share token for a document's summary and/or chat."""

    include_summary: bool = True
    include_chat: bool = True
    summary_mode: SummaryMode = "executive"
    expires_hours: int = Field(default=168, ge=1, le=2160)


class ShareLinkOut(BaseModel):
    """Created share token descriptor."""

    token: str
    document_id: str
    share_url: str
    api_url: str
    include_summary: bool
    include_chat: bool
    summary_mode: str
    expires_at: int
    created_at: str


class SharedDocumentView(BaseModel):
    """Public read-only snapshot returned by GET /api/share/{token}."""

    token: str
    filename: str
    page_count: int
    summary_mode: str
    summary: str = ""
    messages: list[ChatMessageOut] = Field(default_factory=list)
    created_at: str


class GlossaryItem(BaseModel):
    """Extracted key term and grounded definition."""

    term: str
    definition: str
    page_number: int
    category: str = "Concept"


class OutlineNode(BaseModel):
    """Hierarchical section/mind-map node."""

    title: str
    page_number: int
    children: list["OutlineNode"] = Field(default_factory=list)


class DocumentInsightsResponse(BaseModel):
    """Extracted glossary + mind-map outline for a document."""

    document_id: str
    filename: str
    glossary: list[GlossaryItem] = Field(default_factory=list)
    outline: OutlineNode
    model_used: str
    degraded: bool = False
    degraded_reason: str = ""
