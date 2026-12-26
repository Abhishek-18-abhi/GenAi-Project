"""Phase 8 Advanced RAG & Multi-Format Intelligence API router."""

from __future__ import annotations

import asyncio
import hashlib
import re
from pathlib import Path
from typing import Annotated
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, UploadFile
from pydantic import BaseModel, Field, StringConstraints

from ...core.database import db
from ...core.security import CurrentUser
from ...services.format_parser import (
    ALLOWED_FORMATS,
    MAX_URL_BYTES,
    NON_PDF_FORMATS,
    URL_TIMEOUT_SECONDS,
    dispatch_format,
    parse_url_html,
    validate_safe_url,
)
from ...services.intelligence import (
    compare_matrix,
    cross_summary,
    detect_conflicts,
    extract_entities,
    suggest_prompts,
    version_diff,
)
from ...services.limits import limit
from ...services.query_cache import cache_stats, invalidate_user
from ...services.usage_service import check, meter, usage
from .productivity import classify_document

router = APIRouter(prefix="/intelligence", tags=["intelligence"])

_UNSAFE_FILENAME_RE = re.compile(r"[^\w.\- ]+")


def _clean_filename(raw: str, fallback: str = "imported.txt") -> str:
    base = Path((raw or "").replace("\\", "/")).name.strip()
    base = _UNSAFE_FILENAME_RE.sub("_", base).strip(" ._")
    if not base:
        return fallback
    return base[:160]


class _NoRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _fetch_safe_html(url: str, max_redirects: int = 3) -> tuple[str, str]:
    """Fetch HTTPS HTML safely with SSRF validation on every redirect hop."""
    current_url = url
    opener = build_opener(_NoRedirectHandler)
    for _ in range(max_redirects + 1):
        normalized, _ = validate_safe_url(current_url)
        req = Request(
            normalized,
            headers={
                "User-Agent": "DocuMindBot/1.0 (safe document import)",
                "Accept": "text/html,application/xhtml+xml,text/plain;q=0.8",
            },
        )
        try:
            with opener.open(req, timeout=URL_TIMEOUT_SECONDS) as resp:
                status = getattr(resp, "status", 200)
                if status in (301, 302, 303, 307, 308):
                    location = resp.headers.get("Location")
                    if not location:
                        raise ValueError("Redirect missing Location header.")
                    current_url = urljoin(normalized, location)
                    continue
                ctype = (resp.headers.get("Content-Type") or "").lower()
                if ctype and not any(
                    tok in ctype for tok in ("text/html", "application/xhtml+xml", "text/plain")
                ):
                    raise ValueError("URL must return HTML or plain text.")
                raw = resp.read(MAX_URL_BYTES + 1)
                if len(raw) > MAX_URL_BYTES:
                    raise ValueError("Remote page exceeds 2 MB limit.")
                return normalized, raw.decode("utf-8", errors="replace")
        except HTTPError as exc:
            if exc.code in (301, 302, 303, 307, 308):
                location = exc.headers.get("Location") if exc.headers else None
                if not location:
                    raise ValueError("Redirect missing Location header.") from exc
                current_url = urljoin(normalized, location)
                continue
            raise ValueError(f"Remote server returned HTTP {exc.code}.") from exc
        except (URLError, TimeoutError, OSError) as exc:
            raise ValueError("Unable to fetch remote URL.") from exc
    raise ValueError("Too many redirects while fetching URL.")


async def _load_doc_pages(
    s, uid: UUID, did: UUID, *, max_chars: int = 240000
) -> tuple[dict, list[dict]]:
    doc = await s.one(
        """SELECT id, filename, page_count, status, source_format, content_version
        FROM documents
        WHERE id=:did AND user_id=:uid AND deleted_at IS NULL AND status='ready'""",
        did=did,
        uid=uid,
    )
    if not doc:
        raise HTTPException(404, "Document unavailable or not ready.")
    pages = await s.rows(
        """WITH pages AS (
            SELECT p.page_number, p.content,
                   sum(length(p.content)) OVER (ORDER BY p.page_number) AS chars
            FROM document_pages p
            JOIN documents d ON d.id=p.document_id AND d.user_id=p.user_id
            WHERE p.user_id=:uid AND d.user_id=:uid AND d.id=:did
              AND d.deleted_at IS NULL AND d.status='ready'
        )
        SELECT page_number, content
        FROM pages
        WHERE chars - length(content) < :max_chars
        ORDER BY page_number""",
        uid=uid,
        did=did,
        max_chars=max_chars,
    )
    if not pages:
        raise HTTPException(404, "No extracted pages available for this document.")
    return doc, pages


