"""Phase 7 Student & Examination Mode API router (zero paid AI calls)."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field, StringConstraints

from ...core.database import db
from ...core.security import CurrentUser
from ...services.limits import limit
from ...services.study_engine import (
    analyze_pyq,
    build_schedule,
    build_study_material,
    compute_achievements,
    generate_exam,
    map_syllabus,
    score_exam,
    sm2_next,
)
from ...services.tools import extract
from ...services.tools import study as tool_study

router = APIRouter(prefix="/study", tags=["study"])

MaterialKind = Literal[
    "notes",
    "concepts",
    "definitions",
    "formulas",
    "mindmap",
    "revision",
    "beginner",
    "advanced",
    "marks",
]
AllMaterialKind = Literal[
    "notes",
    "concepts",
    "definitions",
    "formulas",
    "mindmap",
    "revision",
    "beginner",
    "advanced",
    "marks",
    "syllabus_map",
    "pyq_analysis",
]
ExamMode = Literal["mock", "mcq", "short", "descriptive", "viva"]
Difficulty = Literal["easy", "medium", "hard"]


async def _load_doc_pages(
    s, uid: UUID, did: UUID, *, max_chars: int = 240000
) -> tuple[dict, list[dict]]:
    doc = await s.one(
        """SELECT id, filename, page_count, status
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


async def _bump_streak(s, uid: UUID) -> None:
    await s.rows(
        """INSERT INTO study_streaks(user_id,last_day,days)
        VALUES(:uid,:today,1)
        ON CONFLICT (user_id) DO UPDATE SET
            days=CASE WHEN study_streaks.last_day=excluded.last_day-1
                      THEN study_streaks.days+1 ELSE 1 END,
            last_day=excluded.last_day
        WHERE study_streaks.last_day < excluded.last_day""",
        uid=uid, today=datetime.now(UTC).date(),
    )


class GenerateRequest(BaseModel):
    document_id: UUID
    kind: MaterialKind
    marks: Literal[2, 5, 8, 10] = 5
    topic: str | None = Field(default=None, max_length=120)
    save: bool = True


class SyllabusMapRequest(BaseModel):
    syllabus_document_id: UUID
    reference_document_ids: list[UUID] = Field(min_length=1, max_length=10)


class PyqAnalyzeRequest(BaseModel):
    paper_document_ids: list[UUID] = Field(min_length=1, max_length=10)


class ExamGenerateRequest(BaseModel):
    document_id: UUID
    mode: ExamMode = "mcq"
    difficulty: Difficulty = "medium"
    count: int = Field(default=10, ge=1, le=30)
    time_limit_minutes: int | None = Field(default=None, ge=1, le=240)


class ExamSubmitRequest(BaseModel):
    exam_id: UUID | None = None
    # Earlier clients echo generated questions. Use only their session identifier.
    questions: list[dict] = Field(default_factory=list, max_length=30)
    answers: dict[str, Annotated[str, StringConstraints(max_length=5000)]] = Field(
        default_factory=dict, max_length=30
    )


class FlashcardsGenerateRequest(BaseModel):
    document_id: UUID
    count: int = Field(default=20, ge=1, le=30)


class FlashcardReviewRequest(BaseModel):
    rating: int = Field(ge=1, le=5)


def _topics(values: list[str]) -> list[str]:
    unique = {}
    for item in values:
        label = item.strip()[:120]
        if label:
            unique.setdefault(label.casefold(), label)
    return list(unique.values())


def _current_plan(plan: dict) -> dict:
    last = plan.get("last_studied_on")
    if not last or last < datetime.now(UTC).date() - timedelta(days=1):
        return {**plan, "streak_days": 0}
    return plan


class PlanCreateRequest(BaseModel):
    subject: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
    ]
    exam_date: date | None = None
    daily_goal_minutes: int = Field(default=45, ge=10, le=600)
    topics: list[str] = Field(default_factory=list, max_length=60)


