"""Phase 8 Advanced RAG & Multi-Format Intelligence API router."""

from __future__ import annotations

import asyncio
import hashlib
import re
from pathlib import Path
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field, StringConstraints

from ...core.database import db
from ...core.security import CurrentUser
from ...services import vector_store
from ...services.chunker import split
from ...services.embeddings import embed
from ...services.format_parser import (
    ALLOWED_FORMATS,
    MAX_URL_BYTES,
    NON_PDF_FORMATS,
    URL_TIMEOUT_SECONDS,
    ocr_languages,
)
from ...services.format_parser import dispatch_isolated as dispatch_format
from ...services.format_parser import fetch_safe_html as _fetch_safe_html
from ...services.format_parser import parse_html_isolated as parse_url_html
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
from ...services.tools import extract
from ...services.usage_service import check, meter, usage
from .documents import capacity
from .productivity import classify_document

router = APIRouter(prefix="/intelligence", tags=["intelligence"])

_UNSAFE_FILENAME_RE = re.compile(r"[^\w.\- ]+")


def _clean_filename(raw: str, fallback: str = "imported.txt") -> str:
    base = Path((raw or "").replace("\\", "/")).name.strip()
    base = _UNSAFE_FILENAME_RE.sub("_", base).strip(" ._")
    if not base:
        return fallback
    suffix = Path(base).suffix
    if len(base) > 160 and 1 < len(suffix) < 16:
        return base[:160-len(suffix)] + suffix
    return base[:160]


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


async def _prepare_index(pages: list[dict]) -> tuple[list, list]:
    # Reject excessive inputs before doing CPU work. No connection is held during inference.
    if any("\x00" in p["content"] for p in pages):
        raise HTTPException(422, "Document contains invalid text.")
    if sum(len(p["content"]) for p in pages) > 1_200_000:
        raise HTTPException(413, "Extracted text exceeds the indexing limit. Split the document.")
    parts = [(p["page_number"], chunk) for p in pages for chunk in split(p["content"])]
    if not parts:
        raise HTTPException(422, "No readable text was found.")
    # Repeated headers and copied slides need a single embedding, but keep
    # every original page/position when saving so citations remain precise.
    unique = list(dict.fromkeys(text for _, text in parts))
    vectors = []
    try:
        for start in range(0, len(unique), 24):
            batch = unique[start:start+24]
            vectors.extend(await asyncio.to_thread(embed, batch))
    except (RuntimeError, ValueError, OSError, ImportError) as exc:
        raise HTTPException(503, "Indexing unavailable. Retry this import later.") from exc
    by_text = dict(zip(unique, vectors, strict=True))
    return parts, [by_text[text] for _, text in parts]


async def _existing(s, uid, digest, source_format):
    row = await s.one(
        """SELECT id,filename,source_format,page_count,status,size_bytes
           FROM documents WHERE user_id=:uid AND checksum=:digest AND source_format=:fmt
           AND status='ready' AND deleted_at IS NULL
           ORDER BY created_at DESC LIMIT 1""",
        uid=uid, digest=digest, fmt=source_format,
    )
    return {**row, "duplicate": True} if row else None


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
    # Preserve original slide/sheet numbers when empty slides were skipped.
    page_count = max((p["page_number"] for p in pages), default=0)
    if not page_count:
        raise HTTPException(422, "No readable text was found.")
    size = len(raw_bytes)
    async with db(uid) as s:
        plan = await usage(s, uid)
        if existing := await _existing(s, uid, digest, source_format):
            return existing
        check(plan, page_count, size)
        await capacity(s, uid, plan, size)
    parts, vectors = await _prepare_index(pages)
    content = [""] * page_count
    for p in pages:
        content[p["page_number"] - 1] = p["content"]
    # Recheck under the account lock and publish pages, chunks, and usage atomically.
    async with db(uid) as s:
        plan = await usage(s, uid)
        if existing := await _existing(s, uid, digest, source_format):
            return existing
        check(plan, page_count, size)
        await capacity(s, uid, plan, size)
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
        await vector_store.save(s, uid, did, content, parts, vectors)
    invalidate_user(uid)
    return {
        "id": did,
        "filename": filename,
        "source_format": source_format,
        "page_count": page_count,
        "status": "ready",
        "size_bytes": len(raw_bytes),
        "chunk_count": len(parts),
        "duplicate": False,
    }


