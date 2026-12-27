"""Phase 7 Streamlit Study Center regression tests with stubbed REST responses."""

import json
from datetime import date
from pathlib import Path
from unittest.mock import patch

import requests
from streamlit.testing.v1 import AppTest

STUDY_PAGE = Path(__file__).parent / "pages" / "12_Study.py"


def _resp(body, status: int = 200) -> requests.Response:
    response = requests.Response()
    response.status_code = status
    response._content = json.dumps(body).encode()
    return response


def _run_study(send):
    with patch("requests.request", send):
        ui = AppTest.from_file(str(STUDY_PAGE), default_timeout=45)
        ui.session_state["tokens"] = {"access_token": "tok", "refresh_token": "ref"}
        ui.session_state["me"] = {
            "id": "u1",
            "name": "Asha",
            "email": "asha@example.org",
            "role": "user",
        }
        return ui.run()


def _base_docs():
    return [
        {
            "id": "d1",
            "filename": "MachineLearning.pdf",
            "page_count": 24,
            "status": "ready",
        }
    ]


def test_study_overview_and_404_fallback() -> None:
    materials = [
        {
            "id": "m1",
            "title": "Chapter 1 Notes",
            "kind": "notes",
            "content": "# Chapter 1\nKey takeaways.",
            "created_at": "2026-12-20T09:00:00Z",
        }
    ]
    calls = []

    def send(method, url, **kwargs):
        path = url.split("/api/v1/", 1)[1]
        calls.append((method, path, kwargs.get("json")))
        if path == "documents":
            return _resp(_base_docs())
        if path == "study/overview":
            return _resp(
                {
                    "due_flashcards": 7,
                    "avg_exam_score": 84.2,
                    "streak_days": 5,
                    "weak_topics": [{"topic": "Backpropagation", "score": 48}],
                    "achievements": [{"title": "Consistent Learner", "description": "5-day streak"}],
                    "materials": materials,
                    "active_plans": [{
                        "subject": "Statistics", "topics": ["Mean", "Median"],
                        "completed_topics": ["Mean"],
                        "schedule": [{"date": date.today().isoformat(), "minutes": 45, "topics": ["Median"]}],
                    }],
                }
            )
        if method == "DELETE" and path == "study/materials/m1":
            materials.clear()
            return _resp({"ok": True})
        return _resp({"detail": "Not found"}, 404)

    with patch("requests.request", send):
        ui = AppTest.from_file(str(STUDY_PAGE), default_timeout=45)
        ui.session_state["tokens"] = {"access_token": "tok", "refresh_token": "ref"}
        ui.session_state["me"] = {"id": "u1", "name": "Asha", "email": "asha@example.org", "role": "user"}
        ui.run()
        assert not ui.exception
        assert ui.title[0].value == "Study Center"
        metrics = {m.label: m.value for m in ui.metric}
        assert metrics["Due flashcards"] == "7"
        assert metrics["Avg exam score"] == "84%"
        assert metrics["Study streak"] == "5 days"
        assert metrics["Weak topics"] == "1"
        assert any("Statistics · 1/2 topics complete" in row.value for row in ui.text)
        assert any("Today · 45 min · Median" in row.value for row in ui.text)
        assert any("Backpropagation" in md.value for md in ui.markdown)
        assert any("Consistent Learner" in md.value for md in ui.markdown)
        ui.button(key="del_mat_m1").click().run()
        assert ("DELETE", "study/materials/m1", None) in calls
        assert not ui.exception

    # Graceful fallback when Phase 7 endpoints return 404
    def send_404(method, url, **kwargs):
        path = url.split("/api/v1/", 1)[1]
        if path == "documents":
            return _resp(_base_docs())
        return _resp({"detail": "Not found"}, 404)

    ui404 = _run_study(send_404)
    assert not ui404.exception
    assert any("not available yet" in info.value for info in ui404.info)


