"""Phase 6 Streamlit UI regression tests with stubbed REST responses."""

import json
from pathlib import Path
from unittest.mock import patch

import requests
from streamlit.testing.v1 import AppTest

PAGES = Path(__file__).parent / "pages"


def _resp(body, status: int = 200) -> requests.Response:
    response = requests.Response()
    response.status_code = status
    response._content = json.dumps(body).encode()
    return response


def _btn(ui, label: str):
    return next(b for b in ui.button if b.label == label)


def test_home_dashboard_and_notifications() -> None:
    calls = []
    notifications = [
        {
            "id": "n1",
            "title": "Indexing complete",
            "message": "Report.pdf is ready to read.",
            "is_read": False,
        }
    ]

    def send(method, url, **kwargs):
        path = url.split("/api/v1/", 1)[1]
        calls.append((method, path, kwargs.get("json")))
        if path == "dashboard":
            return _resp(
                {
                    "stats": {
                        "documents": 4,
                        "pages": 82,
                        "questions": 19,
                        "storage_bytes": 2 * 1024**2,
                    },
                    "continue_reading": [
                        {
                            "id": "d1",
                            "filename": "Report.pdf",
                            "page_count": 20,
                            "status": "ready",
                            "last_opened_at": "2026-12-20T10:00:00Z",
                            "category": "Finance",
                        }
                    ],
                    "favorites": [
                        {
                            "id": "d1",
                            "filename": "Report.pdf",
                            "page_count": 20,
                            "status": "ready",
                            "is_favorite": True,
                        }
                    ],
                    "recent_documents": [
                        {
                            "id": "d1",
                            "filename": "Report.pdf",
                            "page_count": 20,
                            "status": "ready",
                            "created_at": "2026-12-18T10:00:00Z",
                        }
                    ],
                    "recent_conversations": [
                        {
                            "id": "c1",
                            "title": "Q4 analysis",
                            "document_id": "d1",
                            "is_pinned": True,
                            "updated_at": "2026-12-21T10:00:00Z",
                        }
                    ],
                }
            )
        if path == "usage":
            return _resp(
                {
                    "usage": {
                        "name": "Pro",
                        "documents_processed": 4,
                        "monthly_documents": 100,
                        "questions_asked": 19,
                        "monthly_questions": 0,
                        "stored_mb": 500,
                    },
                    "activity": {"storage_bytes": 2 * 1024**2},
                }
            )
        if path == "notifications":
            return _resp({"items": notifications, "unread_count": sum(1 for n in notifications if not n.get("read_at"))})
        if method == "PATCH" and path == "notifications/n1/read":
            notifications[0]["read_at"] = "2026-12-25T12:00:00Z"
            return _resp({"ok": True})
        return _resp({"detail": "Not found"}, 404)

    with patch("requests.request", send):
        ui = AppTest.from_file(str(PAGES / "0_Home.py"), default_timeout=45)
        ui.session_state["tokens"] = {"access_token": "tok", "refresh_token": "ref"}
        ui.session_state["me"] = {"id": "u1", "name": "Asha", "email": "asha@example.org", "role": "user"}
        ui.run()
        assert not ui.exception
        assert ui.title[0].value == "Welcome back, Asha"
        metrics = {m.label: m.value for m in ui.metric}
        assert metrics["Documents"] == "4"
        assert metrics["Pages"] == "82"
        assert metrics["Questions"] == "19"
        assert metrics["Storage"] == "2.0 MB"
        for action in ("Open Library", "Start Chat", "Summaries", "Tools"):
            assert any(b.label == action for b in ui.button)
        _btn(ui, "Mark read").click().run()
        assert not ui.exception
        assert ("PATCH", "notifications/n1/read", None) in calls
        assert not any(b.label == "Mark read" for b in ui.button)


def test_home_dashboard_fallback_on_404() -> None:
    def send(method, url, **kwargs):
        path = url.split("/api/v1/", 1)[1]
        if path in {"dashboard", "notifications", "usage"}:
            return _resp({"detail": "Not found"}, 404)
        if path == "documents":
            return _resp(
                [
                    {
                        "id": "d1",
                        "filename": "Fallback.pdf",
                        "page_count": 5,
                        "status": "ready",
                        "is_favorite": True,
                        "created_at": "2026-12-01",
                    }
                ]
            )
        if path == "chat":
            return _resp([])
        return _resp({}, 404)

    with patch("requests.request", send):
        ui = AppTest.from_file(str(PAGES / "0_Home.py"), default_timeout=45)
        ui.session_state["tokens"] = {"access_token": "tok", "refresh_token": "ref"}
        ui.session_state["me"] = {"id": "u1", "name": "Reader", "email": "r@example.org", "role": "user"}
        ui.run()
        assert not ui.exception
        assert ui.title[0].value == "Welcome back, Reader"
        assert {m.label: m.value for m in ui.metric}["Documents"] == "1"


