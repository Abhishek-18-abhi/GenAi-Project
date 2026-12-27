"""Exercise real Study Center requests against restricted, local Postgres."""

import os
from datetime import date, timedelta
from uuid import uuid4

import pytest
from app.main import app
from conftest import install_managed_auth, managed_signup
from fastapi.testclient import TestClient


@pytest.mark.skipif(not os.getenv("TEST_NEON"), reason="Disposable Docker only")
def test_study_roundtrip(monkeypatch, test_owner_connection):
    owner = test_owner_connection
    identities = install_managed_auth(monkeypatch)
    email = f"{uuid4().hex}@example.org"
    second = f"{uuid4().hex}@example.org"
    study = "/api/v1/study/"
    with TestClient(app, base_url="https://testserver", client=("192.0.2.2", 50000)) as client:
        try:
            client.headers.update(managed_signup(client, email, identities))
            uid = owner.execute(
                "SELECT id FROM users WHERE email=%s", (email,)
            ).fetchone()[0]

            def document(name, text):
                did = str(uuid4())
                owner.execute(
                    """INSERT INTO documents(id,user_id,filename,storage_key,status,size_bytes,page_count)
                       VALUES(%s,%s,%s,%s,'ready',%s,1)""",
                    (did, uid, name, did, len(text)),
                )
                owner.execute(
                    """INSERT INTO document_pages(user_id, document_id, page_number, content)
                       VALUES(%s,%s,1,%s)""",
                    (uid, did, text),
                )
                return did

            def post(path, **body):
                response = client.post(study + path, json=body)
                assert response.is_success, (
                    path,
                    response.status_code,
                    response.text[:200],
                )
                return response.json()

            notes = document(
                "notes.pdf",
                "Computer Networks\nRouting is the process of choosing a network path.\n"
                "Packets are units of data transmitted over a network.\n"
                "Network switches forward frames between devices.\n"
                "Network routers forward packets across different networks.\n"
                "Network protocols define how devices communicate.\n"
                "Transmission rate: 400 Mbps\nPropagation latency: 42 ms",
            )
            paper = document(
                "paper.pdf", "Computer Networks\nExplain routing in computer networks?"
            )
            for kind, key in [
                ("marks", "sections"),
                ("mindmap", "children"),
                ("notes", "sections"),
            ]:
                guide = post("generate", document_id=notes, kind=kind, marks=5)
                assert guide["content"][key]
            mapping = post(
                "syllabus-map",
                syllabus_document_id=paper,
                reference_document_ids=[notes],
            )
            assert (
                mapping["content"]["topics"][0]["matches"][0]["filename"] == "notes.pdf"
            )
            assert post("pyq-analyze", paper_document_ids=[paper])["content"]["topics"]
            assert len(client.get(study + "materials").json()) == 5

            assert client.post(study+"syllabus-map",json={
                "syllabus_document_id": paper, "reference_document_ids": [paper]
            }).status_code == 422
            unrelated = post("plans", subject="History", topics=["Origins"])
            plan = post(
                "plans",
                subject="Networks",
                topics=["Routing", "Switches", " routing "],
                exam_date=(date.today() + timedelta(days=7)).isoformat(),
            )
            changed = client.patch(
                study + "plans/" + plan["id"], json={"completed_topics": ["Routing"]}
            ).json()
            assert changed["completed_topics"] == ["Routing"]
            assert changed["schedule"][0]["topics"] == ["Switches"]

            assert changed["streak_days"] == 1
            assert changed["topics"] == ["Routing", "Switches"]
            assert client.patch(study + "plans/" + plan["id"],
                                json={"completed_topics": ["Missing"]}).status_code == 422
            edited = client.patch(study + "plans/" + plan["id"],
                                  json={"topics": ["Switches"]}).json()
            assert edited["completed_topics"] == []

            exam = post(
                "exams/generate",
                document_id=notes,
                mode="viva",
                count=5,
                time_limit_minutes=1,
            )
            assert len(exam["questions"]) == 5
            assert all(q["type"] == "viva" for q in exam["questions"])
            assert all("answer" not in q and "evidence" not in q for q in exam["questions"])
            other = managed_signup(client, second, identities)
            assert client.post(study + "exams/submit", headers=other,
                               json={"exam_id": exam["exam_id"]}).status_code == 404
            assert client.get(study + "plans", headers=other).json() == []
            key = owner.execute("SELECT questions FROM study_exams WHERE id=%s",
                                (exam["exam_id"],)).fetchone()[0]
            assert client.post(study + "exams/submit", json={
                "exam_id": exam["exam_id"], "answers":{"unknown": "text"}
            }).status_code == 422
            attempt = post(
                "exams/submit", exam_id=exam["exam_id"],
                questions=[{"id":"q1","answer":"forged"}], duration_seconds=86400,
                answers={"q1": key[0]["answer"]},
            )
            assert attempt["duration_seconds"] <= 60
            assert client.post(study + "exams/submit", json={
                "exam_id": exam["exam_id"], "answers": {}
            }).status_code == 404
            expired = post("exams/generate", document_id=notes, mode="short",
                           count=1, time_limit_minutes=1)
            owner.execute("UPDATE study_exams SET started_at=now()-interval '2 minutes' WHERE id=%s",
                          (expired["exam_id"],))
            assert client.post(study + "exams/submit", json={
                "exam_id": expired["exam_id"], "answers": {}
            }).status_code == 410
            assert attempt["results"][0]["correct"] and attempt["total"] == 5
            assert client.get(study + "exams/attempts").json()[0]["id"] == attempt["id"]

            deck = post("flashcards/generate", document_id=notes, count=2)
            assert deck["created"] == 2
            first = deck["cards"][0]["id"]
            assert post(f"flashcards/{first}/review", rating=5)["interval_days"] >= 1
            assert len(client.get(study + "flashcards?due_only=true").json()) == 1
            overview = client.get(study + "overview").json()
            assert overview["due_cards"] == overview["exams_count"] == 1
            assert overview["streak_days"] == 1
            assert next(p for p in overview["active_plans"] if p["id"] == unrelated["id"])["streak_days"] == 0
            assert overview["recommended_next"]["action"] == "review_flashcards"
            assert client.get(study+"flashcards",headers=other).json() == []
            assert client.post(study+f"flashcards/{first}/review",headers=other,
                               json={"rating":1}).status_code == 404
            owner.execute("UPDATE documents SET deleted_at=now() WHERE id=%s", (notes,))
            assert client.get(study+"flashcards").json() == []
            assert client.get(study+"overview").json()["due_cards"] == 0
            owner.execute("UPDATE documents SET deleted_at=NULL WHERE id=%s", (notes,))
            post("flashcards/generate", document_id=notes, count=30)
            assert post("flashcards/generate", document_id=notes, count=30)["created"] == 0
            assert next(card for card in client.get(study+"flashcards").json()
                        if card["id"]==first)["interval_days"] >= 1
        finally:
            owner.execute("DELETE FROM users WHERE email=%s", (second,))
            owner.execute('DELETE FROM neon_auth."user" WHERE email=%s', (second,))
            owner.execute(
                "DELETE FROM documents WHERE user_id IN (SELECT id FROM users WHERE email=%s)",
                (email,),
            )
            owner.execute("DELETE FROM users WHERE email=%s", (email,))
            owner.execute('DELETE FROM neon_auth."user" WHERE email=%s', (email,))