class PlanUpdateRequest(BaseModel):
    subject: (
        Annotated[
            str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
        ]
        | None
    ) = None
    exam_date: date | None = None
    daily_goal_minutes: int | None = Field(default=None, ge=10, le=600)
    topics: list[str] | None = Field(default=None, max_length=60)
    completed_topics: list[str] | None = Field(default=None, max_length=100)


_CARD_VISIBLE = """EXISTS (SELECT FROM documents d WHERE d.id=flashcards.document_id
                  AND d.user_id=:uid AND d.deleted_at IS NULL AND d.status='ready')"""


@router.get("/overview")
async def study_overview(u: CurrentUser) -> dict:
    uid = u["id"]
    async with db(uid) as s:
        counts = await s.one(
            f"""SELECT
                (SELECT count(*) FROM flashcards WHERE user_id=:uid AND {_CARD_VISIBLE} AND due_at <= now())::int AS due_cards,
                (SELECT count(*) FROM flashcards WHERE user_id=:uid AND {_CARD_VISIBLE})::int AS flashcards_count,
                (SELECT coalesce(avg(CASE WHEN total > 0 THEN (score / total) * 100 ELSE 0 END), 0)
                    FROM exam_attempts WHERE user_id=:uid)::float AS avg_exam_score,
                (SELECT coalesce(max(CASE WHEN total > 0 THEN (score / total) * 100 ELSE 0 END), 0)
                    FROM exam_attempts WHERE user_id=:uid AND mode='mock')::float AS best_mock_pct,
                (SELECT count(*) FROM exam_attempts WHERE user_id=:uid)::int AS exams_count,
                (SELECT count(*) FROM study_materials WHERE user_id=:uid AND kind='syllabus_map')::int AS syllabus_maps_count,
                (SELECT count(*) FROM study_materials WHERE user_id=:uid AND kind='pyq_analysis')::int AS pyq_analyses_count,
                coalesce((SELECT days FROM study_streaks WHERE user_id=:uid AND
                    last_day >= (now() AT TIME ZONE 'UTC')::date-1),
                    (SELECT max(streak_days) FROM study_plans WHERE user_id=:uid AND
                    last_studied_on >= (now() AT TIME ZONE 'UTC')::date-1),0)::int AS streak_days""",
            uid=uid,
        )
        attempts = await s.rows(
            """SELECT weak_topics FROM exam_attempts
            WHERE user_id=:uid ORDER BY created_at DESC LIMIT 10""",
            uid=uid,
        )
        plans = await s.rows(
            """SELECT id, subject, exam_date, daily_goal_minutes, topics,
                completed_topics, streak_days, last_studied_on, created_at
            FROM study_plans
            WHERE user_id=:uid
            ORDER BY exam_date ASC NULLS LAST, created_at DESC
            LIMIT 10""",
            uid=uid,
        )
        recent_materials = await s.rows(
            """SELECT id, document_id, kind, title, created_at
            FROM study_materials
            WHERE user_id=:uid
            ORDER BY created_at DESC
            LIMIT 8""",
            uid=uid,
        )

    weak_counter: dict[str, int] = {}
    for row in attempts:
        for topic in row.get("weak_topics") or []:
            weak_counter[topic] = weak_counter.get(topic, 0) + 1
    weak_topics = [
        t for t, _ in sorted(weak_counter.items(), key=lambda kv: kv[1], reverse=True)
    ][:6]

    enriched_plans = []
    for p in plans:
        schedule = build_schedule(
            p.get("topics") or [],
            p.get("exam_date"),
            p.get("daily_goal_minutes") or 45,
            completed_topics=p.get("completed_topics") or [],
        )
        enriched_plans.append({**_current_plan(p), "schedule": schedule})

    due_cards = int((counts or {}).get("due_cards") or 0)
    exams_count = int((counts or {}).get("exams_count") or 0)
    if due_cards > 0:
        recommended = {
            "action": "review_flashcards",
            "label": f"Review {due_cards} due flashcard{'s' if due_cards != 1 else ''}",
            "reason": "Keep your SM-2 spaced repetition streak on track.",
        }
    elif weak_topics:
        recommended = {
            "action": "practice_weak_topic",
            "label": f"Revise weak topic: {weak_topics[0]}",
            "reason": "Flagged in your recent exam attempts.",
        }
    elif exams_count == 0:
        recommended = {
            "action": "take_mock_exam",
            "label": "Take your first grounded mock exam",
            "reason": "Identify high-impact gaps from your uploaded PDFs.",
        }
    else:
        recommended = {
            "action": "generate_notes",
            "label": "Generate revision notes or a mind map",
            "reason": "Build quick-revision material for upcoming exams.",
        }

    achievements = compute_achievements(counts or {})
    return {
        "due_cards": due_cards,
        "flashcards_count": int((counts or {}).get("flashcards_count") or 0),
        "avg_exam_score": round(float((counts or {}).get("avg_exam_score") or 0.0), 1),
        "exams_count": exams_count,
        "weak_topics": weak_topics,
        "active_plans": enriched_plans,
        "streak_days": int((counts or {}).get("streak_days") or 0),
        "achievements": achievements,
        "recommended_next": recommended,
        "recent_materials": recent_materials,
    }