def test_library_favorites_trash_folders_tags_and_annotations() -> None:
    plan = {
        "name": "Free",
        "max_mb": 10,
        "max_pages": 100,
        "documents_processed": 2,
        "monthly_documents": 10,
        "pages_processed": 15,
        "questions_asked": 3,
    }
    folders = [{"id": "f1", "name": "Research", "kind": "document"}]
    docs = [
        {
            "id": "d1",
            "filename": "Alpha.pdf",
            "page_count": 10,
            "created_at": "2026-12-01",
            "status": "ready",
            "error": None,
            "is_favorite": True,
            "folder_id": "f1",
            "category": "Science",
            "tags": ["ml", "notes"],
            "last_opened_at": "2026-12-10",
        },
        {
            "id": "d2",
            "filename": "Beta.pdf",
            "page_count": 5,
            "created_at": "2026-12-02",
            "status": "ready",
            "error": None,
            "is_favorite": False,
            "folder_id": None,
            "tags": [],
        },
    ]
    trashed = [
        {
            "id": "d3",
            "filename": "Old.pdf",
            "page_count": 2,
            "created_at": "2026-11-01",
            "trashed_at": "2026-12-01",
            "status": "ready",
            "error": None,
        }
    ]
    annotations = []
    calls = []

    def send(method, url, **kwargs):
        path = url.split("/api/v1/", 1)[1]
        calls.append((method, path, kwargs.get("json")))
        if path == "usage":
            return _resp({"usage": plan})
        if path == "folders?kind=document":
            return _resp(folders)
        if method == "POST" and path == "folders":
            folders.append({"id": "f2", "name": kwargs["json"]["name"], "kind": "document"})
            return _resp(folders[-1])
        if path == "documents":
            return _resp(docs)
        if path == "documents?trashed=true":
            return _resp(trashed)
        if method == "PATCH" and path == "documents/d2":
            docs[1].update(kwargs["json"])
            return _resp(docs[1])
        if method == "POST" and path == "documents/d3/restore":
            restored = trashed.pop(0)
            restored.pop("trashed_at", None)
            docs.append(restored)
            return _resp({"ok": True})
        if path.startswith("annotations?document_id=d1"):
            return _resp(annotations)
        if method == "POST" and path == "annotations":
            item = {"id": "a1", **kwargs["json"]}
            annotations.append(item)
            return _resp(item)
        if method == "DELETE" and path == "annotations/a1":
            annotations.clear()
            return _resp({"ok": True})
        return _resp({"detail": "Not found"}, 404)

    with patch("requests.request", send):
        ui = AppTest.from_file(str(PAGES / "2_Dashboard.py"), default_timeout=45)
        ui.session_state["tokens"] = {"access_token": "tok", "refresh_token": "ref"}
        ui.run()
        assert not ui.exception
        assert [t.value for t in ui.text] == ["Beta.pdf", "Alpha.pdf"]

        # Create a folder
        next(t for t in ui.text_input if t.key == "new_folder_name").set_value("Legal").run()
        _btn(ui, "Create folder").click().run()
        assert ("POST", "folders", {"name": "Legal", "kind": "document"}) in calls

        # Filter Favorites
        next(s for s in ui.segmented_control if s.key == "library_view").set_value("Favorites").run()
        assert not ui.exception
        assert [t.value for t in ui.text] == ["Alpha.pdf"]

        # Open annotations for Alpha.pdf, create & delete one
        next(t for t in ui.toggle if t.key == "notes_open_d1").set_value(True).run()
        assert not ui.exception
        next(t for t in ui.text_input if t.key == "ann_t_d1").set_value("Key theorem")
        ui.button(key="ann_save_d1").click().run()
        assert not ui.exception
        assert any(m == "POST" and p == "annotations" for m, p, _ in calls)
        assert any("Key theorem" in c.value for c in ui.caption)
        ui.button(key="del_note_a1").click().run()
        assert ("DELETE", "annotations/a1", None) in calls

        # Update tags on Beta.pdf
        next(s for s in ui.segmented_control if s.key == "library_view").set_value("All documents").run()
        next(t for t in ui.text_input if t.key == "tags_d2").set_value("finance, q4")
        ui.button(key="save_tags_d2").click().run()
        assert ("PATCH", "documents/d2", {"tags": ["finance", "q4"]}) in calls

        # Trash view & restore
        next(s for s in ui.segmented_control if s.key == "library_view").set_value("Trash").run()
        assert not ui.exception
        assert any("until you restore or permanently delete" in c.value for c in ui.caption)
        assert [t.value for t in ui.text] == ["Old.pdf"]
        _btn(ui, "Restore").click().run()
        assert ("POST", "documents/d3/restore", None) in calls