@router.get("/pages/{did}/{page}")
async def imported_page(did: UUID, page: int, u: CurrentUser) -> dict:
    uid = u["id"]
    async with db(uid) as s:
        result = await s.one(
            """SELECT p.page_number,p.content,d.source_format,d.page_count
            FROM document_pages p JOIN documents d ON p.document_id=d.id AND p.user_id=d.user_id
            WHERE d.id=:did AND d.user_id=:uid AND d.deleted_at IS NULL
            AND d.status='ready' AND p.page_number=:page""",
            did=did, uid=uid, page=page,
        )
    if not result:
        raise HTTPException(404, "Page unavailable.")
    return result


@router.post("/reindex/{did}")
async def reindex_import(did: UUID, u: CurrentUser) -> dict:
    """Repair imports stored by the old page-only importer without double metering."""
    uid = u["id"]
    await limit("format-import", str(uid), 15)
    eligible = """id=:did AND user_id=:uid AND status='ready' AND deleted_at IS NULL
        AND source_format <> 'pdf' AND NOT EXISTS (
          SELECT 1 FROM chunks WHERE document_id=:did AND user_id=:uid)"""
    async with db(uid) as s:
        if not await s.one("SELECT id FROM documents WHERE " + eligible, uid=uid, did=did):
            raise HTTPException(404, "No unindexed import available.")
        document, pages = await _load_doc_pages(s, uid, did, max_chars=1_200_001)
    parts, vectors = await _prepare_index(pages)
    async with db(uid) as s:
        if not await s.one(
            "UPDATE documents SET content_version=content_version+1 WHERE " + eligible
            + " AND content_version=:version RETURNING id",
            did=did, uid=uid, version=document["content_version"],
        ):
            raise HTTPException(409, "Document changed. Refresh the library.")
        await vector_store.save(s, uid, did, [], parts, vectors)
    invalidate_user(uid)
    return {"id": did, "status": "ready"}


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
        "ocr_languages": ocr_languages(),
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
async def import_format(file: UploadFile, u: CurrentUser, ocr_language: str = Form("eng")) -> dict:
    uid = u["id"]
    await limit("format-import", str(uid), 15)
    if not file.filename or not Path(file.filename).suffix:
        raise HTTPException(415, "A supported file extension is required.")
    filename = _clean_filename(file.filename)
    ext = Path(filename).suffix.lower().lstrip(".")
    if ext not in NON_PDF_FORMATS:
        raise HTTPException(
            415,
            f"Unsupported format '.{ext}'. Supported: {', '.join(NON_PDF_FORMATS)}.",
        )
    async with db(uid) as s:
        plan = await usage(s, uid)
        max_bytes = int(plan["max_mb"]) * 1024**2
        if file.size and file.size > max_bytes:
            raise HTTPException(402, "File exceeds the plan's size limit.")
    data = await file.read(max_bytes + 1)
    if not data:
        raise HTTPException(422, "Uploaded file is empty.")
    if len(data) > max_bytes:
        raise HTTPException(402, "File exceeds the plan's size limit.")
    if ext not in {"jpg", "jpeg", "png"}:
        async with db(uid) as s:
            if existing := await _existing(s, uid, hashlib.sha256(data).hexdigest(), ext):
                return existing
    try:
        src_fmt, pages = await asyncio.to_thread(dispatch_format, filename, data, ocr_language)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    return await _store_ready_document(uid, filename, data, src_fmt, pages)


@router.post("/import-url", status_code=201)
async def import_url(body: ImportUrlRequest, u: CurrentUser) -> dict:
    uid = u["id"]
    await limit("url-import", str(uid), 10)
    try:
        normalized_url, html_text = await asyncio.to_thread(_fetch_safe_html, body.url)
        pages = await asyncio.to_thread(parse_url_html, html_text)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None

    title_base = (body.title or "").strip() or normalized_url.split("//", 1)[-1].split("/", 1)[0]
    filename = _clean_filename(f"{title_base}.html", fallback="imported_page.html")
    raw_bytes = html_text.encode("utf-8", errors="replace")
    return await _store_ready_document(uid, filename, raw_bytes, "url", pages)


class ExtractedField(BaseModel):
    field: str = Field(min_length=1, max_length=120000)
    value: str = Field(min_length=1, max_length=120000)
    page_number: int = Field(ge=1)