def test_notes_and_mindmap_generation() -> None:
    calls = []

    def send(method, url, **kwargs):
        path = url.split("/api/v1/", 1)[1]
        calls.append((method, path, kwargs.get("json")))
        if path == "documents":
            return _resp(_base_docs())
        if path == "study/overview":
            return _resp({})
        if path == "study/generate" and method == "POST":
            payload = kwargs["json"]
            if payload["kind"] == "revision":
                return _resp({"kind": "revision", "content": {
                    "priority_basis": "Ranked by passages.",
                    "important_questions": [{"question": "Explain PCA.", "frequency": 3,
                                             "page_number": 6, "evidence": "PCA projects data."}],
                }})
            if payload["kind"] == "mindmap":
                return _resp({"title": "ML Mindmap", "kind": "mindmap", "content": "mindmap\n  root((ML))\n    Supervised"})
            return _resp({"title": "Backprop 5-mark", "kind": "marks", "content": "## Backpropagation\nChain rule summary."})
        return _resp({"detail": "Not found"}, 404)

    with patch("requests.request", send):
        ui = AppTest.from_file(str(STUDY_PAGE), default_timeout=45)
        ui.session_state["tokens"] = {"access_token": "tok", "refresh_token": "ref"}
        ui.run()
        assert not ui.exception

        ui.selectbox(key="study_notes_kind").set_value("marks").run()
        ui.selectbox(key="study_notes_marks").set_value(5).run()
        ui.text_input(key="study_notes_topic").set_value("Backprop")
        ui.button(key="study_generate_btn").click().run()
        assert not ui.exception
        assert ("POST", "study/generate", {"document_id": "d1", "kind": "marks", "topic": "Backprop", "marks": 5}) in calls
        assert any("Chain rule summary." in md.value for md in ui.markdown)

        ui.selectbox(key="study_notes_kind").set_value("mindmap").run()
        ui.button(key="study_generate_btn").click().run()
        assert not ui.exception
        assert any("root((ML))" in c.value for c in ui.code)
        ui.selectbox(key="study_notes_kind").set_value("revision").run()
        ui.button(key="study_generate_btn").click().run()
        guide = ui.session_state["study_generated"]["content"]
        assert "Ranked by passages." in guide and "Explain PCA. · 3× (p. 6)" in guide
        assert "PCA projects data." in guide


def test_syllabus_mapper_and_pyq_disclaimer() -> None:
    calls = []

    def send(method, url, **kwargs):
        path = url.split("/api/v1/", 1)[1]
        calls.append((method, path, kwargs.get("json")))
        if path == "documents":
            return _resp(_base_docs() + [{"id":"d2","filename":"Notes.pdf","status":"ready"}])
        if path == "study/overview":
            return _resp({})
        if path == "study/syllabus-map" and method == "POST":
            return _resp({"content": {
                "summary": {"covered": 1, "partial": 1, "missing": 1},
                "topics": [
                    {"topic": "Linear Regression", "status": "covered"},
                    {"topic": "Regularization", "status": "partial"},
                    {"topic": "GANs", "status": "missing"},
                ],
            }})
        if path == "study/pyq-analyze" and method == "POST":
            return _resp({"content": {
                "clusters": [
                    {"question": "Explain gradient descent", "frequency": 4, "priority": "high"}
                ],
                "disclaimer": "Past frequency does not guarantee future exam questions.",
            }})
        return _resp({"detail": "Not found"}, 404)

    with patch("requests.request", send):
        ui = AppTest.from_file(str(STUDY_PAGE), default_timeout=45)
        ui.session_state["tokens"] = {"access_token": "tok", "refresh_token": "ref"}
        ui.run()

        ui.multiselect(key="study_references").set_value(["d2"]).run()
        ui.button(key="study_syl_btn").click().run()
        assert not ui.exception
        assert ("POST", "study/syllabus-map", {"syllabus_document_id": "d1", "reference_document_ids": ["d2"]}) in calls
        assert any("Linear Regression" in md.value for md in ui.text)
        assert any("GANs" in md.value for md in ui.text)

        ui.multiselect(key="study_papers").set_value(["d1"]).run()
        ui.button(key="study_pyq_btn").click().run()
        assert not ui.exception
        assert ("POST", "study/pyq-analyze", {"paper_document_ids": ["d1"]}) in calls
        assert any("does not guarantee" in w.value for w in ui.warning)
        assert any("Explain gradient descent" in md.value for md in ui.text)
        assert any("Frequency: 4×" in c.value for c in ui.caption)