@router.post("/generate")
async def generate_material(body: GenerateRequest, u: CurrentUser) -> dict:
    uid = u["id"]
    await limit("study-generate", str(uid), 30)
    async with db(uid) as s:
        doc, pages = await _load_doc_pages(s, uid, body.document_id)
        content = await asyncio.to_thread(
            build_study_material,
            pages,
            doc["filename"],
            body.kind,
            body.marks,
            body.topic,
        )
        label = body.kind.replace("_", " ").title()
        title = f"{doc['filename']} — {label}"
        if body.kind == "marks":
            title += f" ({body.marks}M)"
        if body.topic and body.topic.strip():
            title += f": {body.topic.strip()[:40]}"
        saved = None
        if body.save:
            saved = await s.one(
                """INSERT INTO study_materials(user_id, document_id, kind, title, content)
                VALUES(:uid, :did, :kind, :title, CAST(:content AS jsonb))
                RETURNING id, document_id, kind, title, content, created_at""",
                uid=uid,
                did=body.document_id,
                kind=body.kind,
                title=title[:180],
                content=json.dumps(content),
            )
    if saved:
        return saved
    return {
        "id": None,
        "document_id": str(body.document_id),
        "kind": body.kind,
        "title": title[:180],
        "content": content,
        "created_at": None,
    }


@router.get("/materials")
async def list_materials(
    u: CurrentUser,
    document_id: UUID | None = None,
    kind: AllMaterialKind | None = None,
) -> list[dict]:
    uid = u["id"]
    clauses = ["user_id=:uid"]
    params: dict = {"uid": uid}
    if document_id is not None:
        clauses.append("document_id=:did")
        params["did"] = document_id
    if kind is not None:
        clauses.append("kind=:kind")
        params["kind"] = kind
    where = " AND ".join(clauses)
    async with db(uid) as s:
        return await s.rows(
            f"""SELECT id, document_id, kind, title, content, created_at
            FROM study_materials
            WHERE {where}
            ORDER BY created_at DESC
            LIMIT 100""",
            **params,
        )


@router.delete("/materials/{material_id}")
async def delete_material(material_id: UUID, u: CurrentUser) -> dict:
    async with db(u["id"]) as s:
        deleted = await s.one(
            "DELETE FROM study_materials WHERE id=:mid AND user_id=:uid RETURNING id",
            mid=material_id,
            uid=u["id"],
        )
        if not deleted:
            raise HTTPException(404, "Study material unavailable.")
    return {"ok": True}


