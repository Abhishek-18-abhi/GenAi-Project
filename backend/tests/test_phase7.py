"""Offline unit tests for Phase 7 study engine, router contracts, and migration 019."""

from __future__ import annotations

import ast
import asyncio
from contextlib import asynccontextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from app.api.v1 import study
from app.main import app
from app.services import study_engine, tools
from fastapi import HTTPException

MIGRATION_019 = (
    Path(__file__).parents[1]
    / "alembic"
    / "versions"
    / "019_phase7_study.py"
)

SAMPLE_PAGES = [
    {
        "page_number": 1,
        "content": (
            "UNIT 1: THERMODYNAMICS\n"
            "Entropy: Entropy is a measure of disorder or randomness in a closed system.\n"
            "Enthalpy is defined as the total heat content of a thermodynamic system at constant pressure.\n"
            "First Law: ΔU = Q - W governs energy conservation across thermodynamic processes.\n"
            "Ideal Gas Law: PV = nRT relates pressure, volume, moles, and temperature."
        ),
    },
    {
        "page_number": 2,
        "content": (
            "CHAPTER 2: HEAT ENGINES\n"
            "Carnot Efficiency: η = 1 - (T_cold / T_hot) sets the maximum efficiency bound.\n"
            "Heat Engine: A device that converts thermal energy into mechanical work cyclically.\n"
            "Reversible processes maximize work output and keep total entropy change equal to zero.\n"
            "Thermal efficiency improves by 15% when waste heat recovery is added."
        ),
    },
]


def test_sm2_next_progression_and_reset() -> None:
    now = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)
    r1 = study_engine.sm2_next(2.5, 1, 0, 5, now=now)
    assert r1["repetitions"] == 1
    assert r1["interval_days"] == 1
    assert r1["ease"] == 2.6

    r2 = study_engine.sm2_next(r1["ease"], r1["interval_days"], r1["repetitions"], 4, now=now)
    assert r2["repetitions"] == 2
    assert r2["interval_days"] == 6
    assert r2["ease"] == 2.6

    r3 = study_engine.sm2_next(r2["ease"], r2["interval_days"], r2["repetitions"], 4, now=now)
    assert r3["repetitions"] == 3
    assert r3["interval_days"] == round(6 * 2.6)

    # Low rating resets repetitions and interval to 1 day.
    reset = study_engine.sm2_next(1.35, 12, 4, 1, now=now)
    assert reset["repetitions"] == 0
    assert reset["interval_days"] == 1
    assert reset["ease"] == 1.3  # floor enforced

    for bad in (0, 6, -1):
        with pytest.raises(ValueError):
            study_engine.sm2_next(2.5, 1, 0, bad)


@pytest.mark.parametrize(
    "kind,expected_key",
    [
        ("notes", "sections"),
        ("concepts", "concepts"),
        ("definitions", "definitions"),
        ("formulas", "formulas"),
        ("mindmap", "children"),
        ("revision", "bullets"),
        ("beginner", "points"),
        ("advanced", "points"),
    ],
)
def test_build_study_material_all_kinds(kind: str, expected_key: str) -> None:
    out = study_engine.build_study_material(
        SAMPLE_PAGES, "thermo_notes.pdf", kind
    )
    assert out["kind"] == kind
    assert out["disclaimer"] == study_engine.EXTRACTIVE_DISCLAIMER
    assert expected_key in out
    assert len(out[expected_key]) >= 1


def test_build_study_material_definitions_and_formulas_content() -> None:
    defs = study_engine.build_study_material(
        SAMPLE_PAGES, "thermo.pdf", "definitions"
    )["definitions"]
    terms = {d["term"].lower() for d in defs}
    assert "entropy" in terms or "enthalpy" in terms

    formulas = study_engine.build_study_material(
        SAMPLE_PAGES, "thermo.pdf", "formulas"
    )["formulas"]
    exprs = " ".join(f["expression"] for f in formulas)
    assert "PV = nRT" in exprs or "ΔU = Q - W" in exprs


@pytest.mark.parametrize("marks", [2, 5, 8, 10])
def test_build_study_material_marks_weights(marks: int) -> None:
    out = study_engine.build_study_material(
        SAMPLE_PAGES, "thermo.pdf", "marks", marks=marks, topic="Entropy"
    )
    assert out["marks"] == marks
    assert "extractive" in out["disclaimer"].lower() or "uploaded pdf" in out["disclaimer"].lower()
    assert len(out["sections"]) >= (1 if marks == 2 else 2)
    if marks in (8, 10):
        assert len(out["sections"]) >= 3