def test_chat_pin_feedback_save_and_latency() -> None:
    chats = [
        {"id": "c1", "title": "First chat", "document_id": None, "is_pinned": False},
    ]
    messages = [
        {"id": "m1", "role": "user", "content": "What happened?", "citations": []},
        {
            "id": "m2",
            "role": "assistant",
            "content": "Revenue grew 12%.",
            "citations": [],
            "latency_ms": 1420,
            "is_saved": False,
            "feedback": None,
        },
    ]
    saved = []
    calls = []

    def send(method, url, **kwargs):
        path = url.split("/api/v1/", 1)[1]
        calls.append((method, path, kwargs.get("json")))
        if path == "documents":
            return _resp([{"id": "d1", "filename": "Demo.pdf", "status": "ready"}])
        if path == "chat":
            return _resp(chats)
        if path == "chat/c1" and method == "GET":
            return _resp(messages)
        if path == "chat/c1" and method == "PATCH":
            chats[0].update(kwargs["json"])
            return _resp(chats[0])
        if path == "messages/saved":
            return _resp(saved)
        if path == "messages/m2" and method == "PATCH":
            messages[1].update(kwargs["json"])
            if messages[1].get("is_saved"):
                saved[:] = [{"id": "m2", "content": "Revenue grew 12%.", "conversation_title": "First chat"}]
            else:
                saved.clear()
            return _resp(messages[1])
        return _resp({"detail": "Not found"}, 404)

    with patch("requests.request", send):
        ui = AppTest.from_file(str(PAGES / "4_Chat.py"), default_timeout=45)
        ui.session_state["tokens"] = {"access_token": "tok", "refresh_token": "ref"}
        ui.session_state["me"] = {"id": "u1", "name": "Asha", "email": "asha@example.org", "role": "user"}
        ui.run()
        next(s for s in ui.selectbox if s.label == "Conversation").set_value("c1").run()
        assert not ui.exception
        assert any("1.4s" in c.value for c in ui.caption)

        _btn(ui, "Pin conversation").click().run()
        assert ("PATCH", "chat/c1", {"is_pinned": True}) in calls
        assert any(b.label == "Unpin conversation" for b in ui.button)

        ui.button(key="save_msg_m2").click().run()
        assert ("PATCH", "messages/m2", {"is_saved": True}) in calls
        assert any(b.label == "Saved" for b in ui.button)

        ui.button(key="up_msg_m2").click().run()
        assert ("PATCH", "messages/m2", {"feedback": "up"}) in calls

        ui.button(key="down_msg_m2").click().run()
        assert ("PATCH", "messages/m2", {"feedback": "down"}) in calls


def test_profile_name_and_preferences_update() -> None:
    calls = []

    def send(method, url, **kwargs):
        path = url.split("/api/v1/", 1)[1]
        calls.append((method, path, kwargs.get("json")))
        if method == "PATCH" and path == "profile":
            return _resp(kwargs["json"])
        if method == "DELETE" and path == "profile/avatar":
            return _resp({"ok": True})
        return _resp({"detail": "Not found"}, 404)

    with patch("requests.request", send):
        ui = AppTest.from_file(str(PAGES / "8_Profile.py"), default_timeout=45)
        ui.session_state["tokens"] = {"access_token": "tok", "refresh_token": "ref"}
        ui.session_state["me"] = {
            "id": "u1",
            "name": "Asha",
            "email": "asha@example.org",
            "role": "user",
            "preferences": {"language": "English", "beginner": False},
        }
        ui.run()
        assert not ui.exception
        next(t for t in ui.text_input if t.label == "Display name").set_value("Asha Rao")
        next(s for s in ui.selectbox if s.label == "Default answer language").set_value("Hindi")
        next(t for t in ui.toggle if t.label.startswith("Explain like")).set_value(True)
        _btn(ui, "Save profile").click().run()
        assert not ui.exception
        assert any("Profile updated." in s.value for s in ui.success)
        assert (
            "PATCH",
            "profile",
            {
                "name": "Asha Rao",
                "preferences": {"language": "Hindi", "beginner": True},
            },
        ) in calls
        assert ui.session_state["me"]["name"] == "Asha Rao"
        assert ui.session_state["me"]["preferences"]["language"] == "Hindi"
