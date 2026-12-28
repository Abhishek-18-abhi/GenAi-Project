"""Phase 6 round trip with two synthetic users and local restricted Postgres."""

import os
from uuid import uuid4

import pytest
from app.core.database import engine
from app.main import app
from conftest import install_managed_auth, managed_signup
from fastapi.testclient import TestClient


@pytest.mark.skipif(os.getenv("TEST_NEON") != "1", reason="Disposable Docker only")
def test_productivity_live(monkeypatch, test_owner_connection):
    owner = test_owner_connection
    identities = install_managed_auth(monkeypatch)
    emails = tuple(f"{uuid4().hex}@example.org" for _ in range(2))
    with TestClient(
        app, base_url="https://testserver", client=("192.0.2.3", 50000)
    ) as client:
        try:
            me, other = (managed_signup(client, email, identities) for email in emails)

            def call(method, path, status=200, headers=me, **body):
                response = client.request(
                    method, "/api/v1/" + path, headers=headers, json=body or None
                )
                assert response.status_code == status, (
                    method,
                    path,
                    response.status_code,
                )
                return response.json()

            profile = call(
                "PATCH", "profile", name="  Ada  ", preferences={"theme": "dark"}
            )
            assert profile["name"] == "Ada"
            assert profile["preferences"] == {"theme": "dark"}
            uid, did = profile["id"], str(uuid4())
            owner.execute(
                """INSERT INTO documents(id,user_id,filename,storage_key,status,size_bytes,page_count)
                   VALUES(%s,%s,'Botany.pdf',%s,'failed',128,3)""",
                (did, uid, did),
            )
            for _ in range(2):
                owner.execute("UPDATE documents SET status='ready' WHERE id=%s", (did,))
            path = "documents/" + did
            root = call("POST", "folders", 201, kind="document", name="College")
            child = call(
                "POST",
                "folders",
                201,
                kind="document",
                name="Orchid",
                parent_id=root["id"],
            )
            assert child["parent_id"] == root["id"]
            call(
                "POST",
                "folders",
                404,
                other,
                kind="document",
                name="X",
                parent_id=root["id"],
            )
            call(
                "PATCH", path, folder_id=child["id"], tags=["Orchid"], is_favorite=True
            )
            call("POST", path + "/open", last_page=2)
            mark = {
                "document_id": did,
                "page_number": 2,
                "kind": "bookmark",
                "content": "Orchid",
            }
            call("POST", "annotations", 404, other, **mark)
            bookmark = call("POST", "annotations", 201, **mark)
            call("DELETE", "annotations/" + bookmark["id"], 404, other)
            dash = call("GET", "dashboard")
            assert dash["greeting_name"] == "Ada"
            assert dash["continue_reading"]["last_page"] == 2
            assert dash["favorites"][0]["folder_id"] == child["id"]
            assert dash["stats"]["documents"] == 1 and dash["stats"]["pages"] == 3
            search = "search?q=orchid"
            hits = call("GET", search)
            assert hits["documents"][0]["id"] == did
            assert hits["folders"][0]["id"] == child["id"]
            assert hits["annotations"][0]["id"] == bookmark["id"]
            assert not any(call("GET", search, headers=other).values())

            assert dash["stats"]["unread_notifications"] == 4
            (login,) = call("GET", "notifications", headers=other)
            assert login["title"] == "New sign-in"
            wid = call("POST", "workspaces", 201, name="Orchid")["id"]
            space = "workspaces/" + wid
            call("POST", space + "/members", email=emails[1])
            call("POST", space + "/accept", headers=other)
            invitation, existing = call("GET", "notifications", headers=other)
            assert existing == login
            assert invitation["kind"] == "invitation"
            assert "Orchid" not in str(invitation)
            call("PATCH", "notifications/" + invitation["id"] + "/read", 404)

            owner.execute(
                """INSERT INTO subscriptions(user_id,plan_id,provider,external_id,status)
                   SELECT %s,id,'qa',%s,'active' FROM plans WHERE name='Pro'""",
                (uid, did),
            )
            for status in ("active", "canceling", "ended"):
                owner.execute(
                    "UPDATE subscriptions SET status=%s WHERE user_id=%s",
                    (status, uid),
                )
            notices = call("GET", "notifications")
            assert sorted((n["kind"], n["title"]) for n in notices) == [
                ("indexing", "Document ready"),
                ("indexing", "Indexing failed"),
                ("plan", "Plan activated"),
                ("plan", "Plan cancellation scheduled"),
                ("plan", "Plan ended"),
                ("system", "New sign-in"),
                ("system", "Profile updated"),
            ]
            assert "Botany" not in str(notices)
            nid = notices[0]["id"]
            read = "notifications/" + nid + "/read"
            call("PATCH", read, 404, other)
            assert call("PATCH", read)["read_at"]
            assert call("POST", "notifications/read-all")["updated"] == 6
            assert call("POST", "notifications/read-all")["updated"] == 0
            assert call("GET", "notifications", headers=other) == [invitation, login]

            call("POST", path + "/trash", 404, other)
            call("POST", path + "/trash")
            assert call("GET", "dashboard")["stats"]["trashed"] == 1
            hidden = call("GET", search)
            assert not hidden["documents"] and not hidden["annotations"]
            call("POST", path + "/restore", 404, other)
            call("POST", path + "/restore")
            assert call("GET", search)["annotations"][0]["id"] == bookmark["id"]
        finally:
            client.portal.call(engine.dispose)
            owner.execute(
                "DELETE FROM documents WHERE user_id IN (SELECT id FROM users WHERE email IN (%s,%s))",
                emails,
            )
            owner.execute("DELETE FROM users WHERE email IN (%s,%s)", emails)
            owner.execute('DELETE FROM neon_auth."user" WHERE email IN (%s,%s)', emails)
