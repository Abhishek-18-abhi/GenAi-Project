"""Non-PDF import, chat and cache isolation against the restricted Docker role."""

import json
import os
from time import perf_counter
from uuid import uuid4

import pytest
from app.api.v1 import chat
from app.llm.openai_provider import Gateway
from app.main import app
from app.services import query_cache
from conftest import install_managed_auth, managed_signup
from fastapi.testclient import TestClient


@pytest.mark.skipif(not os.getenv("TEST_NEON"), reason="Disposable Docker only")
def test_import_chat_repair_and_visibility(monkeypatch, test_owner_connection):
    monkeypatch.setattr(chat, "provider", lambda: Gateway(Gateway.default_model, key=""))
    identities = install_managed_auth(monkeypatch)
    owner = test_owner_connection
    emails = [f"{uuid4().hex}@example.org" for _ in range(2)]
    root = "/api/v1/"
    text = "The Orchid research centre is in Jaipur, Rajasthan."
    with TestClient(app, base_url="https://testserver", client=("192.0.2.1", 50000)) as c:
        try:
            user, other = [managed_signup(c, email, identities) for email in emails]
            upload = c.post(
                root + "intelligence/import-format",
                files={"file": ("orchid.txt", text.encode(), "text/plain")},
                headers=user,
            )
            assert upload.status_code == 201, upload.text
            did = upload.json()["id"]
            assert upload.json()["chunk_count"] > 0
            duplicate = c.post(
                root + "intelligence/import-format",
                files={"file": ("renamed.txt", text.encode(), "text/plain")},
                headers=user,
            ).json()
            assert duplicate["duplicate"] and duplicate["id"] == did
            assert c.post(root+"intelligence/import-format", files={"file": (
                "no_extension", b"text", "text/plain")}, headers=user).status_code == 415
            page = root + f"intelligence/pages/{did}/1"
            repair = root + f"intelligence/reindex/{did}"
            question = {"document_id": did, "question": "Where is the Orchid research centre?"}
            assert c.get(page, headers=user).json()["content"] == text
            assert c.get(page, headers=other).status_code == 404

            def ask():
                started = perf_counter()
                response = c.post(root + "chat", json=question, headers=user)
                assert response.status_code == 200, response.text
                events = [json.loads(line) for line in response.iter_lines()]
                assert "Jaipur" in "".join(e.get("delta", "") for e in events)
                final = events[-1]
                print(f"Local full chat {perf_counter()-started:.3f}s, generation pipeline {final['latency_ms']}ms")
                assert final["citations"][0]["source_format"] == "txt"
                assert final["citations"][0]["page"] == 1
                history = c.get(root + "chat/" + final["conversation_id"], headers=user)
                assert history.json()[-1]["evidence_status"] == final["evidence_status"]

            ask()
            hits = query_cache.cache_stats()["hits"]
            ask()
            assert query_cache.cache_stats()["hits"] >= hits + 2
            assert c.post(root + "chat", headers=other, json=question).status_code == 404
            assert c.post(root + f"documents/{did}/trash", headers=user).is_success
            assert c.get(page, headers=user).status_code == 404
            assert c.post(root + "chat", headers=user, json=question).status_code == 404
            assert c.post(root + f"documents/{did}/restore", headers=user).is_success
            # Represent an existing page-only upload created before indexing was added.
            owner.execute("DELETE FROM chunks WHERE document_id=%s", (did,))
            assert c.get(root + "documents", headers=user).json()[0]["needs_index"]
            assert c.post(repair, headers=other).status_code == 404
            assert c.post(repair, headers=user).is_success
            assert c.post(repair, headers=user).status_code == 404
            assert not c.get(root + "documents", headers=user).json()[0]["needs_index"]
            ask()
            csv_file = c.post(
                root + "intelligence/import-format",
                files={"file": ("costs.csv", b"City,Cost\nJaipur,123\nDelhi,420", "text/csv")},
                headers=user,
            )
            assert csv_file.status_code == 201, csv_file.text
            csv_id = csv_file.json()["id"]
            entities = c.post(root+"intelligence/entities", json={"document_id":csv_id},
                              headers=user).json()
            assert entities["source_format"] == "csv" and not entities["truncated"]
            assert {"field":"Jaipur / Cost","value":"123","page_number":1} in entities["fields"]
            for endpoint in ("compare-matrix","conflicts","cross-summary"):
                payload = {"document_ids":[did,csv_id]}
                assert c.post(root+"intelligence/"+endpoint, json=payload, headers=other).status_code == 404
                result = c.post(root+"intelligence/"+endpoint, json=payload, headers=user)
                assert result.is_success, result.text
                if endpoint=="compare-matrix":
                    assert result.json()["documents"][1]["source_format"] == "csv"
            for headers, expected in [(user,2),(other,0)]:
                dashboard = c.get(root+"intelligence/evaluation", headers=headers).json()
                assert dashboard["resources"]["documents"] == expected
                assert dashboard["live_feedback"]["scope"]=="user" and "cache" not in dashboard
                assert sum(m["responses"] for m in dashboard["models"]) == (3 if headers==user else 0)
                assert len(dashboard["feedback_trend"])==7 and len(dashboard["comparison"])==2
        finally:
            owner.execute("DELETE FROM documents WHERE user_id IN (SELECT id FROM users WHERE email IN (%s,%s))", emails)
            owner.execute("DELETE FROM users WHERE email IN (%s,%s)", emails)
            owner.execute('DELETE FROM neon_auth."user" WHERE email IN (%s,%s)', emails)