def test_mock_exam_generate_submit_and_history() -> None:
    calls = []
    attempts = []

    def send(method, url, **kwargs):
        path = url.split("/api/v1/", 1)[1]
        calls.append((method, path, kwargs.get("json")))
        if path == "documents":
            return _resp(_base_docs())
        if path == "study/overview":
            return _resp({})
        if path == "study/exams/generate" and method == "POST":
            return _resp(
                {
                    "exam_id": "ex1",
                    "title": "ML Quick Quiz",
                    "questions": [
                        {
                            "id": "q1",
                            "type": "mcq",
                            "question": "Which algorithm is supervised?",
                            "options": ["K-Means", "Linear Regression"],
                            "marks": 2,
                        },
                        {
                            "id": "q2",
                            "type": "viva",
                            "question": "Define overfitting.",
                            "marks": 5,
                        },
                    ],
                }
            )
        if path == "study/exams/submit" and method == "POST":
            attempts.append(
                {
                    "title": "ML Quick Quiz",
                    "document_id": "d1", "score": 6, "total": 7,
                    "submitted_at": "2026-12-25T10:00:00Z",
                }
            )
            return _resp(
                {
                    "score": 6,
                    "total_marks": 7,
                    "percentage": 86,
                    "results": [
                        {"id": "q1", "score": 2, "max_marks": 2, "given": "Linear Regression",
                         "expected": "Linear Regression", "page_number": 3, "evidence": "Labeled data.",
                         "explanation": "Regression learns from labels."},
                        {"question": "Q2", "score": 4, "max_marks": 5, "feedback": "Good explanation."},
                    ],
                }
            )
        if path == "study/exams/attempts":
            return _resp(attempts)
        return _resp({"detail": "Not found"}, 404)

    with patch("requests.request", send):
        ui = AppTest.from_file(str(STUDY_PAGE), default_timeout=45)
        ui.session_state["tokens"] = {"access_token": "tok", "refresh_token": "ref"}
        ui.run()

        ui.button(key="study_exam_gen_btn").click().run()
        assert not ui.exception
        generated = next(body for _, path, body in calls if path == "study/exams/generate")
        assert generated["count"] == 5 and generated["mode"] == "mock"
        assert any("Time remaining" in caption.value for caption in ui.caption)
        attempt = ui.session_state["study_active_exam"]["exam_id"]
        ui.radio(key=f"exam_ans_{attempt}_q1").set_value("Linear Regression")
        ui.text_area(key=f"exam_ans_{attempt}_q2").set_value("High variance on unseen data.")
        ui.button(key="study_exam_submit_btn").click().run()
        assert not ui.exception
        grade = next(body for _, path, body in calls if path == "study/exams/submit")
        assert grade["answers"] == {"q1": "Linear Regression", "q2": "High variance on unseen data."}
        assert grade["exam_id"] == "ex1" and set(grade) == {"exam_id", "answers"}
        assert any("Regression learns from labels." in row.value for row in ui.text)
        assert any("Page 3 · Labeled data." in row.value for row in ui.text)
        assert any("MachineLearning.pdf" in row.value and "Average 85.7%" in row.value for row in ui.text)
        metrics = {m.label: m.value for m in ui.metric}
        assert metrics["Score"] == "6 / 7"
        assert metrics["Percentage"] == "86%"
        assert any("ML Quick Quiz" in md.value for md in ui.markdown)