@router.post("/syllabus-map")
async def create_syllabus_map(body: SyllabusMapRequest, u: CurrentUser) -> dict:
    uid = u["id"]
    if body.syllabus_document_id in body.reference_document_ids:
        raise HTTPException(422, "Choose reference documents other than the syllabus.")
    await limit("study-syllabus", str(uid), 15)
    async with db(uid) as s:
        syl_doc, syl_pages = await _load_doc_pages(s, uid, body.syllabus_document_id)
        refs = []
        for ref_id in dict.fromkeys(body.reference_document_ids):
            ref_doc, ref_pages = await _load_doc_pages(s, uid, ref_id, max_chars=160000)
            refs.append(
                {
                    "document_id": str(ref_doc["id"]),
                    "filename": ref_doc["filename"],
                    "pages": ref_pages,
                }
            )
        content = await asyncio.to_thread(map_syllabus, syl_pages, refs)
        title = f"{syl_doc['filename']} — Syllabus Map"
        return await s.one(
            """INSERT INTO study_materials(user_id, document_id, kind, title, content)
            VALUES(:uid, :did, 'syllabus_map', :title, CAST(:content AS jsonb))
            RETURNING id, document_id, kind, title, content, created_at""",
            uid=uid,
            did=body.syllabus_document_id,
            title=title[:180],
            content=json.dumps(content),
        )


@router.post("/pyq-analyze")
async def create_pyq_analysis(body: PyqAnalyzeRequest, u: CurrentUser) -> dict:
    uid = u["id"]
    await limit("study-pyq", str(uid), 15)
    unique_ids = list(dict.fromkeys(body.paper_document_ids))
    async with db(uid) as s:
        papers = []
        for pid in unique_ids:
            doc, pages = await _load_doc_pages(s, uid, pid, max_chars=160000)
            papers.append(
                {
                    "document_id": str(doc["id"]),
                    "filename": doc["filename"],
                    "pages": pages,
                }
            )
        content = await asyncio.to_thread(analyze_pyq, papers)
        title = (
            f"{papers[0]['filename']} — PYQ Analysis"
            if len(papers) == 1
            else f"PYQ Analysis ({len(papers)} papers)"
        )
        return await s.one(
            """INSERT INTO study_materials(user_id, document_id, kind, title, content)
            VALUES(:uid, :did, 'pyq_analysis', :title, CAST(:content AS jsonb))
            RETURNING id, document_id, kind, title, content, created_at""",
            uid=uid,
            did=unique_ids[0],
            title=title[:180],
            content=json.dumps(content),
        )


@router.post("/exams/generate")
async def generate_exam_route(body: ExamGenerateRequest, u: CurrentUser) -> dict:
    uid = u["id"]
    await limit("study-exam", str(uid), 20)
    async with db(uid) as s:
        doc, pages = await _load_doc_pages(s, uid, body.document_id)
        exam = await asyncio.to_thread(
            generate_exam,
            pages,
            doc["filename"],
            body.mode,
            body.difficulty,
            body.count,
        )
        if not exam["questions"]:
            raise HTTPException(422, "Not enough source material for this exam. Try another question type or document.")
        # Retain at most ten active sessions per learner, including this one.
        await s.one("SELECT id FROM users WHERE id=:uid FOR UPDATE", uid=uid)
        await s.rows(
            """DELETE FROM study_exams WHERE user_id=:uid AND
               (started_at + (limit_seconds+30)*interval '1 second' < now()
                OR id IN (SELECT id FROM study_exams WHERE user_id=:uid
                          ORDER BY started_at DESC OFFSET 9))""", uid=uid,
        )
        session = await s.one(
            """INSERT INTO study_exams(user_id,document_id,title,mode,questions,limit_seconds)
               VALUES (:uid,:did,:title,:mode,CAST(:questions AS jsonb),:seconds)
               RETURNING id""",
            uid=uid, did=body.document_id, title=exam["title"][:160], mode=body.mode,
            questions=json.dumps(exam["questions"]), seconds=(body.time_limit_minutes or 1440)*60,
        )
    public_fields = ("id", "type", "prompt", "choices", "difficulty", "topic", "page_number")
    return {
        **exam, "title": exam["title"][:160],
        "exam_id": session["id"], "document_id": str(body.document_id),
        "time_limit_minutes": body.time_limit_minutes,
        "questions": [
            {**{k: q[k] for k in public_fields if k in q}, "exam_id": session["id"]}
            for q in exam["questions"]
        ],
    }