def test_build_study_material_invalid_inputs() -> None:
    with pytest.raises(ValueError):
        study_engine.build_study_material(SAMPLE_PAGES, "t.pdf", "unknown")
    with pytest.raises(ValueError):
        study_engine.build_study_material(SAMPLE_PAGES, "t.pdf", "marks", marks=7)


def test_notes_and_mindmap_follow_chapters_across_page_breaks() -> None:
    pages = [
        {"page_number": 6, "content": "Chapter I: Motion\nSpeed = distance / time\nUNIT 2: HEAT\nHeat is energy."},
        {"page_number": 7, "content": "Temperature can be measured in kelvin."},
    ]
    notes = study_engine.build_study_material(pages, "p.pdf", "notes")["sections"]
    assert [s["heading"] for s in notes] == ["Chapter I: Motion", "UNIT 2: HEAT", "UNIT 2: HEAT"]
    assert notes[0]["bullets"] == ["Speed = distance / time"]
    tree = study_engine.build_study_material(pages, "p.pdf", "mindmap", topic="heat")
    assert [node["page"] for node in tree["children"]] == [6, 7]
    assert tree["children"][1]["children"][0]["label"] == pages[1]["content"]


def test_revision_priorities_are_grounded_and_topic_misses_stay_empty() -> None:
    guide = study_engine.build_study_material(SAMPLE_PAGES, "t.pdf", "revision")
    questions = guide["important_questions"]
    assert questions and questions[0]["frequency"] >= 2
    for question in questions:
        assert question["evidence"] in SAMPLE_PAGES[question["page_number"] - 1]["content"]
    for kind, key in (("revision", "bullets"), ("advanced", "points"), ("marks", "sections")):
        empty = study_engine.build_study_material(SAMPLE_PAGES, "t.pdf", kind, topic="Glaciers")
        assert empty[key] == []


def test_syllabus_partial_coverage_and_short_topics() -> None:
    result = study_engine.map_syllabus(
        [{"content": "Unit 1: AI\nTopic 2: Entropy radiation"}],
        [{"pages": [{"page_number": 8, "content": "AI and entropy"}]}],
    )
    assert [row["status"] for row in result["topics"]] == ["covered", "partial"]
    assert result["topics"][1]["matches"][0]["page_number"] == 8
    assert result["summary"]["readiness_pct"] == 75


def test_pyq_counts_short_numbered_questions_with_mark_suffixes() -> None:
    result = study_engine.analyze_pyq([
        {"document_id": "one", "pages": [{"content": "q1 Define entropy. (2 marks)"}]},
        {"document_id": "two", "pages": [{"content": "2. What is entropy? [5]"}]},
    ])
    cluster = result["clusters"][0]
    assert cluster["papers_count"] == cluster["frequency"] == 2
    assert cluster["topic"] == "Entropy"


@pytest.mark.parametrize("difficulty,choice_count", [("easy", 2), ("medium", 3), ("hard", 4)])
def test_mcq_difficulty_and_insufficient_evidence(difficulty, choice_count) -> None:
    rows = ["Alpha: red", "Beta: green", "Gamma: blue", "Delta: orange"]
    pages = [{"page_number": 5, "content": "\n".join(rows)}]
    exam = study_engine.generate_exam(pages, "colors.pdf", difficulty=difficulty)
    assert len(exam["questions"]) == 4
    for question in exam["questions"]:
        assert question["type"] == "mcq"
        assert question["answer"] in question["choices"]
        assert len(set(question["choices"])) == choice_count
    pages[0]["content"] = "Only one potential answer is available."
    assert not study_engine.generate_exam(pages, "single.pdf")["questions"]


def test_open_grading_explains_overlap_and_requires_exact_symbol_answers() -> None:
    questions = [
        {"id": "1", "type": "descriptive", "answer": "entropy pressure temperature heat", "page_number": 9},
        {"id": "2", "type": "short", "answer": "2 + 3 = 5"},
    ]
    result = study_engine.score_exam(questions, {"1": "heat", "2": "unrelated"})
    first, second = result["results"]
    assert first["score"] == 0.45 and first["page_number"] == 9
    assert "1 of 4" in first["explanation"] and "55%" in first["rubric"]
    assert not second["correct"]
    assert study_engine.score_exam(questions, {"2": "2 + 3 = 5"})["results"][1]["correct"]