def test_expiry_submits_last_saved_answers_once_and_closes_on_410() -> None:
    grades = []

    def send(method, url, **kwargs):
        path = url.split("/api/v1/", 1)[1]
        if path == "documents":
            return _resp(_base_docs())
        if path == "study/exams/generate":
            return _resp({"exam_id": "a", "questions": [{"id": "q", "prompt": "Explain PCA."}]})
        if path == "study/exams/submit":
            grades.append(kwargs["json"])
            return _resp({"detail": "Expired"}, 410)
        return _resp({})

    with patch("requests.request", send):
        ui = _run_study(send)
        ui.button(key="study_exam_gen_btn").click().run()
        ui.text_area(key="exam_ans_a_q").set_value("Saved").run()
        ui.session_state["study_active_exam"]["started"] -= 1000
        ui.text_area(key="exam_ans_a_q").set_value("Late").run()
        assert not ui.exception
        assert any("expired before grading" in row.value for row in ui.warning)
        assert "study_active_exam" not in ui.session_state
        ui.run()
        assert grades == [{"exam_id": "a", "answers": {"q": "Saved"}}]


def test_flashcards_sm2_and_study_planner() -> None:
    calls = []
    cards = [
        {"id": "fc1", "front": "What is PCA?", "back": "Principal Component Analysis."}
    ]
    plans = [
        {
            "id": "p1",
            "subject": "Finals",
            "exam_date": "2027-01-10",
            "topics": ["Eigenvalues"],
            "completed_topics": [],
        }
    ]

    def send(method, url, **kwargs):
        path = url.split("/api/v1/", 1)[1]
        calls.append((method, path, kwargs.get("json")))
        if path == "documents":
            return _resp(_base_docs())
        if path == "study/overview":
            return _resp({})
        if path == "study/flashcards?due_only=true":
            return _resp(cards)
        if path == "study/flashcards/generate" and method == "POST":
            return _resp({"created": 5})
        if path == "study/flashcards/fc1/review" and method == "POST":
            cards.clear()
            return _resp({"ok": True, "next_interval_days": 6})
        if path == "study/plans" and method == "GET":
            return _resp(plans)
        if path == "study/plans" and method == "POST":
            plans.append({"id": "p2", "subject": kwargs["json"]["subject"], "exam_date": kwargs["json"]["exam_date"], "topics": kwargs["json"]["topics"], "completed_topics": []})
            return _resp(plans[-1])
        if path == "study/plans/p1" and method == "PATCH":
            plans[0]["completed_topics"] = kwargs["json"]["completed_topics"]
            return _resp(plans[0])
        if path == "study/plans/p1/items/t1" and method == "PATCH":
            plans[0]["items"][0]["completed"] = kwargs["json"]["completed"]
            return _resp(plans[0])
        if path == "study/plans/p1" and method == "DELETE":
            plans[:] = [p for p in plans if p["id"] != "p1"]
            return _resp({"ok": True})
        return _resp({"detail": "Not found"}, 404)

    with patch("requests.request", send):
        ui = AppTest.from_file(str(STUDY_PAGE), default_timeout=45)
        ui.session_state["tokens"] = {"access_token": "tok", "refresh_token": "ref"}
        ui.run()
        assert not ui.exception

        # Generate flashcards
        ui.button(key="study_fc_gen_btn").click().run()
        assert any(m == "POST" and p == "study/flashcards/generate" for m, p, _ in calls)

        # Reveal & rate SM-2 card 4
        ui.toggle(key="fc_show_fc1").set_value(True).run()
        assert any("Principal Component Analysis." in md.value for md in ui.markdown)
        ui.button(key="fc_rate_fc1_4").click().run()
        assert ("POST", "study/flashcards/fc1/review", {"rating": 4}) in calls

        # Toggle topic completed
        ui.checkbox(key="plan_chk_p1_0").check().run()
        assert ("PATCH", "study/plans/p1", {"completed_topics": ["Eigenvalues"]}) in calls

        # Create a new study plan
        ui.text_input(key="study_plan_title").set_value("Midterm")
        ui.text_area(key="study_plan_topics").set_value("Probability")
        ui.button(key="study_plan_create_btn").click().run()
        assert any(m == "POST" and p == "study/plans" for m, p, _ in calls)

        # Delete first plan
        ui.button(key="plan_del_p1").click().run()
        assert ("DELETE", "study/plans/p1", None) in calls