@router.post("/exams/submit")
async def submit_exam(body: ExamSubmitRequest, u: CurrentUser) -> dict:
    uid = u["id"]
    exam_id = body.exam_id
    if not exam_id:
        try:
            exam_id = UUID(str(body.questions[0]["exam_id"]))
        except (KeyError, ValueError, IndexError):
            raise HTTPException(422, "Start a new exam to submit answers.") from None
    async with db(uid) as s:
        # Consume once in the same transaction as the attempt. Errors roll back.
        exam = await s.one(
            """DELETE FROM study_exams e WHERE e.id=:eid AND e.user_id=:uid
               AND EXISTS (SELECT FROM documents d WHERE d.id=e.document_id
                 AND d.user_id=:uid AND d.status='ready' AND d.deleted_at IS NULL)
               RETURNING document_id, mode, title, questions, limit_seconds,
                  floor(extract(epoch FROM (now()-started_at)))::int AS elapsed""",
            eid=exam_id, uid=uid,
        )
        if not exam:
            raise HTTPException(404, "Exam unavailable or already submitted.")
        if exam["elapsed"] > exam["limit_seconds"] + 30:
            raise HTTPException(410, "This exam has expired. Start a new exam.")
        if body.answers.keys() - {q["id"] for q in exam["questions"]}:
            raise HTTPException(422, "Answers must match this exam.")
        graded = await asyncio.to_thread(score_exam, exam["questions"], body.answers)
        attempt = await s.one(
            """INSERT INTO exam_attempts(
                user_id, document_id, mode, title, questions, answers,
                score, total, duration_seconds, weak_topics
            )
            VALUES(
                :uid, :did, :mode, :title,
                CAST(:questions AS jsonb), CAST(:answers AS jsonb),
                :score, :total, :duration, :weak_topics
            )
            RETURNING id, document_id, mode, title, score, total,
                duration_seconds, weak_topics, created_at""",
            uid=uid,
            did=exam["document_id"],
            mode=exam["mode"],
            title=exam["title"],
            questions=json.dumps(exam["questions"]),
            answers=json.dumps(body.answers),
            score=graded["score"],
            total=graded["total"],
            duration=max(0, min(exam["elapsed"], exam["limit_seconds"])),
            weak_topics=graded["weak_topics"],
        )
        await _bump_streak(s, uid)
    return {**attempt, **graded}


@router.get("/exams/attempts")
async def list_exam_attempts(u: CurrentUser) -> list[dict]:
    async with db(u["id"]) as s:
        return await s.rows(
            """SELECT id, document_id, mode, title, score, total,
                duration_seconds, weak_topics, created_at
            FROM exam_attempts
            WHERE user_id=:uid
            ORDER BY created_at DESC
            LIMIT 50""",
            uid=u["id"],
        )


@router.post("/flashcards/generate")
async def generate_flashcards(body: FlashcardsGenerateRequest, u: CurrentUser) -> dict:
    uid = u["id"]
    await limit("study-flashcards", str(uid), 15)
    async with db(uid) as s:
        doc, pages = await _load_doc_pages(s, uid, body.document_id)
        rows, _ = await asyncio.to_thread(extract, pages)
        cards = await asyncio.to_thread(tool_study, rows, limit=30)
        if not cards:
            return {"document_id": str(doc["id"]), "created": 0, "cards": []}
        # Serialize repeated generation so it never resets an existing review.
        await s.one("SELECT id FROM documents WHERE user_id=:uid AND id=:did FOR UPDATE",
                    uid=uid, did=body.document_id)
        existing = {row["prompt"] for row in await s.rows(
            "SELECT prompt FROM flashcards WHERE document_id=:did AND user_id=:uid",
            uid=uid, did=body.document_id,
        )}
        created_cards = []
        for card in cards:
            prompt = str(card["prompt"])[:500]
            if prompt in existing:
                continue
            if len(created_cards) >= body.count:
                break
            existing.add(prompt)
            inserted = await s.one(
                """INSERT INTO flashcards(
                    user_id, document_id, prompt, answer, evidence, page_number
                )
                VALUES(:uid, :did, :prompt, :answer, :evidence, :page)
                RETURNING id, document_id, prompt, answer, evidence, page_number,
                    ease, interval_days, repetitions, due_at, created_at""",
                uid=uid,
                did=body.document_id,
                prompt=prompt,
                answer=str(card["answer"])[:500],
                evidence=str(card.get("evidence") or "")[:600],
                page=max(1, int(card.get("page") or 1)),
            )
            created_cards.append(inserted)
    return {
        "document_id": str(body.document_id),
        "created": len(created_cards),
        "cards": created_cards,
    }