def test_map_syllabus_classifications() -> None:
    syllabus_pages = [
        {
            "page_number": 1,
            "content": (
                "1. Thermodynamics Entropy Enthalpy\n"
                "2. Carnot Efficiency Heat Engine\n"
                "3. Quantum Chromodynamics Gluons"
            ),
        }
    ]
    ref_docs = [
        {
            "document_id": "doc-1",
            "filename": "thermo_notes.pdf",
            "pages": SAMPLE_PAGES,
        }
    ]
    result = study_engine.map_syllabus(syllabus_pages, ref_docs)
    by_topic = {item["topic"]: item for item in result["topics"]}
    assert by_topic["Thermodynamics Entropy Enthalpy"]["status"] == "covered"
    assert by_topic["Thermodynamics Entropy Enthalpy"]["matches"][0]["filename"] == "thermo_notes.pdf"
    assert by_topic["Carnot Efficiency Heat Engine"]["status"] == "covered"
    assert by_topic["Quantum Chromodynamics Gluons"]["status"] == "missing"
    assert result["summary"]["total"] == 3
    assert result["summary"]["covered"] == 2
    assert result["summary"]["missing"] == 1


def test_analyze_pyq_clusters_and_disclaimer() -> None:
    papers = [
        {
            "document_id": "p2023",
            "filename": "exam_2023.pdf",
            "pages": [
                {
                    "page_number": 1,
                    "content": (
                        "1. Explain the Carnot efficiency theorem and its limitations?\n"
                        "2. Define entropy in closed thermodynamic systems."
                    ),
                }
            ],
        },
        {
            "document_id": "p2024",
            "filename": "exam_2024.pdf",
            "pages": [
                {
                    "page_number": 1,
                    "content": (
                        "Q1. Explain Carnot efficiency theorem and derive its limitations?\n"
                        "Q2. Compare reversible and irreversible heat engine cycles."
                    ),
                }
            ],
        },
    ]
    res = study_engine.analyze_pyq(papers)
    assert (
        res["disclaimer"]
        == "Frequency reflects past papers only and never guarantees future exam questions."
    )
    assert res["total_questions"] == 4
    assert res["papers_analyzed"] == 2
    assert res["clusters"][0]["frequency"] >= 2
    assert res["clusters"][0]["priority"] == "high"


@pytest.mark.parametrize("mode", ["mcq", "short", "descriptive", "viva", "mock"])
def test_generate_and_score_exam(mode: str) -> None:
    exam = study_engine.generate_exam(
        SAMPLE_PAGES, "thermo.pdf", mode=mode, difficulty="medium", count=4
    )
    assert exam["mode"] == mode
    assert len(exam["questions"]) >= 1
    assert exam["title"] == f"thermo — {mode.upper()} Exam"

    answers = {q["id"]: q["answer"] for q in exam["questions"]}
    perfect = study_engine.score_exam(exam["questions"], answers)
    assert perfect["percentage"] == 100.0
    assert perfect["weak_topics"] == []

    wrong = study_engine.score_exam(exam["questions"], {})
    assert wrong["score"] == 0
    assert len(wrong["weak_topics"]) >= 1


def test_build_schedule_and_achievements() -> None:
    today = date(2026, 12, 1)
    exam_day = date(2026, 12, 4)
    schedule = study_engine.build_schedule(
        ["Entropy", "Enthalpy", "Carnot Cycle", "Heat Engines", "Laws"],
        exam_day,
        60,
        completed_topics=["Laws"],
        today=today,
    )
    assert len(schedule) == 4
    scheduled_topics = [t for day in schedule for t in day["topics"]]
    assert "Laws" not in scheduled_topics
    assert set(scheduled_topics) == {"Entropy", "Enthalpy", "Carnot Cycle", "Heat Engines"}
    assert schedule[0]["date"] == "2026-12-01"

    badges = study_engine.compute_achievements(
        {
            "flashcards_count": 10,
            "streak_days": 7,
            "best_mock_pct": 85.0,
            "syllabus_maps_count": 1,
            "pyq_analyses_count": 0,
        }
    )
    earned_map = {b["title"]: b["earned"] for b in badges}
    assert earned_map == {
        "First Deck": True,
        "7-Day Streak": True,
        "Mock Master": True,
        "Syllabus Mapped": True,
        "PYQ Analyst": False,
    }


def test_study_count_limit_preserves_existing_tool_default() -> None:
    content = "\n".join(f"Attribute {n}: value {n}" for n in range(35))
    pages = [{"page_number": 1, "content": content}]
    rows, _ = tools.extract(pages)
    assert len(tools.study(rows)) == 20
    assert len(tools.study(rows, limit=5)) == 5
    assert len(tools.study(rows, limit=100)) == 30
    assert len(study_engine.generate_exam(pages, "t.pdf", count=30)["questions"]) == 30