async def _store_ready_document(
    uid: UUID,
    filename: str,
    raw_bytes: bytes,
    source_format: str,
    pages: list[dict],
) -> dict:
    digest = hashlib.sha256(raw_bytes).hexdigest()
    category = classify_document(filename)
    did = uuid4()
    page_count = len(pages)
    async with db(uid) as s:
        plan = await usage(s, uid)
        check(plan, page_count, len(raw_bytes))
        await meter(s, uid, plan["id"], 1, page_count)
        await s.rows(
            """INSERT INTO documents(
                id, user_id, filename, storage_key, page_count, size_bytes,
                checksum, status, category, source_format, content_version
            )
            VALUES(
                :did, :uid, :name, :key, :pages, :size,
                :digest, 'ready', :category, :fmt, 1
            )""",
            did=did,
            uid=uid,
            name=filename,
            key=str(did),
            pages=page_count,
            size=len(raw_bytes),
            digest=digest,
            category=category,
            fmt=source_format,
        )
        for page in pages:
            await s.rows(
                """INSERT INTO document_pages(document_id, user_id, page_number, content)
                VALUES(:did, :uid, :pno, :content)""",
                did=did,
                uid=uid,
                pno=int(page["page_number"]),
                content=str(page["content"]),
            )
    invalidate_user(uid)
    return {
        "id": did,
        "filename": filename,
        "source_format": source_format,
        "page_count": page_count,
        "status": "ready",
        "size_bytes": len(raw_bytes),
    }


class ImportUrlRequest(BaseModel):
    url: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=8, max_length=2048)
    ]
    title: str | None = Field(default=None, max_length=140)


class DocumentIdRequest(BaseModel):
    document_id: UUID


class MultiDocRequest(BaseModel):
    document_ids: list[UUID] = Field(min_length=2, max_length=5)


class VersionDiffRequest(BaseModel):
    left_id: UUID
    right_id: UUID


@router.get("/formats")
async def supported_formats(u: CurrentUser) -> dict:
    return {
        "formats": list(ALLOWED_FORMATS),
        "import_formats": list(NON_PDF_FORMATS),
        "url_import": {
            "enabled": True,
            "scheme": "https",
            "max_bytes": MAX_URL_BYTES,
            "timeout_seconds": URL_TIMEOUT_SECONDS,
        },
        "audio_transcription": {
            "enabled": False,
            "note": "Audio transcription is disabled because no paid transcription service is enabled.",
        },
    }


@router.post("/import-format", status_code=201)
async def import_format(file: UploadFile, u: CurrentUser) -> dict:
    uid = u["id"]
    await limit("format-import", str(uid), 15)
    filename = _clean_filename(file.filename or "")
    ext = Path(filename).suffix.lower().lstrip(".")
    if ext not in NON_PDF_FORMATS:
        raise HTTPException(
            415,
            f"Unsupported format '.{ext}'. Supported: {', '.join(NON_PDF_FORMATS)}.",
        )
    async with db(uid) as s:
        plan = await usage(s, uid)
        max_bytes = int(plan["max_mb"]) * 1024**2
    data = await file.read(max_bytes + 1)
    if not data:
        raise HTTPException(422, "Uploaded file is empty.")
    if len(data) > max_bytes:
        raise HTTPException(402, "File exceeds the plan's size limit.")
    try:
        src_fmt, pages = await asyncio.to_thread(dispatch_format, filename, data)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    return await _store_ready_document(uid, filename, data, src_fmt, pages)


@router.post("/import-url", status_code=201)
async def import_url(body: ImportUrlRequest, u: CurrentUser) -> dict:
    uid = u["id"]
    await limit("url-import", str(uid), 10)
    try:
        validate_safe_url(body.url)
        normalized_url, html_text = await asyncio.to_thread(_fetch_safe_html, body.url)
        pages = await asyncio.to_thread(parse_url_html, html_text)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None

    title_base = (body.title or "").strip() or normalized_url.split("//", 1)[-1].split("/", 1)[0]
    filename = _clean_filename(f"{title_base}.html", fallback="imported_page.html")
    raw_bytes = html_text.encode("utf-8", errors="replace")
    return await _store_ready_document(uid, filename, raw_bytes, "url", pages)


@router.post("/entities")
async def get_entities(body: DocumentIdRequest, u: CurrentUser) -> dict:
    uid = u["id"]
    async with db(uid) as s:
        doc, pages = await _load_doc_pages(s, uid, body.document_id)
    entities = await asyncio.to_thread(extract_entities, pages)
    return {
        "document_id": str(doc["id"]),
        "filename": doc["filename"],
        **entities,
    }


@router.post("/compare-matrix")
async def get_compare_matrix(body: MultiDocRequest, u: CurrentUser) -> dict:
    uid = u["id"]
    unique_ids = list(dict.fromkeys(body.document_ids))
    if len(unique_ids) < 2:
        raise HTTPException(422, "Select at least 2 distinct documents.")
    async with db(uid) as s:
        docs = []
        for did in unique_ids:
            doc, pages = await _load_doc_pages(s, uid, did, max_chars=160000)
            docs.append(
                {
                    "document_id": str(doc["id"]),
                    "filename": doc["filename"],
                    "pages": pages,
                }
            )
    return await asyncio.to_thread(compare_matrix, docs)