@router.get("/flashcards")
async def list_flashcards(
    u: CurrentUser,
    due_only: bool = Query(False),
    document_id: UUID | None = None,
) -> list[dict]:
    uid = u["id"]
    clauses = ["user_id=:uid", _CARD_VISIBLE]
    params: dict = {"uid": uid}
    if due_only:
        clauses.append("due_at <= now()")
    if document_id is not None:
        clauses.append("document_id=:did")
        params["did"] = document_id
    where = " AND ".join(clauses)
    async with db(uid) as s:
        return await s.rows(
            f"""SELECT id, document_id, prompt, answer, evidence, page_number,
                ease, interval_days, repetitions, due_at, created_at
            FROM flashcards
            WHERE {where}
            ORDER BY due_at ASC, created_at DESC
            LIMIT 100""",
            **params,
        )


@router.post("/flashcards/{card_id}/review")
async def review_flashcard(
    card_id: UUID, body: FlashcardReviewRequest, u: CurrentUser
) -> dict:
    uid = u["id"]
    async with db(uid) as s:
        card = await s.one(
            f"""SELECT id, ease, interval_days, repetitions
            FROM flashcards
            WHERE id=:cid AND user_id=:uid AND {_CARD_VISIBLE} FOR UPDATE""",
            cid=card_id,
            uid=uid,
        )
        if not card:
            raise HTTPException(404, "Flashcard unavailable.")
        nxt = sm2_next(
            float(card["ease"]),
            int(card["interval_days"]),
            int(card["repetitions"]),
            body.rating,
        )
        updated = await s.one(
            """UPDATE flashcards
            SET ease=:ease, interval_days=:interval_days,
                repetitions=:repetitions, due_at=:due_at
            WHERE id=:cid AND user_id=:uid
            RETURNING id, document_id, prompt, answer, evidence, page_number,
                ease, interval_days, repetitions, due_at, created_at""",
            cid=card_id,
            uid=uid,
            ease=nxt["ease"],
            interval_days=nxt["interval_days"],
            repetitions=nxt["repetitions"],
            due_at=nxt["due_at"],
        )
        await _bump_streak(s, uid)
    return updated


@router.get("/plans")
async def list_plans(u: CurrentUser) -> list[dict]:
    async with db(u["id"]) as s:
        plans = await s.rows(
            """SELECT id, subject, exam_date, daily_goal_minutes, topics,
                completed_topics, streak_days, last_studied_on, created_at
            FROM study_plans
            WHERE user_id=:uid
            ORDER BY exam_date ASC NULLS LAST, created_at DESC""",
            uid=u["id"],
        )
    return [
        {
            **_current_plan(p),
            "schedule": build_schedule(
                p.get("topics") or [],
                p.get("exam_date"),
                p.get("daily_goal_minutes") or 45,
                completed_topics=p.get("completed_topics") or [],
            ),
        }
        for p in plans
    ]