def test_schedule_ignores_duplicate_topics_and_expired_plans() -> None:
    day = date(2026, 12, 1)
    topics = [" Motion ", "motion", "Heat", "Cells"]
    assert not study_engine.build_schedule(topics, "2026-11-30", today=day)
    assert study_engine.build_schedule(
        topics, day, completed_topics=[" heat "], today=day
    ) == [{"date": day.isoformat(), "minutes": 45, "topics": ["Motion", "Cells"]}]


def test_repeated_early_reviews_stay_within_calendar_and_storage_bounds() -> None:
    card = {"ease": 2.5, "repetitions": 0, "interval_days": 1}
    for _ in range(30):
        card = study_engine.sm2_next(card["ease"], card["interval_days"], card["repetitions"], 5)
    assert card["interval_days"] == 3650
    assert study_engine.sm2_next(99.99, 1, 3, 5)["ease"] == 99.99


def test_migration_019_structure_and_rls() -> None:
    source = MIGRATION_019.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(MIGRATION_019))
    func_names = {
        node.name for node in tree.body if isinstance(node, ast.FunctionDef)
    }
    assert {"upgrade", "downgrade"} <= func_names
    assert 'revision = "019"' in source
    assert 'down_revision = "018"' in source

    for table in ("study_materials", "flashcards", "exam_attempts", "study_plans"):
        assert f"CREATE TABLE public.{table}" in source
    assert "ENABLE ROW LEVEL SECURITY" in source
    assert "FORCE ROW LEVEL SECURITY" in source
    assert "public.dm_uid()" in source
    assert "REVOKE ALL ON public." in source
    assert "NO FORCE ROW LEVEL SECURITY" in source
    assert "DISABLE ROW LEVEL SECURITY" in source
    assert "documind_app" in source and "documind_web" in source


def test_phase7_routes_registered() -> None:
    schema = app.openapi()
    routes = {
        (method.upper(), path)
        for path, ops in schema["paths"].items()
        for method in ops
        if method.lower() in {"get", "post", "put", "patch", "delete"}
    }
    expected = {
        ("GET", "/api/v1/study/overview"),
        ("POST", "/api/v1/study/generate"),
        ("GET", "/api/v1/study/materials"),
        ("DELETE", "/api/v1/study/materials/{material_id}"),
        ("POST", "/api/v1/study/syllabus-map"),
        ("POST", "/api/v1/study/pyq-analyze"),
        ("POST", "/api/v1/study/exams/generate"),
        ("POST", "/api/v1/study/exams/submit"),
        ("GET", "/api/v1/study/exams/attempts"),
        ("POST", "/api/v1/study/flashcards/generate"),
        ("GET", "/api/v1/study/flashcards"),
        ("POST", "/api/v1/study/flashcards/{card_id}/review"),
        ("GET", "/api/v1/study/plans"),
        ("POST", "/api/v1/study/plans"),
        ("PATCH", "/api/v1/study/plans/{plan_id}"),
        ("DELETE", "/api/v1/study/plans/{plan_id}"),
    }
    missing = expected - routes
    assert not missing, f"Missing Phase 7 routes: {sorted(missing)}"


def test_review_flashcard_updates_sm2_and_missing_raises(monkeypatch) -> None:
    uid, cid = uuid4(), uuid4()
    one_calls = [
        {"id": cid, "ease": 2.5, "interval_days": 1, "repetitions": 0},
        {
            "id": cid,
            "document_id": uuid4(),
            "prompt": "Q?",
            "answer": "A",
            "evidence": "A",
            "page_number": 1,
            "ease": 2.6,
            "interval_days": 1,
            "repetitions": 1,
            "due_at": datetime.now(timezone.utc),
            "created_at": datetime.now(timezone.utc),
        },
    ]
    one = AsyncMock(side_effect=one_calls)
    rows = AsyncMock(return_value=[])

    @asynccontextmanager
    async def fake_db(_uid):
        yield SimpleNamespace(one=one, rows=rows)

    monkeypatch.setattr(study, "db", fake_db)
    res = asyncio.run(
        study.review_flashcard(cid, study.FlashcardReviewRequest(rating=5), {"id": uid})
    )
    assert res["ease"] == 2.6
    assert res["repetitions"] == 1

    # Missing card -> 404
    @asynccontextmanager
    async def fake_db_empty(_uid):
        yield SimpleNamespace(one=AsyncMock(return_value=None), rows=AsyncMock(return_value=[]))

    monkeypatch.setattr(study, "db", fake_db_empty)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            study.review_flashcard(cid, study.FlashcardReviewRequest(rating=4), {"id": uid})
        )
    assert exc.value.status_code == 404
