"""Phase 7 Streamlit Study Center regression tests with stubbed REST responses."""

import json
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


def test_syllabus_mapper_and_pyq_disclaimer() -> None:
    calls = []

    def send(method, url, **kwargs):
        path = url.split("/api/v1/", 1)[1]
        calls.append((method, path, kwargs.get("json")))
        if path == "documents":
            return _resp(_base_docs())
        if path == "study/overview":
            return _resp({})
        if path == "study/syllabus-map" and method == "POST":
            return _resp(
                {
                    "covered": [{"topic": "Linear Regression", "note": "Chapter 2"}],
                    "partial": [{"topic": "Regularization", "note": "Only L2 covered"}],
                    "missing": [{"topic": "GANs", "note": "Not mentioned"}],
                }
            )
        if path == "study/pyq-analyze" and method == "POST":
            return _resp(
                {
                    "repeated_questions": [
                        {"question": "Explain gradient descent", "frequency": 4, "years": [2021, 2022, 2024, 2025]}
                    ],
                    "disclaimer": "Past frequency does not guarantee future exam questions.",
                }
            )
        return _resp({"detail": "Not found"}, 404)

    with patch("requests.request", send):
        ui = AppTest.from_file(str(STUDY_PAGE), default_timeout=45)
        ui.session_state["tokens"] = {"access_token": "tok", "refresh_token": "ref"}
        ui.run()

        ui.text_area(key="study_syl_text").set_value("Linear Regression\nRegularization\nGANs")
        ui.button(key="study_syl_btn").click().run()
        assert not ui.exception
        assert any(m == "POST" and p == "study/syllabus-map" for m, p, _ in calls)
        assert any("Linear Regression" in md.value for md in ui.markdown)
        assert any("GANs" in md.value for md in ui.markdown)

        ui.text_area(key="study_pyq_text").set_value("Explain gradient descent")
        ui.button(key="study_pyq_btn").click().run()
        assert not ui.exception
        assert any(m == "POST" and p == "study/pyq-analyze" for m, p, _ in calls)
        assert any("does not guarantee" in w.value for w in ui.warning)
        assert any("Explain gradient descent" in md.value for md in ui.markdown)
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
                    "id": "ex1",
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
                    "percentage": 86,
                    "submitted_at": "2026-12-25T10:00:00Z",
                }
            )
            return _resp(
                {
                    "score": 6,
                    "total_marks": 7,
                    "percentage": 86,
                    "breakdown": [
                        {"question": "Q1", "score": 2, "max_marks": 2, "feedback": "Correct!"},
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
        ui.radio(key="exam_ans_ex1_q1").set_value("Linear Regression")
        ui.text_area(key="exam_ans_ex1_q2").set_value("High variance on unseen data.")
        ui.button(key="study_exam_submit_btn").click().run()
        assert not ui.exception
        assert (
            "POST",
            "study/exams/submit",
            {
                "exam_id": "ex1",
                "answers": {
                    "q1": "Linear Regression",
                    "q2": "High variance on unseen data.",
                },
            },
        ) in calls
        metrics = {m.label: m.value for m in ui.metric}
        assert metrics["Score"] == "6 / 7"
        assert metrics["Percentage"] == "86%"
        assert any("ML Quick Quiz" in md.value for md in ui.markdown)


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