@router.post("/plans", status_code=201)
async def create_plan(body: PlanCreateRequest, u: CurrentUser) -> dict:
    clean_topics = _topics(body.topics)
    async with db(u["id"]) as s:
        plan = await s.one(
            """INSERT INTO study_plans(user_id, subject, exam_date, daily_goal_minutes, topics)
            VALUES(:uid, :subject, :exam_date, :goal, CAST(:topics AS jsonb))
            RETURNING id, subject, exam_date, daily_goal_minutes, topics,
                completed_topics, streak_days, last_studied_on, created_at""",
            uid=u["id"],
            subject=body.subject,
            exam_date=body.exam_date,
            goal=body.daily_goal_minutes,
            topics=json.dumps(clean_topics),
        )
    return {
        **plan,
        "schedule": build_schedule(
            clean_topics, body.exam_date, body.daily_goal_minutes
        ),
    }


@router.patch("/plans/{plan_id}")
async def update_plan(
    plan_id: UUID, body: PlanUpdateRequest, u: CurrentUser
) -> dict:
    fields = body.model_fields_set
    if not fields:
        raise HTTPException(422, "No study plan changes provided.")
    updates: list[str] = []
    params: dict = {"pid": plan_id, "uid": u["id"]}
    if "subject" in fields:
        if body.subject is None:
            raise HTTPException(422, "Subject cannot be empty.")
        updates.append("subject=:subject")
        params["subject"] = body.subject
    if "exam_date" in fields:
        updates.append("exam_date=:exam_date")
        params["exam_date"] = body.exam_date
    if "daily_goal_minutes" in fields:
        if body.daily_goal_minutes is None:
            raise HTTPException(422, "Daily goal must be between 10 and 600 minutes.")
        updates.append("daily_goal_minutes=:goal")
        params["goal"] = body.daily_goal_minutes
    async with db(u["id"]) as s:
        if fields & {"topics", "completed_topics"}:
            old = await s.one(
                """SELECT topics,completed_topics FROM study_plans
                   WHERE id=:pid AND user_id=:uid FOR UPDATE""",
                pid=plan_id, uid=u["id"],
            )
            if not old:
                raise HTTPException(404, "Study plan unavailable.")
            topics = _topics((body.topics or []) if "topics" in fields else old["topics"])
            previous = {t.casefold() for t in old["completed_topics"]}
            done = previous
            if "completed_topics" in fields:
                done = {t.casefold() for t in _topics(body.completed_topics or [])}
                if done - {t.casefold() for t in topics}:
                    raise HTTPException(422, "Only listed topics can be marked complete.")
            if "topics" in fields:
                updates.append("topics=CAST(:topics AS jsonb)")
                params["topics"] = json.dumps(topics)
            updates.append("completed_topics=:completed")
            params["completed"] = [t for t in topics if t.casefold() in done]
            if done - previous:
                updates.extend([
                    """streak_days=CASE WHEN last_studied_on=:today THEN streak_days
                       WHEN last_studied_on=CAST(:today AS date)-1 THEN streak_days+1 ELSE 1 END""",
                    "last_studied_on=:today",
                ])
                params["today"] = datetime.now(UTC).date()
                await _bump_streak(s, u["id"])
        plan = await s.one(
            f"UPDATE study_plans SET {', '.join(updates)} WHERE id=:pid AND user_id=:uid "
            "RETURNING id, subject, exam_date, daily_goal_minutes, topics, "
            "completed_topics, streak_days, last_studied_on, created_at",
            **params,
        )
        if not plan:
            raise HTTPException(404, "Study plan unavailable.")
    return {
        **plan,
        "schedule": build_schedule(
            plan.get("topics") or [],
            plan.get("exam_date"),
            plan.get("daily_goal_minutes") or 45,
            completed_topics=plan.get("completed_topics") or [],
        ),
    }


@router.delete("/plans/{plan_id}")
async def delete_plan(plan_id: UUID, u: CurrentUser) -> dict:
    async with db(u["id"]) as s:
        deleted = await s.one(
            "DELETE FROM study_plans WHERE id=:pid AND user_id=:uid RETURNING id",
            pid=plan_id,
            uid=u["id"],
        )
        if not deleted:
            raise HTTPException(404, "Study plan unavailable.")
    return {"ok": True}
