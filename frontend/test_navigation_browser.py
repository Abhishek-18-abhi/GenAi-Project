"""Opt-in Chrome smoke test for native Streamlit navigation at phone width."""

import json
import os
import shutil
import socket
import subprocess
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.error import URLError
from urllib.request import urlopen

import pytest

pytestmark = pytest.mark.skipif(
    os.getenv("RUN_STREAMLIT_BROWSER_TEST") != "1",
    reason="Set RUN_STREAMLIT_BROWSER_TEST=1 to run the local Chrome smoke test",
)

# The temporary app uses only these synthetic responses and never contacts an API.
HARNESS = """
import runpy
import streamlit as st
st.session_state.setdefault("tokens", {"access_token": "fixture", "refresh_token": "fixture"})
runpy.run_path("application.py", run_name="__main__")
"""


def fixture_responses():
    plan = {
        "name": "Free",
        "period_end": "2027-01-01",
        "documents_processed": 0,
        "monthly_documents": 10,
        "questions_asked": 0,
        "monthly_questions": 30,
        "max_mb": 10,
        "max_pages": 100,
        "pages_processed": 0,
        "tokens_used": 0,
        "monthly_tokens": 100000,
        "stored_mb": 100,
        "summaries_daily": 5,
        "monthly_cents": 100,
        "active": True,
    }
    return {
        "auth/security-status": {"privacy_prefs": {}, "retention_days": None},
        "auth/me": {
            "id": "fixture",
            "name": "Test Admin",
            "email": "admin@example.org",
            "role": "admin",
        },
        "usage": {
            "usage": plan,
            "plans": [plan],
            "subscription": {},
            "billing_enabled": False,
            "activity": {
                "storage_bytes": 0,
                "budget_tokens": 0,
                "budget_micros": 0,
                "summaries_today": 0,
            },
            "history": [],
        },
        "documents": [],
        "folders?kind=document": [],
        "dashboard": {
            "stats": {"documents": 0, "pages": 0, "questions": 0, "storage_bytes": 0},
            "recent_documents": [],
            "favorites": [],
            "continue_reading": [],
            "recent_conversations": [],
        },
        "notifications": [],
        "chat": [],
        "messages/saved": [],
        "study/overview": {
            "due_flashcards": 0,
            "avg_exam_score": None,
            "streak_days": 0,
            "weak_topics": [],
            "achievements": [],
            "materials": [],
        },
        "study/materials": [],
        "study/exams/attempts": [],
        "study/flashcards?due_only=true": [],
        "study/plans": [],
        "intelligence/formats": {"ocr_languages": ["eng"]},
        "intelligence/evaluation": {
            "latency_p50_ms": 0,
            "latency_p95_ms": 0,
            "feedback": {"positive": 0, "negative": 0, "total": 0},
            "cache": {"hits": 0, "misses": 0, "hit_rate": 0.0},
            "benchmarks": [],
        },
        "workspaces": [],
        "billing/receipts?offset=0": {"items": [], "more": False},
        "admin/overview?days=30": {"users": 1},
        "admin/users?details=true&offset=0&q=": {"items": [], "more": False},
        "admin/audit?offset=0": {"items": [], "more": False},
    }


class FixtureHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        path = self.path.removeprefix("/api/v1/")
        body = json.dumps(fixture_responses()[path]).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        pass


def test_native_navigation_on_phone(tmp_path: Path) -> None:
    from playwright.sync_api import expect, sync_playwright

    frontend = Path(__file__).resolve().parent
    app_dir = tmp_path / "frontend"
    app_dir.mkdir()
    for directory in ("pages", "utils", "components", "assets"):
        shutil.copytree(
            frontend / directory,
            app_dir / directory,
            ignore=shutil.ignore_patterns("__pycache__"),
        )
    shutil.copyfile(frontend / "app.py", app_dir / "application.py")
    (app_dir / "app.py").write_text(HARNESS, encoding="utf-8")
    (tmp_path / "public").mkdir()
    for filename in ("privacy.html", "terms.html"):
        shutil.copyfile(frontend.parent / "public" / filename, tmp_path / "public" / filename)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    with (
        ThreadingHTTPServer(("127.0.0.1", 0), FixtureHandler) as api_server,
        (tmp_path / "streamlit.log").open("w+", encoding="utf-8") as log,
    ):
        server_thread = Thread(target=api_server.serve_forever, daemon=True)
        server_thread.start()
        process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "streamlit",
                "run",
                "app.py",
                "--server.headless=true",
                "--server.address=127.0.0.1",
                f"--server.port={port}",
                "--browser.gatherUsageStats=false",
            ],
            cwd=app_dir,
            stdout=log,
            stderr=subprocess.STDOUT,
            env={**os.environ, "API_URL": f"http://127.0.0.1:{api_server.server_port}"},
        )
        try:
            for _ in range(100):
                if process.poll() is not None:
                    raise RuntimeError("Streamlit exited before startup")
                try:
                    with urlopen(url + "/_stcore/health", timeout=1):
                        break
                except (URLError, TimeoutError):
                    time.sleep(0.2)
            else:
                raise RuntimeError("Streamlit did not start")
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(channel="chrome")
                try:
                    page = browser.new_page(viewport={"width": 390, "height": 844})
                    page.goto(url)
                    nav = page.get_by_test_id("stSidebarNav")
                    expect(nav).to_be_visible(timeout=30000)
                    expect(nav.get_by_role("link", name="Library", exact=True)).to_be_visible(timeout=30000)
                    destinations = {
                        "Home": "Welcome back, Test Admin",
                        "Library": "Document library",
                        "Chat": "Ask your library",
                        "Summaries": "Summaries",
                        "Study Center": "Study Center",
                        "Document tools": "Document tools",
                        "Intelligence": "Intelligence",
                        "Workspaces": "Workspaces",
                        "Plan & usage": "Plan & usage",
                        "Profile": "Profile",
                        "Privacy policy": "Privacy policy",
                    }
                    for label, heading in destinations.items():
                        if not nav.is_visible():
                            page.get_by_test_id("stSidebarCollapsedControl").click()
                        nav.get_by_role("link", name=label, exact=True).click()
                        if label == "Privacy policy":
                            expect(
                                page.get_by_text(
                                    "Local installations may store PDFs", exact=False
                                )
                            ).to_be_visible(timeout=30000)
                        else:
                            expect(
                                page.get_by_role("heading", name=heading, exact=True)
                            ).to_be_visible(timeout=30000)
                            try:
                                expect(
                                    page.get_by_test_id("stException")
                                ).to_have_count(0)
                            except AssertionError as error:
                                raise AssertionError(
                                    f"{label}: {page.get_by_test_id('stException').all_text_contents()}"
                                ) from error
                    for switch, target in [("Switch to Admin Panel", "Admin dashboard"), ("Switch to User Mode", "Welcome back, Test Admin")]:
                        if not nav.is_visible():
                            page.get_by_test_id("stSidebarCollapsedControl").click()
                        page.get_by_role("button", name=switch).click()
                        expect(page.get_by_role("heading", name=target, exact=True)).to_be_visible(timeout=30000)
                        expect(page.get_by_test_id("stException")).to_have_count(0)
                finally:
                    browser.close()
        finally:
            process.terminate()
            process.wait(timeout=10)
            api_server.shutdown()