@router.post("/entities")
async def get_entities(body: DocumentIdRequest, u: CurrentUser) -> dict:
    uid = u["id"]
    async with db(uid) as s:
        doc, pages = await _load_doc_pages(s, uid, body.document_id)
    entities = await asyncio.to_thread(extract_entities, pages)
    rows, partial = await asyncio.to_thread(extract, pages, fields_only=True)
    fields = [ExtractedField(field=r["field"], value=r["value"], page_number=r["page"])
              for r in rows if r["field"] and r["value"]]
    return {
        "document_id": str(doc["id"]),
        "filename": doc["filename"],
        "source_format": doc["source_format"],
        "fields": fields,
        "truncated": partial or pages[-1]["page_number"] < doc["page_count"],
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
                    "source_format": doc["source_format"],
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
    if (left_pages[-1]["page_number"] < left_doc["page_count"] or
            right_pages[-1]["page_number"] < right_doc["page_count"]):
        raise HTTPException(422, "Split large documents into smaller files for a complete version comparison.")
    diff = await asyncio.to_thread(version_diff, left_pages, right_pages)
    return {
        "left": {"document_id": str(left_doc["id"]), "filename": left_doc["filename"], "source_format": left_doc["source_format"]},
        "right": {"document_id": str(right_doc["id"]), "filename": right_doc["filename"], "source_format": right_doc["source_format"]},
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
                    "source_format": doc["source_format"],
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
                    "source_format": doc["source_format"],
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
    # Personal feedback is scoped identically for administrators in user mode.
    async with db(uid) as s:
        stats = await s.one(
            """SELECT count(*) FILTER (WHERE feedback='up')::int AS up,
                      count(*) FILTER (WHERE feedback='down')::int AS down,
                      percentile_cont(0.5) WITHIN GROUP (ORDER BY latency_ms) AS p50_ms,
                      percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms) AS p95_ms
               FROM messages WHERE user_id=:uid AND role='assistant'""", uid=uid,
        )
        trend = await s.rows(
            """WITH days AS (
                   SELECT (now() AT TIME ZONE 'UTC')::date - i AS day
                   FROM generate_series(0,6) AS i
               )
               SELECT day AS date,
                      count(*) FILTER (WHERE m.feedback='up') AS up,
                      count(*) FILTER (WHERE m.feedback='down') AS down
               FROM days LEFT JOIN messages m ON m.user_id=:uid AND m.role='assistant'
                 AND m.created_at >= day::timestamp AT TIME ZONE 'UTC'
                 AND m.created_at < (day+1)::timestamp AT TIME ZONE 'UTC'
               GROUP BY day ORDER BY day""", uid=uid,
        )
        models = await s.rows(
            """SELECT model,count(*) AS responses,
                      count(*) FILTER (WHERE feedback='up') AS helpful,
                      count(*) FILTER (WHERE feedback='down') AS unhelpful,
                      percentile_cont(0.50) WITHIN GROUP (ORDER BY latency_ms) AS median_ms
               FROM messages WHERE user_id=:uid AND role='assistant' AND model IS NOT NULL
               GROUP BY model ORDER BY responses DESC,model LIMIT 10""", uid=uid,
        )
        resources = await s.one(
            """WITH library AS (
                   SELECT id,page_count,size_bytes FROM documents
                   WHERE user_id=:uid AND deleted_at IS NULL AND status='ready'
               )
               SELECT count(*) AS documents,coalesce(sum(page_count),0) AS pages,
                      coalesce(sum(size_bytes),0)::bigint AS source_bytes,
                      (SELECT count(*) FROM chunks c JOIN library d ON d.id=c.document_id
                       WHERE c.user_id=:uid) AS chunks FROM library""", uid=uid,
        )
    model_notes = []
    for row in models:
        latency = f"{row['median_ms']:.0f} ms median" if row["median_ms"] is not None else "latency unavailable"
        model_notes.append(
            f"{row['model']} ({row['responses']} answers, {latency}, "
            f"{row['helpful']} helpful, {row['unhelpful']} unhelpful)"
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
            "scope": "user",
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
        "feedback_trend": trend,
        "resources": resources,
        # Same six PDFs and model in both runs. See benchmark/results/report.md.
        "comparison": [
            {"pipeline": "Phase A (64ffb45)", "hit_at_1": "83.3%", "citation_accuracy": "32.3%", "not_found_accuracy": "16.7%"},
            {"pipeline": "Phase B (30136f9)", "hit_at_1": "97.2%", "citation_accuracy": "89.5%", "not_found_accuracy": "75.0%"},
        ],
        "models": models,
        "model_note": "Historical pipeline comparison on 48 questions with local extractive answers. "
                      + ("Your answer history by model. " + " · ".join(model_notes)
                         if model_notes else "No model history yet."),
        **({"cache": cache_stats()} if u.get("role") == "admin" else {}),
    }