@router.post("/version-diff")
async def get_version_diff(body: VersionDiffRequest, u: CurrentUser) -> dict:
    uid = u["id"]
    if body.left_id == body.right_id:
        raise HTTPException(422, "Choose two different documents to compare versions.")
    async with db(uid) as s:
        left_doc, left_pages = await _load_doc_pages(s, uid, body.left_id, max_chars=160000)
        right_doc, right_pages = await _load_doc_pages(s, uid, body.right_id, max_chars=160000)
    diff = await asyncio.to_thread(version_diff, left_pages, right_pages)
    return {
        "left": {"document_id": str(left_doc["id"]), "filename": left_doc["filename"]},
        "right": {"document_id": str(right_doc["id"]), "filename": right_doc["filename"]},
        **diff,
    }


@router.post("/conflicts")
async def get_conflicts(body: MultiDocRequest, u: CurrentUser) -> dict:
    uid = u["id"]
    unique_ids = list(dict.fromkeys(body.document_ids))
    if len(unique_ids) < 2:
        raise HTTPException(422, "Select at least 2 distinct documents.")
    async with db(uid) as s:
        docs = []
        for did in unique_ids:
            doc, pages = await _load_doc_pages(s, uid, did, max_chars=160000)
            docs.append(
                {
                    "document_id": str(doc["id"]),
                    "filename": doc["filename"],
                    "pages": pages,
                }
            )
    return await asyncio.to_thread(detect_conflicts, docs)


@router.post("/cross-summary")
async def get_cross_summary(body: MultiDocRequest, u: CurrentUser) -> dict:
    uid = u["id"]
    unique_ids = list(dict.fromkeys(body.document_ids))
    if len(unique_ids) < 2:
        raise HTTPException(422, "Select at least 2 distinct documents.")
    async with db(uid) as s:
        docs = []
        for did in unique_ids:
            doc, pages = await _load_doc_pages(s, uid, did, max_chars=160000)
            docs.append(
                {
                    "document_id": str(doc["id"]),
                    "filename": doc["filename"],
                    "pages": pages,
                }
            )
    return await asyncio.to_thread(cross_summary, docs)


@router.get("/prompts/{document_id}")
async def get_prompts(document_id: UUID, u: CurrentUser) -> dict:
    uid = u["id"]
    async with db(uid) as s:
        doc, pages = await _load_doc_pages(s, uid, document_id, max_chars=120000)
    prompts = await asyncio.to_thread(suggest_prompts, pages, doc["filename"])
    return {
        "document_id": str(doc["id"]),
        "filename": doc["filename"],
        "prompts": prompts,
    }


@router.get("/evaluation")
async def get_evaluation(u: CurrentUser) -> dict:
    uid = u["id"]
    is_admin = u.get("role") == "admin"
    async with db(uid) as s:
        if is_admin:
            stats = await s.one(
                """SELECT
                    count(*) FILTER (WHERE feedback = 'up')::int AS up,
                    count(*) FILTER (WHERE feedback = 'down')::int AS down,
                    percentile_cont(0.50) WITHIN GROUP (ORDER BY latency_ms)
                        FILTER (WHERE latency_ms IS NOT NULL)::float AS p50_ms,
                    percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms)
                        FILTER (WHERE latency_ms IS NOT NULL)::float AS p95_ms
                FROM messages
                WHERE role = 'assistant'"""
            )
        else:
            stats = await s.one(
                """SELECT
                    count(*) FILTER (WHERE feedback = 'up')::int AS up,
                    count(*) FILTER (WHERE feedback = 'down')::int AS down,
                    percentile_cont(0.50) WITHIN GROUP (ORDER BY latency_ms)
                        FILTER (WHERE latency_ms IS NOT NULL)::float AS p50_ms,
                    percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms)
                        FILTER (WHERE latency_ms IS NOT NULL)::float AS p95_ms
                FROM messages
                WHERE user_id = :uid AND role = 'assistant'""",
                uid=uid,
            )

    return {
        "historical_benchmarks": {
            "source": "historical_baseline",
            "full_104": {
                "hit_at_1": "73/78 (93.6%)",
                "citation_accuracy": "71/77 (92.2%)",
                "citation_coverage": "71/78 (91.0%)",
                "answer_evidence_match": "71/78 (91.0%)",
                "not_found_accuracy": "22/26 (84.6%)",
            },
            "holdout_56": {
                "hit_at_1": "37/42 (88.1%)",
                "citation_accuracy": "35/41 (85.4%)",
                "citation_coverage": "35/42 (83.3%)",
                "answer_evidence_match": "35/42 (83.3%)",
                "not_found_accuracy": "10/14 (71.4%)",
            },
            "real_pdf_checks": {
                "original_checks": "10/10",
                "additional_layout_checks": "15/15",
            },
        },
        "live_feedback": {
            "scope": "global" if is_admin else "user",
            "up": int((stats or {}).get("up") or 0),
            "down": int((stats or {}).get("down") or 0),
        },
        "latency_ms": {
            "p50": round(float(stats["p50_ms"]), 1)
            if stats and stats.get("p50_ms") is not None
            else None,
            "p95": round(float(stats["p95_ms"]), 1)
            if stats and stats.get("p95_ms") is not None
            else None,
        },
        "cache": cache_stats(),
    }
