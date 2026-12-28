"""Run with Python Playwright against the real static files and a synthetic API."""

import argparse
import os
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pymupdf
from playwright.sync_api import expect, sync_playwright

PUBLIC = Path(__file__).resolve().parents[1] / "public"
BASE = "https://documind.test"
LONG_NAME = "Alexandria Verylongsurname With Additional Names"


def check_status(browser):
    page = browser.new_page(viewport={"width": 320, "height": 700})
    replies = iter([
        (200, {}),
        (503, {"detail": "private error text"}),
        (200, {"status": "degraded", "components": {"api": "operational", "database": "degraded"}}),
        (200, {"status": "ok", "components": {"api": "operational", "database": "operational"}}),
    ])

    def serve(route):
        path = urlsplit(route.request.url).path
        if path in ["/status.html", "/status.js", "/style.css", "/favicon.svg", "/privacy.html", "/terms.html"]:
            route.fulfill(path=PUBLIC / path[1:])
        elif path == "/api/v1/status":
            status, body = next(replies)
            route.fulfill(status=status, json=body)
        else:
            route.abort()

    page.route("**/*", serve)
    page.goto(BASE + "/status.html")
    expect(page.locator("#statusBadge")).to_have_text("Unavailable")
    for label in ("Unavailable", "Degraded", "Ok"):
        page.click("#statusRefresh")
        expect(page.locator("#statusRefresh")).to_be_enabled()
        expect(page.locator("#statusBadge")).to_have_text(label)
        expect(page.locator("body")).not_to_contain_text("private error text")
    for path in ("/status.html", "/privacy.html", "/terms.html"):
        if path != "/status.html":
            page.goto(BASE + path)
        expect(page.locator("h1")).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), path
    page.close()


def check_password_reset(browser):
    page = browser.new_page(viewport={"width": 360, "height": 780})
    email = "sample@example.org"
    password = "new password"
    requests = []

    def serve(route):
        req = route.request
        path = urlsplit(req.url).path
        if path in ["/", "/style.css", "/app.js", "/admin.js", "/favicon.svg"]:
            route.fulfill(path=PUBLIC / (path[1:] or "index.html"))
        elif path == "/api/v1/auth/google":
            route.fulfill(json={"enabled": False})
        elif path == "/api/v1/auth/forgot-password":
            assert req.method == "POST" and req.post_data_json == {"email": email}
            requests.append(path)
            route.fulfill(json={"ok": True})
        elif path == "/api/v1/auth/reset-password":
            assert req.method == "POST"
            if req.post_data_json["otp"] == "000000":
                route.fulfill(status=400, json={"detail": "That code was invalid or expired."})
                return
            assert req.post_data_json == {"email": email, "otp": "012345", "password": password}
            route.fulfill(json={"ok": True})
        else:
            route.abort()

    def toggle():
        page.fill("#pass", password)
        page.get_by_role("button", name="Show password").click()
        expect(page.locator("#pass")).to_have_attribute("type", "text")
        page.get_by_role("button", name="Hide password").click()
        expect(page.locator("#pass")).to_have_attribute("type", "password")
        expect(page.locator("#pass")).to_have_value(password)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")

    page.route("**/*", serve)
    page.goto(BASE)
    toggle()
    page.click("#switch")
    toggle()
    page.click("#switch")
    page.fill("#email", email)
    page.click("#forgot")
    page.click("#back")
    expect(page.locator("#email")).to_have_value(email)
    page.click("#forgot")
    page.click("#login button[type=submit]")
    expect(page.locator("#resetStatus")).to_contain_text("If an account")
    page.click("#again")
    expect(page.locator("#resetStatus")).to_contain_text("requested again")
    assert len(requests) == 2
    page.fill("#otp", "000000")
    toggle()
    page.click("#login button[type=submit]")
    expect(page.locator("#notice")).to_contain_text("invalid or expired")
    expect(page.locator("#pass")).to_have_value(password)
    page.fill("#otp", "012345")
    page.click("#login button[type=submit]")
    expect(page.locator("#notice")).to_contain_text("Password reset")
    expect(page.locator("#email")).to_have_value(email)
    expect(page.locator("#pass")).to_have_value("")
    page.close()


def check_navigation(page):
    titles = [
        "Dashboard",
        "Library",
        "Chat",
        "Summaries",
        "Study Center",
        "Tools",
        "Intelligence",
        "Workspaces",
        "Favorites",
        "Recent",
        "Trash",
        "Plan & usage",
        "Help & Support",
    ]
    account = page.locator("#accountButton")
    account_menu = page.locator("#accountMenu")
    # Appearance is available in Settings only.
    expect(page.locator("#themeButton")).to_have_count(0)
    expect(page.locator("#drawerTheme")).to_have_count(0)
    for width, height in [
        (320, 700),
        (375, 812),
        (390, 844),
        (768, 1024),
        (844, 390),
        (1024, 768),
        (1151, 800),
        (1280, 800),
        (1440, 900),
    ]:
        page.set_viewport_size({"width": width, "height": height})
        mobile = width < 1024
        menu = page.locator("#menuButton")
        expect(menu).to_be_visible() if mobile else expect(menu).to_be_hidden()
        if mobile:
            expect(page.get_by_role("button", name="Menu", exact=True)).to_be_visible()
            assert menu.inner_text().strip() == "☰", width
            expect(menu.locator('[aria-hidden="true"]')).to_have_text("☰")
            target = menu.bounding_box()
            assert target and target["width"] >= 44 and target["height"] >= 44, (width, target)
            menu.click()
            dialog = page.locator("#menuDialog")
            expect(dialog).to_be_visible()
            expect(menu).to_have_attribute("aria-expanded", "true")
            assert page.evaluate("getComputedStyle(document.body).overflow") == "hidden"
            expect(dialog.locator("nav button")).to_have_count(len(titles))
            assert dialog.locator("nav button").all_text_contents() == titles
            page.click("#closeMenu")
            expect(menu).to_be_focused()
            menu.click()
            page.keyboard.press("Escape")
            expect(dialog).to_be_hidden()
            expect(menu).to_be_focused()
            menu.click()
            page.mouse.click(1, 100)
            expect(dialog).to_be_hidden()
            menu.click()
            page.keyboard.press("Shift+Tab")
            assert dialog.evaluate("el => el.contains(document.activeElement)")
            page.keyboard.press("Escape")
        for title in titles:
            if mobile:
                menu.click()
                page.locator("#drawerNav").get_by_role("button", name=title, exact=True).click()
                expect(page.locator("#menuDialog")).to_be_hidden()
            else:
                page.locator("#nav").get_by_role("button", name=title, exact=True).click()
            expect(page.locator("#pageTitle")).to_have_text(title)
            expect(page.locator("#nav").get_by_role("button", name=title, exact=True, include_hidden=True)).to_have_attribute("aria-current", "page")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (width, title)
            if mobile:
                menu.click()
                expect(page.locator("#drawerNav").get_by_role("button", name=title, exact=True)).to_have_attribute("aria-current", "page")
                page.keyboard.press("Escape")
        expect(account).to_be_visible()
        account.click()
        expect(account).to_have_attribute("aria-expanded", "true")
        expect(account_menu).to_be_visible()
        expect(page.locator("#accountName")).to_have_text(LONG_NAME)
        expect(page.locator("#accountFullName")).to_have_text(LONG_NAME)
        expect(page.locator("#accountEmail")).to_have_text("sample@example.org")
        bounds = account_menu.bounding_box()
        assert bounds and bounds["x"] >= 0 and bounds["x"] + bounds["width"] <= width + 1, width
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
        page.keyboard.press("Escape")
        expect(account_menu).to_be_hidden()
        expect(account).to_be_focused()
        account.click()
        page.mouse.click(1, height - 5)
        expect(account_menu).to_be_hidden()
        account.click()
        page.locator("#accountProfile").click()
        expect(page.locator("#pageTitle")).to_have_text("Profile")
        expect(account_menu).to_be_hidden()
        expect(page.locator("#privRetentionDays")).to_have_value("45")
        expect(page.locator("#privAnalyticsOptIn")).to_be_checked()
        expect(page.locator("#secSessions")).to_contain_text("Chrome on Android")
        expect(page.locator("#secEvents")).to_contain_text("Unfamiliar device")
        if os.getenv("CAPTURE_PHASE10") and width in {390, 1440}:
            theme = "dark" if width == 390 else "light"
            page.emulate_media(color_scheme=theme)
            expect(page.locator("html")).to_have_attribute("data-theme", theme)
            expect(page.locator("#notice")).to_be_hidden(timeout=8000)
            panel = page.locator("#securityPrivacy")
            panel.evaluate("el => window.scrollBy({top:el.getBoundingClientRect().top-80,behavior:'instant'})")
            page.wait_for_timeout(450)
            page.screenshot(path=PUBLIC.parent / f"docs/screenshots/phase10-security-{theme}.png", caret="initial")
            page.emulate_media(color_scheme="light")
        if width == 320:
            page.fill("#privRetentionDays", "90")
            page.click("#privSaveBtn")
            expect(page.locator("#privStatus")).to_have_text("Privacy preferences saved.")
            expect(page.locator("#privRetentionDays")).to_have_value("90")
        expect(page.locator("#profile").get_by_role("button", name="Sign out", exact=True)).to_have_count(0)
        account.click()
        page.locator("#accountSettings").click()
        expect(page.locator("#pageTitle")).to_have_text("Settings")
        expect(page.locator('input[name="theme"][value="system"]')).to_be_visible()
        if width <= 850:
            menu.click()
            page.locator("#drawerNav").get_by_role("button", name="Chat", exact=True).click()
            page.click("#openHistory")
            expect(page.locator("#history")).to_have_attribute("role", "dialog")
            page.keyboard.press("Escape")
            expect(page.locator("#openHistory")).to_be_focused()
            page.click("#openHistory")
            page.locator(".history-overlay").click(position={"x": width - 2, "y": 100})
            expect(page.locator("#openHistory")).to_be_focused()
    # Sidebar collapse on desktop
    page.set_viewport_size({"width": 1280, "height": 800})
    toggle = page.locator("#sidebarToggle")
    toggle.click()
    expect(page.locator("#sidebar")).to_have_class("sidebar no-print collapsed")
    toggle.click()
    expect(toggle).to_have_attribute("aria-expanded", "true")
    account.click()
    page.locator("#accountSettings").click()
    page.emulate_media(color_scheme="dark")
    page.locator('input[name="theme"][value="system"]').check()
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
    page.emulate_media(color_scheme="light")
    expect(page.locator("html")).to_have_attribute("data-theme", "light")
    page.emulate_media(color_scheme="dark")
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
    page.locator('input[name="theme"][value="light"]').check()
    expect(page.locator("html")).to_have_attribute("data-theme", "light")
    page.reload()
    expect(page.locator("html")).to_have_attribute("data-theme", "light")
    page.set_viewport_size({"width": 390, "height": 844})
    account.click()
    page.locator("#accountSettings").click()
    page.locator('input[name="theme"][value="dark"]').check()
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
    page.reload()
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
    account.click()
    page.locator("#accountSignOut").click()
    expect(page.locator("#login")).to_be_visible()


def check(browser, navigation_only=False):
    page = browser.new_page()
    updated = "### Borrowing rules\n- **Updated** loan period is 21 days.\n<em>Plain text</em>"
    calls = []
    questions = []
    page_requests = []
    test_checkout_requests = []
    billing_mutations = []
    contact_requests = []
    inquiries = []
    grants = []
    account_actions = []
    complimentary = False
    user = {
        "id": "u1", "role": "user", "name": "<em>Sample</em>", "email": "sample+team@example.org",
        "plan": "Free", "complimentary": False, "can_grant": True, "verified": True,
    }
    email = "sample@example.org"
    threads = [{"id": "a", "title": "First question", "document_id": None, "is_pinned": False, "folder_id": None}]
    folders = [{"id": "f1", "name": "Research", "kind": "document", "parent_id": None}]
    chat_folders = []
    annotations = []
    announcements = []
    promoted = []
    verified_passwords = []
    published_plans = []
    notifications = [
        {"id": "n1", "title": "Sample.pdf indexed", "body": "Ready for Q&A", "is_read": False, "created_at": "2026-01-01T12:00:00Z"}
    ]
    sample_doc = {
        "id": "sample",
        "filename": "Sample.pdf",
        "status": "ready",
        "page_count": 1,
        "created_at": "2026-01-01",
        "is_favorite": False,
        "category": "report",
        "tags": ["finance"],
        "folder_id": None,
        "last_page": 1,
        "deleted_at": None,
    }
    trashed_docs = []
    profile_state = {
        "id": "self",
        "role": "user",
        "name": LONG_NAME if navigation_only else "Sample",
        "email": email,
        "preferences": {"language": "English", "beginner": False},
    }
    msg_state = {
        "id": "m1",
        "role": "assistant",
        "content": "Beside the gate [1].\n\n| Key | Value |\n| --- | --- |\n| Gate | North |\n\n<b>Safe</b>"
                   "\n\n$E=mc^2$ and \\(x_{12}=\\frac{1}{2}\\). $<i>Safe</i>$"
                   "\n\nCosts $5 to $10.",
        "is_saved": False,
        "feedback": None,
        "latency_ms": 1400,
        "citations": [
            {
                "document": "Sample.pdf",
                "document_id": "sample",
                "chunk_id": "chunk",
                "page": 1,
                "number": 1,
                "offset": 5,
                "snippet": "The box is beside the gate.",
            }
        ],
    }
    open_calls = []
    study_materials = [
        {
            "id": "sm1",
            "title": "Sample Study Notes",
            "kind": "notes",
            "document_name": "Sample.pdf",
            "content": {"sections": [{"heading": "Key Points", "bullets": ["Gate is on the north side."]}]},
            "created_at": "2026-01-01",
        }
    ]
    study_flashcards = [
        {
            "id": "fc1",
            "prompt": "Where is the box located?",
            "answer": "Beside the gate.",
            "evidence": "The box is beside the gate.",
            "page": 1,
            "due_at": "2026-01-01T00:00:00Z",
        }
    ]
    study_exams = []
    study_plans = []
    study_reviews = []
    sample_doc_v2 = {
        "id": "sample2",
        "filename": "Sample-v2.pdf",
        "status": "ready",
        "page_count": 2,
        "created_at": "2026-01-05",
        "is_favorite": False,
        "category": "report",
        "tags": ["finance"],
        "folder_id": None,
        "last_page": 1,
        "deleted_at": None,
    }

    audit_entries = []
    platform_state = {
        "maintenance_mode": False,
        "announcement": "Scheduled maintenance Sunday 02:00 UTC.",
        "feature_flags": {"study_center": True, "intelligence_hub": True},
        "max_upload_mb": 25,
    }
    tickets_state = [
        {
            "id": "t1",
            "subject": "Upload timeout on large scan", "sla_age": "26h",
            "email": "sample+ticket@example.org",
            "message": "A 45 MB PDF timed out during upload.",
            "status": "open",
            "admin_note": "",
            "created_at": "2026-01-03T10:00:00Z",
        }
    ]
    ws_comments = [
        {
            "id": "c1",
            "author_name": "Sample",
            "author_email": email,
            "body": "Please review @teammate@example.org",
            "document_id": "sample",
            "created_at": "2026-01-02T09:00:00Z",
        }
    ]
    ws_activity = [
        {
            "id": "ev1",
            "action": "document.shared",
            "actor_email": email,
            "summary": "Shared Sample.pdf",
            "created_at": "2026-01-02T08:00:00Z",
        }
    ]
    ws_members = [
        {"user_id": "m1", "email": "teammate@example.org", "accepted": True, "role": "editor"}
    ]
    ws_docs = [
        {"id": "sample", "filename": "Sample.pdf", "page_count": 1, "approval_status": "pending", "department": "Operations", "minimum_role": "editor"}
    ]
    def serve(route):
        req = route.request
        parsed = urlsplit(req.url)
        path = parsed.path
        qs = parse_qs(parsed.query, keep_blank_values=True)
        if path in ["/", "/style.css", "/app.js", "/admin.js", "/favicon.svg"]:
            route.fulfill(path=PUBLIC / (path[1:] or "index.html"))
            return
        name = path.removeprefix("/api/v1/")
        if name.startswith("billing/") and name != "billing/receipts":
            billing_mutations.append((req.method, name))
        if name.startswith("billing/test-checkout"):
            test_checkout_requests.append(name)
        if name == "account/privacy":
            assert req.method == "PATCH"
            assert req.post_data_json == {
                "retention_days": 90,
                "privacy_prefs": {"essential_only": False, "analytics_opt_in": True, "product_emails": False},
            }
            route.fulfill(json={"ok": True, **req.post_data_json})
            return
        fixtures = {
            "auth/security-status": {
                "mfa_guidance": "Google 2-Step Verification protects Google sign-in only. It does not protect password sign-in.",
                "mfa_supported": False, "privacy_prefs": {"essential_only": False, "analytics_opt_in": True},
                "retention_days": 45,
            },
            "auth/sessions": {"items": [{"id": "fixture-id", "label": "Chrome on Android", "is_current": True, "ip_hint": "203.0.113.*", "last_used_at": "2026-12-26T09:00:00Z"}]},
            "auth/security-events": {"items": [{"event_type": "login.unfamiliar", "summary": "Unfamiliar device"}]},
            "auth/me": ({**profile_state, "role": "admin", "admin_role": "owner"} if req.frame.page is admin_page else profile_state),
            "dashboard": {
                "greeting_name": "Alexandria" if navigation_only else "Sample",
                "stats": {"documents": 1, "pages": 1, "questions": 1, "storage_bytes": 204800, "favorites": 0, "trashed": 0, "unread_notifications": 1},
                "usage": {
                    "documents_processed": 1,
                    "monthly_documents": 10,
                    "questions_asked": 1,
                    "monthly_questions": 5,
                    "storage_bytes": 204800,
                    "stored_mb": 50,
                    "tokens_used": 1200,
                    "monthly_tokens": 50000,
                },
                "continue_reading": sample_doc,
                "favorites": [sample_doc] if sample_doc["is_favorite"] else [],
                "recent_documents": [sample_doc],
                "recent_conversations": threads,
            },
            "admin": {"users": 1, "open_inquiries": len(inquiries)},
            "admin/health": {"status": "ok", "runtime_role": {"role": "documind_app", "superuser": False, "bypassrls": False, "owned_tenant_tables": []}},
            "admin/audit": {"items": audit_entries, "more": False},
            "admin/costs": {"items": [], "more": False},
            "admin/inquiries": {"items": inquiries, "more": False, "open_count": sum(1 for i in inquiries if not i["handled"])},
            "billing/receipts": {"items": [], "more": False},
            "usage": {
                "plans": [
                    {"name": "Free", "active": True, "monthly_documents": 10, "max_pages": 100, "max_mb": 10, "monthly_questions": 5},
                    {"name": "Pro", "active": True, "monthly_documents": 30, "max_pages": 100, "max_mb": 50, "monthly_questions": 100},
                    {"name": "Team", "active": False, "monthly_documents": 0, "max_pages": 0, "max_mb": 0, "monthly_questions": 0},
                ], "subscription": {}, "activity": {"storage_bytes": 204800, "budget_tokens": 1200}, "history": [],
                "billing_enabled": False,
                "usage": {
                    "documents_processed": 1,
                    "pages_processed": 1,
                    "monthly_documents": 10,
                    "questions_asked": 1,
                    "name": "Free",
                    "period_end": "2026-02-01",
                    "max_pages": 100,
                    "max_mb": 10,
                    "stored_mb": 50,
                    "monthly_tokens": 50000,
                }
            },
            "chat": threads,
            "chat/a": [
                {"id": "u0", "role": "user", "content": "First question", "citations": []},
                msg_state,
            ],
        }
        if name == "documents":
            if qs.get("trashed") == ["true"]:
                route.fulfill(json=trashed_docs)
            else:
                route.fulfill(json=[] if sample_doc["deleted_at"] else [sample_doc, sample_doc_v2])
        elif name == "documents/sample" and req.method == "PATCH":
            sample_doc.update(req.post_data_json)
            route.fulfill(json=sample_doc)
        elif name == "documents/sample/trash" and req.method == "POST":
            sample_doc["deleted_at"] = "2026-01-02T00:00:00Z"
            trashed_docs[:] = [sample_doc]
            route.fulfill(json={"id": "sample", "deleted_at": sample_doc["deleted_at"], "retention_days": 30})
        elif name == "documents/sample" and req.method == "DELETE":
            trashed_docs.clear()
            route.fulfill(json={"ok": True})
        elif name == "documents/sample/restore" and req.method == "POST":
            sample_doc["deleted_at"] = None
            trashed_docs.clear()
            route.fulfill(json={"ok": True})
        elif name == "documents/sample/open" and req.method == "POST":
            open_calls.append(req.post_data_json)
            route.fulfill(json={"ok": True})
        elif name == "documents/sample/search":
            route.fulfill(json=[{"page_number": 1, "snippet": "The box is beside the gate."}])
        elif name == "folders":
            if req.method == "POST":
                body = req.post_data_json
                created = {"id": f"f{len(folders) + len(chat_folders) + 2}", **body}
                if body.get("kind") == "chat":
                    chat_folders.append(created)
                else:
                    folders.append(created)
                route.fulfill(json=created)
            else:
                kind = qs.get("kind", ["document"])[0]
                route.fulfill(json=chat_folders if kind == "chat" else folders)
        elif name.startswith("folders/") and req.method == "DELETE":
            fid = name.split("/", 1)[1]
            folders[:] = [f for f in folders if f["id"] != fid]
            chat_folders[:] = [f for f in chat_folders if f["id"] != fid]
            route.fulfill(json={"ok": True})
        elif name == "admin/notifications":
            assert req.frame.page is admin_page
            route.fulfill(json={"open_tickets": 3, "new_tickets": 1, "open_inquiries": 2, "total": 5})
        elif name == "notifications":
            unread = sum(1 for n in notifications if not n["is_read"])
            route.fulfill(json={"items": notifications, "unread_count": unread})
        elif name == "notifications/read-all" and req.method == "POST":
            for n in notifications:
                n["is_read"] = True
            route.fulfill(json={"ok": True})
        elif name.startswith("notifications/") and name.endswith("/read") and req.method == "PATCH":
            nid = name.split("/")[1]
            for n in notifications:
                if n["id"] == nid:
                    n["is_read"] = True
            route.fulfill(json={"ok": True})
        elif name == "search":
            route.fulfill(json={
                "documents": [sample_doc],
                "conversations": threads,
                "folders": folders,
                "annotations": annotations,
            })
        elif name == "annotations":
            if req.method == "POST":
                body = req.post_data_json
                assert "page_number" in body and body["kind"] in ("note", "bookmark", "saved_passage")
                created = {"id": f"an{len(annotations) + 1}", **body}
                annotations.append(created)
                route.fulfill(status=201, json=created)
            else:
                route.fulfill(json=annotations)
        elif name.startswith("annotations/") and req.method == "DELETE":
            aid = name.split("/", 1)[1]
            annotations[:] = [a for a in annotations if a["id"] != aid]
            route.fulfill(json={"ok": True})
        elif name == "messages/saved":
            route.fulfill(json=[msg_state] if msg_state["is_saved"] else [])
        elif name == "messages/m1" and req.method == "PATCH":
            body = req.post_data_json
            if "feedback" in body:
                assert body["feedback"] in ("up", "down", None)
            msg_state.update(body)
            route.fulfill(json=msg_state)
        elif name == "study/overview":
            avg = round(sum(100 * e["score"] / e["total"] for e in study_exams) / len(study_exams)) if study_exams else 82
            route.fulfill(json={
                "due_cards": len(study_flashcards),
                "due_flashcards": len(study_flashcards),
                "exams_count": len(study_exams) or 1,
                "avg_exam_score": avg,
                "average_exam_score": avg,
                "streak_days": 4,
                "active_plans": study_plans,
                "achievements": [
                    {"title": "First Quiz", "earned": True, "progress": 1, "target": 1},
                    {"title": "Consistent Reader", "earned": True, "progress": 4, "target": 4},
                ],
                "badges": ["First Quiz", "Consistent Reader"],
                "weak_topics": ["Gate Geometry"],
                "recommended_next": {
                    "label": "Review due flashcards",
                    "reason": "Stay ahead of your spaced-repetition queue.",
                    "action": "review_flashcards",
                },
                "recommended_action": {
                    "title": "Review due flashcards",
                    "detail": "Stay ahead of your spaced-repetition queue.",
                    "tab": "flashcards",
                },
                "recent_materials": [{k: v for k, v in item.items() if k != "content"} for item in study_materials],
            })
        elif name == "study/materials":
            route.fulfill(json=study_materials)
        elif name.startswith("study/materials/") and req.method == "DELETE":
            mid = name.split("/")[-1]
            study_materials[:] = [m for m in study_materials if m["id"] != mid]
            route.fulfill(json={"ok": True})
        elif name == "study/generate" and req.method == "POST":
            body = req.post_data_json
            assert body["document_id"] and body["kind"] in ("mindmap", "marks", "notes", "revision")
            if body["kind"] == "revision":
                route.fulfill(json={
                    "title": "Revision", "kind": "revision",
                    "content": {"important_questions": [{
                        "question": "Where is the gate?", "page_number": 1,
                        "evidence": "On the north side.", "frequency": 2, "topic": "Gate",
                    }]},
                })
            elif body["kind"] == "mindmap":
                route.fulfill(json={
                    "title": "Sample Mind Map", "kind": "mindmap",
                    "content": {
                        "label": "Sample Map", "page": 1,
                        "children": [
                            {"label": "Location", "children": [{"label": "Beside the gate", "page": 1}]}
                        ],
                    },
                })
            else:
                route.fulfill(json={
                    "title": "Study guide", "kind": body["kind"],
                    "content": {"points": [{"text": "Beside the gate.", "page_number": 1}]},
                })
        elif name == "study/syllabus-map" and req.method == "POST":
            body = req.post_data_json
            assert body["reference_document_ids"] and body["syllabus_document_id"] not in body["reference_document_ids"]
            route.fulfill(json={"content": {
                "topics": [
                    {"topic": "Gate Location", "status": "covered", "matches": [{"filename": "Sample.pdf", "page_number": 1}]},
                    {"topic": "Lock Mechanism", "status": "partial", "matches": []},
                    {"topic": "Alarm System", "status": "missing", "matches": []},
                ]
            }})
        elif name == "study/pyq-analyze" and req.method == "POST":
            assert req.post_data_json["paper_document_ids"]
            route.fulfill(json={"content": {
                "disclaimer": "Historical pattern analysis only; never guarantees future exam questions.",
                "topics": [
                    {"topic": "Gate Location", "frequency": 4, "priority": "high"},
                    {"topic": "Storage Rules", "frequency": 2, "priority": "medium"},
                ],
                "clusters": [{"question": "Describe where the box is placed.", "frequency": 3,
                              "occurrences": [{"filename": "Sample.pdf", "page_number": 1}]}],
            }})
        elif name == "study/exams/attempts":
            route.fulfill(json=study_exams)
        elif name == "study/exams/generate" and req.method == "POST":
            body = req.post_data_json
            assert body["count"] == 5 and body["mode"] in ("mcq", "viva", "short")
            route.fulfill(json={
                "exam_id": "exam-" + body["mode"],
                "title": "Sample Mock Exam",
                "time_limit_minutes": body["time_limit_minutes"],
                "questions": [
                    {
                        "id": "q1",
                        "prompt": "Where is the box?",
                        "topic": "Gate Location",
                        "page_number": 1,
                        "choices": ["Beside the gate", "Inside the hall"] if body["mode"] == "mcq" else [],
                    }
                ],
            })
        elif name == "study/exams/submit" and req.method == "POST":
            body = req.post_data_json
            assert set(body) == {"exam_id", "answers"}
            if body["exam_id"] == "exam-short":
                route.fulfill(status=410, json={"detail": "Expired."})
                return
            mode = body["exam_id"].removeprefix("exam-")
            assert mode in ("mcq", "viva")
            assert body["answers"]["q1"] == "Beside the gate"
            attempt = {
                "id": "att1",
                "title": "Sample Mock Exam",
                "document_id": "sample",
                "created_at": "2026-01-02",
                "mode": mode,
                "score": 1,
                "total": 1,
                "weak_topics": [],
            }
            study_exams.insert(0, attempt)
            route.fulfill(json={
                **attempt,
                "results": [{
                    "id": "q1", "correct": True, "score": 1,
                    "rubric": "Exact match." if mode == "mcq" else "Keyword overlap.",
                    "given": body["answers"]["q1"], "expected": "Beside the gate",
                    "explanation": "The box is beside the gate.", "page_number": 1,
                }],
            })
        elif name == "study/flashcards":
            route.fulfill(json=study_flashcards)
        elif name == "study/flashcards/generate" and req.method == "POST":
            route.fulfill(json={"cards": [], "created": 0})
        elif name.startswith("study/flashcards/") and name.endswith("/review") and req.method == "POST":
            body = req.post_data_json
            study_reviews.append(body)
            route.fulfill(json={"due_at": "2026-01-10T00:00:00Z", "interval_days": 9})
        elif name == "study/plans":
            if req.method == "POST":
                body = req.post_data_json
                assert body["topics"] == ["OSI Model", "TCP/IP"]
                plan = {
                    "id": f"pl{len(study_plans) + 1}",
                    "subject": body["subject"],
                    "exam_date": body["exam_date"],
                    "daily_goal_minutes": body["daily_goal_minutes"],
                    "topics": body["topics"],
                    "completed_topics": [],
                    "schedule": [{"date": "2099-05-14", "topics": body["topics"][:2]}],
                }
                study_plans.append(plan)
                route.fulfill(json=plan)
            else:
                route.fulfill(json=study_plans)
        elif name.startswith("study/plans/") and req.method == "PATCH":
            pid = name.split("/")[-1]
            body = req.post_data_json
            assert body["completed_topics"] == ["OSI Model"]
            for p in study_plans:
                if p["id"] == pid:
                    p.update(body)
                    route.fulfill(json=p)
                    return
            route.fulfill(status=404, json={"detail": "Not found"})
        elif name == "intelligence/pages/sample/1" and req.method == "GET":
            route.fulfill(json={"page_number": 1, "content": "The box is beside the gate.",
                                "source_format": "pdf", "page_count": 1})
        elif name == "intelligence/import-format" and req.method == "POST":
            route.fulfill(status=201, json={"id": "imp1", "filename": "notes.md", "source_format": "md", "duplicate": True,
                                            "page_count": 1, "size_bytes": 120, "status": "ready"})
        elif name == "intelligence/import-url" and req.method == "POST":
            assert req.post_data_json["url"].startswith("https://")
            route.fulfill(status=201, json={"id": "url1", "filename": "example.org.html", "source_format": "url",
                                            "page_count": 1, "size_bytes": 240, "status": "ready"})
        elif name == "intelligence/entities" and req.method == "POST":
            assert req.post_data_json == {"document_id": "sample"}
            route.fulfill(json={
                "document_id": "sample", "filename": "Sample.pdf",
                "fields": [{"field": "Gate code", "value": "A-7", "page_number": 1}], "truncated": True,
                "dates": [{"value": "2026-01-01", "page_number": 1}],
                "figures": [{"value": "42%", "page_number": 1}],
                "entities": [{"value": "North Gate", "page_number": 1}],
                "emails": [], "codes": [],
                "definitions": [{"term": "Box", "definition": "Storage container beside the gate.", "page_number": 1}],
                "equations": [{"expression": "E = mc^2", "page_number": 1}],
            })
        elif name == "intelligence/prompts/sample":
            route.fulfill(json={"document_id": "sample", "filename": "Sample.pdf",
                                "prompts": ["Summarize the gate location.", "List all dates in this document."]})
        elif name in {"intelligence/compare-matrix", "intelligence/conflicts", "intelligence/cross-summary",
                      "intelligence/version-diff"} and req.method == "POST":
            docs = [{"document_id": doc["id"], "filename": doc["filename"]} for doc in (sample_doc, sample_doc_v2)]
            docs[1].update(filename="Gates.pptx", source_format="pptx")
            gates = [dict(doc, value=gate, page_number=1, present=True)
                     for doc, gate in zip(docs, ["North gate", "South gate"])]
            boxes = [dict(doc, value="Box", page_number=1, present=True) for doc in docs]
            if name == "intelligence/version-diff":
                assert req.post_data_json == {"left_id": "sample", "right_id": "sample2"}
                route.fulfill(json={
                    "left": docs[0], "right": docs[1], "change_ratio": 0.4,
                    "added": [{"line": "Box is beside the south gate.", "page_number": 1}],
                    "removed": [{"line": "Box is beside the north gate.", "page_number": 1}],
                    "added_count": 1, "removed_count": 1, "unchanged_count": 3,
                    "summary": "1 added, 1 removed, 3 unchanged (40.0% changed).",
                })
                return
            assert req.post_data_json == {"document_ids": ["sample", "sample2"]}
            if name == "intelligence/compare-matrix":
                route.fulfill(json={"documents": docs, "fields": [
                    {"field": "Gate location", "status": "differs", "values": gates},
                    {"field": "Container", "status": "matches", "values": boxes},
                ], "summary": {"total_fields": 2, "shared_fields": 2, "differing_fields": 1}})
            elif name == "intelligence/conflicts":
                route.fulfill(json={
                    "conflicts": [{"field": "Gate location", "kind": "candidate_contradiction", "values": gates}],
                    "agreements": [{"field": "Container", "kind": "agreement", "value": "Box", "citations": boxes}],
                    "summary": {"conflict_count": 1, "agreement_count": 1},
                })
            else:
                route.fulfill(json={"documents_count": 2, "summary_points": [{
                    "text": "Gate location varies across documents: North gate [Sample.pdf:p1]; South gate [Sample-v2.pdf:p1].",
                    "kind": "differs",
                    "citations": [dict(doc, page_number=1, tag=f"[{doc['filename']}:p1]") for doc in docs],
                }], "disclaimer": "Extractive synthesis assembled directly from uploaded document text."})
        elif name == "intelligence/evaluation":
            route.fulfill(json={
                "historical_benchmarks": {
                    "source": "historical_baseline",
                    "full_104": {"hit_at_1": "73/78 (93.6%)", "citation_accuracy": "71/77 (92.2%)",
                                 "citation_coverage": "71/78 (91.0%)", "answer_evidence_match": "71/78 (91.0%)",
                                 "not_found_accuracy": "22/26 (84.6%)"},
                    "holdout_56": {"hit_at_1": "37/42 (88.1%)", "citation_accuracy": "35/41 (85.4%)",
                                   "citation_coverage": "35/42 (83.3%)", "answer_evidence_match": "35/42 (83.3%)",
                                   "not_found_accuracy": "10/14 (71.4%)"},
                    "real_pdf_checks": {"original_checks": "10/10", "additional_layout_checks": "15/15"},
                },
                "live_feedback": {"scope": "user", "up": 12, "down": 2},
                "feedback_trend": [{"date": "2026-04-02", "up": 1, "down": 0}],
                "resources": {"documents": 2, "pages": 4, "chunks": 8, "source_bytes": 2134},
                "comparison": [{"pipeline": "Test retrieval", "hit_at_1": "75.0%",
                                "citation_accuracy": "85.1%", "not_found_accuracy": "69.2%"}],
                "model_note": "Synthetic benchmark for QA.",
                "latency_ms": {"p50": 420, "p95": 1150},
                "cache": {"size": 18, "max_size": 100, "ttl_seconds": 300, "hits": 34, "misses": 9, "hit_rate": 0.7907},
            })
        elif name == "profile" and req.method == "PATCH":
            profile_state.update(req.post_data_json)
            route.fulfill(json=profile_state)
        elif name == "profile/avatar":
            route.fulfill(status=404, json={"detail": "No avatar"})
        elif navigation_only and name == "workspaces":
            route.fulfill(json=[])
        elif name == "platform/banner":
            route.fulfill(json={"announcement": platform_state["announcement"]})
        elif name == "workspaces" and req.method == "GET":
            route.fulfill(json=[{"id": "w1", "name": "Ops Team", "owned": True, "accepted": True, "owner": "Sample"}])
        elif name == "workspaces/w1" and req.method == "GET":
            route.fulfill(json={
                "id": "w1",
                "name": "Ops Team",
                "owned": True,
                "role": "owner",
                "department": "Operations",
                "documents": ws_docs,
                "members": ws_members,
            })
        elif name == "workspaces/w1/usage":
            route.fulfill(json={"active_members": 2, "reads": 8, "searches": 4, "posts": 3})
        elif name == "workspaces/w1/knowledge":
            assert qs == {"q": ["quartz"], "department": ["Operations"]}
            route.fulfill(json={"items": [{"document_id": "sample", "page_number": 1, "excerpt": "A quartz specimen"}]})
        elif name == "workspaces/w1/documents/sample/permissions" and req.method == "PATCH":
            ws_docs[0].update(req.post_data_json)
            route.fulfill(json={"document_id": "sample"})
        elif name == "workspaces/w1/comments" and req.method == "GET":
            route.fulfill(json={"items": ws_comments})
        elif name == "workspaces/w1/comments" and req.method == "POST":
            body = req.post_data_json
            item = {
                "id": f"c{len(ws_comments) + 1}",
                "kind": body.get("kind"),
                "page_number": body.get("page_number"),
                "parent_id": body.get("parent_id"),
                "author_name": "Sample",
                "author_email": email,
                "body": body["body"],
                "document_id": body.get("document_id"),
                "created_at": "2026-01-04T10:00:00Z",
            }
            ws_comments.append(item)
            ws_activity.insert(0, {
                "id": f"ev{len(ws_activity) + 1}",
                "action": "comment.created",
                "actor_email": email,
                "summary": "Posted a comment",
                "created_at": "2026-01-04T10:00:00Z",
            })
            route.fulfill(status=201, json={"ok": True, "comment": item})
        elif name == "workspaces/w1/activity":
            route.fulfill(json={"items": ws_activity, "more": False})
        elif name == "workspaces/w1/members/m1/role" and req.method == "PATCH":
            ws_members[0]["role"] = req.post_data_json["role"]
            route.fulfill(json={"ok": True, "member": ws_members[0]})
        elif name == "workspaces/w1/documents/sample/approval" and req.method == "PATCH":
            ws_docs[0]["approval_status"] = req.post_data_json["status"]
            route.fulfill(json={"ok": True, "document": ws_docs[0]})
        elif name == "workspaces/w1/transfer" and req.method == "POST":
            assert req.post_data_json == {"new_owner_id": "m1", "confirm": "TRANSFER"}
            route.fulfill(json={"ok": True, "workspace_id": "w1", "new_owner_id": "m1"})
        elif name == "admin/dashboard/kpis":
            if "start" in qs:
                assert qs == {"start": ["2026-01-01"], "end": ["2026-01-03"]}
            def metric(current, previous):
                return {"current": current, "previous": previous,
                        "delta_pct": round(100 * (current - previous) / previous, 2)}

            def series(counts):
                return [{"date": f"2026-01-0{day}", "count": count}
                        for day, count in enumerate(counts, 1)]

            route.fulfill(json={
                "billing_enabled": False,
                "kpis": {
                    "registered_users": metric(18, 15), "new_registrations": metric(3, 2),
                    "dau": metric(9, 8), "wau": metric(12, 11), "mau": metric(16, 14),
                    "activation_rate": metric(67, 62), "documents_uploaded": metric(84, 70),
                    "questions_asked": metric(215, 205), "open_tickets": 1,
                    "oldest_ticket_age_hours": 26, "ticket_first_response_hours": 1.5,
                    "plan_distribution": {"Free": 12, "Pro": 5, "Business": 1},
                    "inquiries_by_status": {"New": 1},
                },
                "needs_attention": {"tickets_over_24h": {"count": 1, "items": [
                    {"id": "t1", "subject": tickets_state[0]["subject"], "age_hours": 26, "priority": "normal"},
                ]}},
                "series": {"registrations": series([0, 1, 2]), "active_users": series([7, 5, 9])},
            })
        elif name == "admin/analytics":
            route.fulfill(json={
                "dau": 14,
                "mau": 82,
                "conversions": {"simulated": 9, "complimentary": 3, "paid": 5},
                "indexing": {"success": 120, "failed": 4},
                "latency_ms": {"p50": 380, "p95": 940},
            })
        elif name == "tickets":
            if req.method == "POST":
                tickets_state.append(dict(req.post_data_json, id="t2", status="open", priority="normal", created_at="2026-01-03T10:00:00Z"))
            route.fulfill(json={"items": tickets_state})
        elif name == "admin/announcements/v2":
            if req.method == "POST":
                announcements.append(dict(req.post_data_json, id="a1", active=True, archived_at=None))
            route.fulfill(json={"items": announcements})
        elif name == "admin/tickets" and req.method == "GET":
            tickets_state[0].update(user_email="sample+ticket@example.org", category="PDF upload")
            tickets_state[0].setdefault("priority", "normal")
            st = qs.get("status", ["all"])[0]
            items = tickets_state if st == "all" else [t for t in tickets_state if t["status"] == st]
            route.fulfill(json={"items": items})
        elif name == "admin/tickets/t1/workflow" and req.method == "PATCH":
            tickets_state[0].update(req.post_data_json)
            route.fulfill(json=tickets_state[0])
        elif name == "admin/platform/settings" and req.method == "GET":
            route.fulfill(json=platform_state)
        elif name == "admin/platform/settings" and req.method == "PATCH":
            platform_state.update(req.post_data_json)
            route.fulfill(json=platform_state)
        elif name == "admin/team/promote":
            assert req.method == "POST" and req.post_data_json == {"email": "candidate@example.org"}
            promoted.append({"id": "candidate", "name": "Sample Admin", "email": "candidate@example.org", "admin_role": "admin"})
            route.fulfill(json={"ok": True, "admin_role": "admin", "sessions_revoked": True})
        elif name == "admin/team":
            route.fulfill(json={"items": [
                {"id": "self", "name": "Current", "email": email, "admin_role": "owner"},
                {"id": "other", "name": "Second Owner", "email": "other@example.org", "admin_role": "owner"},
                *promoted,
            ]})
        elif name == "admin/team/candidate/revoke-admin":
            assert req.method == "POST"
            if not verified_passwords:
                route.fulfill(status=403, json={"detail": {"code": "step_up_required"}})
            else:
                promoted.clear()
                route.fulfill(json={"ok": True})
        elif name == "admin/team/sessions":
            route.fulfill(json={"items": []})
        elif name == "admin/step-up":
            assert req.post_data_json == {"password": "fixture-password"}
            verified_passwords.append(True)
            route.fulfill(json={"ok": True})
        elif name == "admin/plans/Pro/publish":
            if not verified_passwords:
                route.fulfill(status=403, json={"detail": {"code": "step_up_required"}})
                return
            published_plans.append(req.post_data_json)
            route.fulfill(json={"ok": True})
        elif name == "admin/plans/published":
            plans = [
                {"plan": "Free", "price": 0, "documents": 10, "pages": 100, "features": [], "trial_days": 7},
                {"plan": "Pro", "price": 2499, "documents": 100, "pages": 300, "features": ["branding"], "trial_days": 7},
                {"plan": "Business", "price": 20000, "documents": 1000, "pages": None, "features": ["branding"], "trial_days": 7},
            ]
            route.fulfill(json={"enforced": True, "items": [
                {"plan": plan["plan"], "config": {
                    "price_inr_monthly": plan["price"], "pages_per_pdf": plan["pages"],
                    "documents": plan["documents"], "max_file_mb": 50, "workspaces": 10,
                    "workspace_members": 20, "priority_indexing": True,
                }, "version": 1, "draft": None, "enforced": True}
                for plan in plans
            ]})
        elif name == "admin/subscriptions/overview":
            route.fulfill(json={"items": [], "more": False})
        elif name in {"admin/users/u1/revoke-sessions", "admin/users/u1/password-reset"}:
            assert req.method == "POST" and not req.post_data
            account_actions.append(name)
            route.fulfill(json={"ok": True})
        elif name == "admin/users/u1/pro-temp" and req.method == "PATCH":
            assert 1 <= req.post_data_json["days"] <= 365
            user["pro_expires_at"] = "2026-02-01T00:00:00Z"
            route.fulfill(json={"ok": True, "user": user})
        elif name == "admin/users/u1/status" and req.method == "PATCH":
            user["suspended"] = bool(req.post_data_json["suspended"])
            route.fulfill(json={"ok": True, "user": user})
        elif navigation_only and name == "auth/logout":
            route.fulfill(json={"ok": True})
        elif name == "usage" and complimentary:
            usage = fixtures["usage"]
            usage["subscription"] = {"provider": "complimentary", "status": "active"}
            usage["usage"]["name"] = "Pro"
            usage["billing_enabled"] = True
            route.fulfill(json=usage)
        elif name == "admin/users":
            params = parse_qs(urlsplit(req.url).query, keep_blank_values=True)
            query = params["q"][0]
            offset = int(params["offset"][0])
            assert offset in (0, 20)
            items = [user] if query in ("", user["email"]) else []
            if offset:
                items = [
                    {**user, "id": "u2", "role": "admin", "name": "Paid", "plan": "Pro", "can_grant": False},
                    {**user, "id": "self", "email": email, "name": "Self", "can_grant": False},
                ]
            route.fulfill(json={"items": items, "more": not query and not offset})
        elif name == "admin/users/u1/pro" and req.method == "PATCH":
            enabled = not user["complimentary"]
            assert req.post_data_json == {"enabled": enabled}
            grants.append(enabled)
            user.update(complimentary=enabled, can_grant=not enabled, plan="Pro" if enabled else "Free")
            audit_entries.insert(0, {
                "id": f"a{len(grants)}",
                "action": "pro.grant" if enabled else "pro.revoke",
                "actor_email": email,
                "created_at": "2026-01-01T12:00:00Z",
                "details": {"target_email": user["email"], "enabled": enabled, "reason": None},
            })
            route.fulfill(json={"ok": True})
        elif name == "contact" and req.method == "POST":
            contact_requests.append(req.post_data_json)
            if len(contact_requests) == 1:
                route.fulfill(status=503, json={"detail": "Please try again."})
                return
            inquiries.append({
                **req.post_data_json,
                "id": "a",
                "email": email,
                "created_at": "2026-01-01T12:00:00Z",
                "handled": False, "name": "Test Applicant", "user_id": "u1", "status": "New",
            })
            route.fulfill(json={"ok": True})
        elif name == "admin/inquiries/a/workflow" and req.method == "PATCH":
            assert req.post_data_json == {"workflow_status":"in_review","response":"Reviewing your request.","assigned_to":None,"internal_note":None}
            inquiries[0].update(req.post_data_json, status="Under review")
            route.fulfill(json={"ok": True})
        elif name == "chat/a" and req.method == "PATCH":
            body = req.post_data_json
            if "title" in body:
                assert body["title"] == "Revised"
            threads[0].update(body)
            route.fulfill(json=threads[0])
        elif name == "chat/a" and req.method == "DELETE":
            threads.clear()
            route.fulfill(json={"ok": True})
        elif name == "documents/sample/pages/1":
            params = parse_qs(urlsplit(req.url).query)
            if params != {"format": ["thumbnail"]}:
                page_requests.append(req.url)
            assert params in ({"format": ["image"]}, {"format": ["thumbnail"]}) or params == {
                "format": ["image"],
                "chunk_id": ["chunk"],
                "offset": ["5"],
                "length": ["27"],
            }, params
            with pymupdf.open() as pdf:
                p = pdf.new_page()
                p.insert_text((36, 50), "The box is beside the gate.")
                p.add_highlight_annot(p.search_for("The box is beside the gate."))
                route.fulfill(
                    body=p.get_pixmap().tobytes(),
                    content_type="image/png",
                    headers={"X-Highlighted": "1", "X-Page-Count": "1"},
                )
        elif name == "chat" and req.method == "POST":
            questions.append(req.post_data_json)
            route.fulfill(
                body='{"delta":"Beside the gate [1]."}\n{"conversation_id":"a","citations":[],"title":"Gate chat","followups":["Which gate?"]}\n',
                content_type="application/x-ndjson",
            )
        elif name == "summaries/sample":
            calls.append(req.post_data_json)
            if len(calls) == 3:
                route.fulfill(
                    status=429, json={"detail": "Daily summary limit reached."}
                )
            else:
                route.fulfill(
                    json={"text": updated if calls[-1]["regenerate"] else "Original"}
                )
        elif name in fixtures:
            route.fulfill(json=fixtures[name])
        else:
            route.abort()

    page.route("**/*", serve)
    page.add_init_script("""
    sessionStorage.setItem('session',JSON.stringify({access_token:'fixture'}));
    const fetchReal=window.fetch;
    window.fetch=async (...args)=>{
      const response=await fetchReal(...args);
      if(args[0].includes("chunk_id=")) await new Promise(resolve=>window.showHighlight=resolve);
      if(args[0].endsWith('/dashboard') && !window.releaseDocs)
        await new Promise(resolve=>window.releaseDocs=resolve);
      if(args[0].endsWith('/contact') && !window.releaseContact)
        await new Promise(resolve=>window.releaseContact=resolve);
      return response;
    }""")
    admin_page = None
    page.goto(BASE)
    page.wait_for_function("!!window.releaseDocs")
    if navigation_only:
        page.evaluate("window.releaseDocs()")
        check_navigation(page)
        page.close()
        return

    def nav(name):
        if page.locator("#menuButton").is_visible():
            page.click("#menuButton")
        page.locator("nav:visible").get_by_text(
            "Plan & usage" if name == "Plan" else name, exact=True
        ).click()

    def verify_exports(expected):
        with page.expect_download() as download:
            page.click("#md")
        assert expected in download.value.path().read_text(encoding="utf8")
        page.evaluate(
            "window.print=()=>{ window.requestedPrint=true };window.requestedPrint=false"
        )
        page.click("#pdf")
        assert page.evaluate("window.requestedPrint")
        page.emulate_media(media="print")
        printed = page.pdf()
        page.emulate_media(media="screen")
        with pymupdf.open(stream=printed, filetype="pdf") as pdf:
            content = " ".join(" ".join(p.get_text() for p in pdf).split())
            assert expected in content and "Question language" not in content
            assert "Library Chat Summaries Tools" not in content
        page.evaluate("window.dispatchEvent(new Event('afterprint'))")

        return printed

    user_page = page
    admin_page = browser.new_page(viewport={"width": 1280, "height": 720})
    admin_page.route("**/*", serve)
    admin_page.add_init_script("sessionStorage.setItem('session', JSON.stringify({access_token:'admin-fixture'}))")
    page = admin_page
    page.goto(BASE)
    expect(page.locator("#adminOverview")).to_be_visible()
    expect(page.locator("#costs, #adminHealth, #exportCostsCsv")).to_have_count(0)
    expect(page.locator("#notifBadge")).to_have_text("6")
    page.click("#notifButton")
    expect(page.locator("#notifMenu")).to_contain_text("Sample.pdf indexed")
    expect(page.locator("#notifMenu")).to_contain_text("3 open")
    expect(page.locator("#notifMenu")).to_contain_text("2 open")
    page.keyboard.press("Escape")
    user_page.evaluate("window.releaseDocs()")
    # Both roles keep their own dashboard while the delayed user fetch finishes.
    page.evaluate(
        "new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done)))"
    )
    expect(page.locator("h1")).to_have_text("Dashboard")
    expect(page.locator("#businessMetrics")).to_contain_text("Registered users")
    expect(page.locator("#businessMetrics .admin-chart-svg")).to_have_count(2)
    page.select_option("#rangeDays","custom")
    page.fill("#rangeStart","2026-01-01")
    page.fill("#rangeEnd","2026-01-03")
    with page.expect_response("**/admin/dashboard/kpis?start=2026-01-01&end=2026-01-03"):
        page.click("#businessRange button")
    expect(page.locator("#businessMetrics .admin-kpi-card").first).to_contain_text("18")
    expect(page.locator("#recentActions")).to_contain_text("No activity yet.")
    def capture_admin(name, width, height, theme):
        if not os.getenv("CAPTURE_PHASE9"):
            return
        expect(page.locator("#notice")).to_be_hidden(timeout=8000)
        original = page.viewport_size
        page.set_viewport_size({"width": width, "height": height})
        page.emulate_media(color_scheme=theme)
        expect(page.locator("html")).to_have_attribute("data-theme", theme)
        page.evaluate("window.scrollTo(0, 0)")
        page.screenshot(path=PUBLIC.parent / f"docs/screenshots/phase9-admin-{name}.png", caret="initial")
        page.set_viewport_size(original)
        page.emulate_media(color_scheme="light")

    capture_admin("dashboard", 1440, 1080, "light")
    if os.getenv("CAPTURE_ADMIN_OVERVIEW"):
        page.set_viewport_size({"width": 1440, "height": 1120})
        page.screenshot(path=PUBLIC.parent / "docs/screenshots/admin-overview.png", caret="initial")
        page.set_viewport_size({"width": 1280, "height": 720})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    expect(page.locator("nav").get_by_text("Upload", exact=True)).to_have_count(0)
    # Phase 6: Dashboard + Notifications + Ctrl+K Command Palette
    page = user_page
    expect(page.locator("h1")).to_contain_text("Welcome back")
    expect(page.locator("#resumeReading")).to_contain_text("Resume page 1")
    expect(page.locator("#dashActivity")).to_contain_text("Saved Sample Study Notes")
    expect(page.locator("#dashActivity")).to_contain_text("Sample.pdf")
    page.click("#resumeStudy")
    expect(page.locator("#studyPreview")).to_contain_text("Gate is on the north side.")
    nav("Dashboard")
    expect(page.locator("#resumeStudy")).to_be_visible()
    expect(page.locator("#notifBadge")).to_have_text("1")
    page.click("#notifButton")
    expect(page.locator("#notifMenu")).to_contain_text("Sample.pdf indexed")
    page.click("#notifReadAll")
    expect(page.locator("#notifBadge")).to_be_hidden()
    page.keyboard.press("Escape")
    page.keyboard.press("Control+k")
    expect(page.locator("#commandDialog")).to_be_visible()
    page.fill("#commandInput", "Sample")
    expect(page.locator("#commandResults")).to_contain_text("Sample.pdf")
    page.keyboard.press("Escape")
    expect(page.locator("#commandDialog")).to_be_hidden()
    # Phase 6: Library folders, favorite star, grid/list, trash notice
    nav("Library")
    expect(page.locator("#folderBar")).to_contain_text("Research")
    page.click("#viewList")
    expect(page.locator("#viewList")).to_have_attribute("aria-pressed", "true")
    page.click("#viewGrid")
    expect(page.locator("#favsample")).to_have_attribute("aria-pressed", "false")
    page.click("#favsample")
    expect(page.locator("#favsample")).to_have_attribute("aria-pressed", "true")
    nav("Favorites")
    expect(page.locator("#list")).to_contain_text("Sample.pdf")
    nav("Trash")
    expect(page.locator(".trash-notice")).to_contain_text("Items stay in Trash until you restore or permanently delete them.")
    nav("Library")
    page.click("#add")
    expect(page.locator("#fileform")).to_be_visible()
    expect(page.locator("#upload")).to_have_attribute("multiple", "")
    expect(page.locator("nav:visible .active")).to_have_text("Library")
    nav("Chat")
    page.locator(".open-thread").first.click()
    # Phase 6: Markdown table rendered safely, raw HTML escaped, feedback, save, pin, latency
    expect(page.locator("#turns table th").first).to_have_text("Key")
    expect(page.locator("#turns article.assistant b").filter(has_text="Safe")).to_have_count(0)
    expect(page.locator("#turns article.assistant")).to_contain_text("<b>Safe</b>")
    expect(page.locator("#turns [role=math] sup")).to_have_text("2")
    expect(page.locator("#turns [role=math] sub")).to_have_text("12")
    expect(page.locator("#turns [role=math]").nth(1)).to_contain_text("(1)⁄(2)")
    expect(page.locator("#turns [role=math] i")).to_have_count(0)
    expect(page.locator("#turns [role=math]").last).to_have_text("<i>Safe</i>")
    expect(page.locator("#turns")).to_contain_text("Costs $5 to $10.")
    expect(page.locator(".latency-badge")).to_contain_text("1.4s")
    page.click("#pinCurrentChat")
    expect(page.locator("#pinCurrentChat")).to_contain_text("Unpin")
    page.get_by_role("button", name="Helpful answer", exact=True).click()
    expect(page.get_by_role("button", name="Helpful answer", exact=True)).to_have_class("is-active")
    page.get_by_role("button", name="☆ Save").click()
    expect(page.get_by_role("button", name="★ Saved", exact=True)).to_be_visible()
    page.click("#savedAnswersBtn")
    expect(page.locator("#turns")).to_contain_text("DocuMind · Saved")
    page.click("#savedAnswersBtn")
    page.click("#renameChat")
    page.fill("#titleInput", "  Revised  ")
    page.click("#renameForm button[type=submit]")
    expect(page.locator("#chatTitle")).to_have_text("Revised")
    expect(page.locator(".open-thread strong")).to_contain_text("Revised")
    page.set_viewport_size({"width": 390, "height": 844})
    page.click("#openHistory")
    page.fill("#findChat", "Revised")
    page.click(".edit-thread")
    expect(page.locator("#titleInput")).to_have_value("Revised")
    page.click("#cancelRename")
    page.click("#closeHistory")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.set_viewport_size({"width": 1280, "height": 800})
    page.locator("article .citation").first.click()
    expect(page.locator("#page-number")).to_have_text("1 / 1")
    page.wait_for_function("document.getElementById('page-image').naturalWidth > 0")
    expect(page.locator("#page-state")).to_contain_text("Locating")
    page.evaluate("window.showHighlight()")
    expect(page.locator("#page-state")).to_have_text("")
    # Phase 6: Split reader presets, rotate, in-doc search, notes
    page.get_by_role("button", name="60/40").click()
    expect(page.locator("#readerWorkspace")).to_have_class("reader-workspace split-60")
    page.click("#rotate")
    expect(page.locator("#page-image")).to_have_class("rot-90")
    page.click("#text-mode")
    expect(page.locator("#page-text")).to_have_text("The box is beside the gate.")
    page.locator("#page-text").select_text()
    page.locator('[data-excerpt="Ask"]').click()
    expect(page.locator("#readerAskInput")).to_have_value('What does this mean? (page 1): "The box is beside the gate."')
    page.click("#text-mode")
    expect(page.locator("#page-image")).to_be_visible()
    page.fill("#docSearchInput", "gate")
    page.click("#docSearchForm button[type=submit]")
    expect(page.locator("#docSearchResults")).to_contain_text("beside the gate")
    page.locator("[data-side-tab='notes']").click()
    page.click("#quickBookmark")
    expect(page.locator("#annList")).to_contain_text("Bookmarked page 1")
    assert open_calls and open_calls[-1] == {"last_page": 1}
    page.click("#dismiss")
    expect(page.locator(".reader")).to_have_count(0)
    before = len(page_requests)
    page.locator("article .citation").first.click()
    page.wait_for_function("document.getElementById('page-image').naturalWidth > 0")
    expect(page.locator("#page-state")).to_have_text("")
    assert len(page_requests) == before
    page.click("#dismiss")
    verify_exports("The box is beside the gate.")
    assert not page.locator("article details").evaluate("item=>item.open")
    page.once("dialog", lambda d: d.dismiss())
    page.click("#deleteChat")
    assert threads
    page.once("dialog", lambda d: d.accept())
    page.click("#deleteChat")
    expect(page.locator("#deleteChat")).to_have_count(0)
    assert not threads
    page.get_by_text("Search English PDFs in another language").click()
    page.select_option("#sourceLang", "Spanish")
    page.fill("#translation", "Where is the box?")
    page.fill("#question", "¿Dónde está la caja?")
    page.click("#ask button")
    expect(page.locator("#suggest")).to_contain_text("Which gate?")
    expect(page.locator("#chatTitle")).to_have_text("Gate chat")
    expect(page.locator("#question")).to_have_value("")
    expect(page.locator("#question")).to_be_focused()
    assert questions[-1]["search_translation"] == "Where is the box?"
    assert questions[-1]["question_language"] == "Spanish"
    assert questions[-1]["question"] == "¿Dónde está la caja?"
    expect(page.locator("#translation")).to_have_value("")
    page.locator("#suggest button").first.click()
    expect(page.locator("#sourceLang")).to_have_value("Original")
    # Type the next question in the same task, before the streamed reply can return.
    page.locator("#ask").evaluate("""form => {
      const input = form.querySelector("input");
      input.value = "What are the main ideas?";
      form.requestSubmit();
      if (input.value || document.activeElement !== input) throw Error("Input was not reset");
      if (document.querySelector("#turns .empty")) throw Error("Empty state still visible");
      input.value = "Next question";
    }""")
    expect(page.locator("#answer")).to_have_count(0)
    expect(page.locator("#question")).to_have_value("Next question")
    nav("Summaries")
    page.click("#summarize button[type=submit]")
    expect(page.locator("#summary")).to_have_text("Original")
    for _ in range(2):
        page.once("dialog", lambda d: d.accept())
        page.click("#regenerate")
        expect(page.locator("#summary h3")).to_have_text("Borrowing rules")
        expect(page.locator("#summary strong")).to_have_text("Updated")
        expect(page.locator("#summary em")).to_have_count(0)
        expect(page.locator("#summary")).to_contain_text("<em>Plain text</em>")
    expect(page.locator("#notice")).to_contain_text("Daily summary limit reached.")
    assert [c["regenerate"] for c in calls] == [False, True, True]
    with page.expect_download() as result:
        page.click("#md")
    assert result.value.path().read_text(encoding="utf8") == updated
    if os.getenv("QA_SUMMARY_PROOF"):
        page.screenshot(path=os.environ["QA_SUMMARY_PROOF"], full_page=True)
    verify_exports("Updated")
    if os.getenv("QA_REPLAY_DIR"):
        replay = Path(os.environ["QA_REPLAY_DIR"])
        updated = (replay / "summary.md").read_text(encoding="utf8")
        page.once("dialog", lambda d: d.accept())
        page.click("#regenerate")
        expect(page.locator("#summary")).to_have_text(updated)
        (replay / "summary-recheck.pdf").write_bytes(verify_exports(updated[:25]))
    nav("Plan")
    expect(page.get_by_text("10 PDFs per month · 100 pages each", exact=False)).to_be_visible()
    expect(page.get_by_text("Current plan", exact=False)).to_be_visible()
    expect(page.get_by_text("Paid upgrades are currently unavailable.", exact=True)).to_have_count(0)
    expect(page.locator("#demoStart")).to_have_count(0)
    team = page.locator(".stat").filter(has_text="Business")
    expect(team).to_contain_text("₹20,000")
    team.get_by_role("button", name="Choose Business").click()
    expect(page.get_by_text("Business checkout", exact=False)).to_be_visible()
    page.get_by_role("button", name="Contact our team").click()
    expect(page.get_by_role("heading", name="Request Business plan access")).to_be_visible()
    expect(page.locator(".team-contact")).to_contain_text(email)
    page.click("#backPlans")
    page.set_viewport_size({"width": 360, "height": 780})
    page.click("#contactTeam")
    page.get_by_role("button", name="Contact our team").click()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    organization = "<em>Sample</em>"
    message = "We need shared access.\n<b>Can you help?</b>"
    page.fill("#organization", f" {organization} ")
    page.fill("#teamMessage", "   Short   ")
    submit = page.get_by_role("button", name="Send request")
    for size in ("0", "100001", "1.5"):
        page.fill("#teamSize", size)
        submit.click()
        assert page.locator("#teamSize").evaluate("el => !el.validity.valid")
    page.fill("#teamSize", "12")
    submit.click()
    expect(page.locator("#teamError")).to_contain_text("at least 10 characters")
    assert not contact_requests
    page.fill("#teamMessage", f" {message} ")
    submit.click()
    expect(submit).to_be_disabled()
    expect(page.locator("#teamStatus")).to_have_text("Sending message…")
    page.wait_for_function("!!window.releaseContact")
    page.evaluate("window.releaseContact()")
    expect(page.locator("#teamError")).to_have_text("Please try again.")
    expect(page.locator("#teamMessage")).to_have_value(f" {message} ")
    submit.click()
    expect(page.locator("#teamStatus")).to_contain_text("Team request sent")
    expect(submit).to_have_count(0)
    assert contact_requests == [
        {"organization": organization, "team_size": 12, "message": message}
    ] * 2
    assert not billing_mutations
    page = admin_page
    page.click("#manageUsers")
    users = page.locator("#users")
    expect(users).to_contain_text(user["name"])
    expect(users.locator("em")).to_have_count(0)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    users.get_by_text("Next").click()
    expect(users).to_contain_text("Paid")
    expect(users.get_by_text("Grant Pro")).to_have_count(0)
    expect(users.get_by_text("Revoke sessions")).to_have_count(0)
    expect(users.get_by_text("Send password reset")).to_have_count(0)
    users.get_by_text("Previous").click()
    expect(users).to_contain_text(user["name"])
    page.fill("#userQuery", "missing")
    page.click("#userSearch button")
    expect(users).to_contain_text("No matching users")
    page.fill("#userQuery", user["email"])
    page.click("#userSearch button")
    def accept_action(d):
        d.accept("" if d.type == "prompt" else None)

    page.once("dialog", lambda d: d.dismiss())
    users.get_by_text("Grant Pro").click()
    assert not grants
    for label in ("Revoke sessions", "Send password reset"):
        page.once("dialog", lambda d: d.dismiss())
        users.get_by_text(label, exact=True).click()
    assert not account_actions
    page.on("dialog", accept_action)
    try:
        for label, notice in [("Revoke sessions", "Sessions revoked."), ("Send password reset", "Password reset requested.")]:
            users.get_by_text(label, exact=True).click()
            expect(page.locator("#notice")).to_have_text(notice)
        assert account_actions == ["admin/users/u1/revoke-sessions", "admin/users/u1/password-reset"]
        users.get_by_text("Grant Pro").click()
        expect(users).to_contain_text("Complimentary")
        nav("Activity History")
        expect(page.locator("#auditLog")).to_contain_text("Granted Pro")
        with page.expect_download() as audit_dl:
            page.click("#exportAuditCsv")
        assert "pro.grant" in audit_dl.value.path().read_text(encoding="utf-8-sig")
        nav("Users")
        users.get_by_text("Revoke Pro").click()
        expect(users).to_contain_text("Free")
        nav("Activity History")
        expect(page.locator("#auditLog")).to_contain_text("Revoked Pro")
        with page.expect_download() as audit_dl2:
            page.click("#exportAuditCsv")
        assert "pro.revoke" in audit_dl2.value.path().read_text(encoding="utf-8-sig")
    finally:
        page.remove_listener("dialog", accept_action)
    assert grants == [True, False]
    page.set_viewport_size({"width": 1280, "height": 720})
    nav("Team Plan Inquiries")
    expect(page.locator("#adminInquiries h2")).to_be_visible()
    inbox = page.locator("#inquiries")
    expect(inbox).to_contain_text(organization)
    expect(inbox).to_contain_text(email)
    expect(inbox.locator("p")).to_have_text(message)
    expect(inbox.locator("em, b")).to_have_count(0)
    inbox.locator("summary").click()
    inbox.locator("select[name=status]").select_option("in_review")
    inbox.locator("textarea[name=response]").fill("Reviewing your request.")
    page.once("dialog", lambda dialog: dialog.accept())
    inbox.get_by_role("button", name="Save & notify").click()
    expect(inbox.locator(".badge").first).to_have_text("In review")
    page = user_page
    nav("Plan")
    page.click("#choosePro")
    expect(page.get_by_text("Pro checkout", exact=False)).to_be_visible()
    expect(page.get_by_text("TEST MODE — NO REAL MONEY WILL BE DEDUCTED")).to_be_visible()
    expect(page.locator("#testPayPanel input")).to_have_count(0)
    assert not billing_mutations
    page.click("#backPlans")
    expect(page.get_by_text("Pro checkout", exact=False)).to_have_count(0)
    page.click("#choosePro")
    for choice, expected in [
        ("simSuccess", "Simulated payment success."),
        ("simFailure", "Simulated payment failure."),
        ("simCancel", "Simulated payment cancellation."),
    ]:
        page.click("#" + choice)
        expect(page.locator("#demoStatus")).to_contain_text("Payment Mode is currently in Test Mode")
        expect(page.locator("#demoStatus")).to_contain_text(expected)
        expect(page.locator("#demoStatus")).to_contain_text("actual subscription remains unchanged")
    page.click("#tabUpi")
    expect(page.locator("#methodUpi")).to_contain_text("demo-sandbox@documind.test")
    page.click("#tabCard")
    expect(page.locator("#methodCard")).to_contain_text("•••• 4242")
    page.click("#backPlans")
    complimentary = True
    nav("Plan")
    expect(page.locator("#billing")).to_contain_text("complimentary Pro")
    expect(page.locator("#cancel, #upgrade, #choosePro, #simSuccess")).to_have_count(0)
    # Phase 6: Profile display name & preferences
    page.click("#accountButton")
    page.click("#accountProfile")
    page.fill("#profileName", "Updated Name")
    page.select_option("#prefLang", "Hindi")
    page.check("#prefBeginner")
    page.click("#profileForm button[type=submit]")
    expect(page.locator("#profileStatus")).to_have_text("Profile saved.")
    expect(page.locator("#accountName")).to_have_text("Updated Name")
    assert profile_state["preferences"] == {"language": "Hindi", "beginner": True}
    # Phase 7: Study Center flows
    page.set_viewport_size({"width": 1280, "height": 800})
    nav("Study Center")
    expect(page.locator("#ovDue")).to_have_text("1")
    expect(page.locator("#ovAvg")).to_have_text("82%")
    expect(page.locator("#ovStreak")).to_contain_text("4 days")
    expect(page.locator("#ovWeak")).to_contain_text("Gate Geometry")
    expect(page.locator("#ovMaterials")).to_contain_text("Sample Study Notes")
    # Notes & Guides + interactive mind map
    page.locator('[data-study-tab="notes"]').click()
    page.select_option("#studyMode", "marks")
    expect(page.locator("#studyMarksWrap")).to_be_visible()
    page.select_option("#studyMode", "mindmap")
    expect(page.locator("#studyMarksWrap")).to_be_hidden()
    page.click("#studyGenBtn")
    expect(page.locator("#mindmapTree details").first).to_be_visible()
    expect(page.locator("#mindmapTree")).to_contain_text("Beside the gate")
    expect(page.locator("#studyDownloadMd")).to_be_visible()
    page.select_option("#studyMode", "revision")
    page.click("#studyGenBtn")
    expect(page.locator("#studyGenOut")).to_contain_text("Where is the gate?")
    with page.expect_download() as revision:
        page.click("#studyDownloadMd")
    assert "On the north side. (p. 1)" in revision.value.path().read_text(encoding="utf8")
    # Syllabus Mapper & PYQ Analyzer disclaimer
    page.locator('[data-study-tab="syllabus"]').click()
    expect(page.locator("#sylref-sample")).to_have_count(0)
    page.select_option("#syllabusDocId", "sample2")
    expect(page.locator("#sylref-sample")).to_be_checked()
    page.click("#syllabusMapBtn")
    expect(page.locator("#syllabusMapOut")).to_contain_text("Covered")
    expect(page.locator("#syllabusMapOut")).to_contain_text("Partial")
    expect(page.locator("#syllabusMapOut")).to_contain_text("Missing")
    page.click("#pyqAnalyzeBtn")
    expect(page.locator("#pyqForm")).to_contain_text("never guarantees future exam questions")
    expect(page.locator("#pyqOut")).to_contain_text("Gate Location")
    expect(page.locator("#pyqOut")).to_contain_text("High")
    expect(page.locator("#pyqOut")).to_contain_text("Sample.pdf p. 1")
    # Mock Exam & Viva timer + submit
    page.locator('[data-study-tab="exams"]').click()
    page.select_option("#examMode", "mcq")
    page.click("#examStartBtn")
    expect(page.locator("#examClock")).to_contain_text(":")
    page.locator("#ans-q1-0").check()
    page.click("#examSubmitBtn")
    expect(page.locator("#examScoreCard")).to_contain_text("100%")
    expect(page.locator("#examHistory")).to_contain_text("1/1 (100%)")
    expect(page.locator("#examHistory")).to_contain_text("Average 100% · Best 100%")
    page.select_option("#examMode", "viva")
    page.click("#examStartBtn")
    page.fill("#ans-q1", "Beside the gate")
    page.click("#examSubmitBtn")
    expect(page.locator("#examStage")).to_contain_text("1/1 · Keyword overlap.")
    expect(page.locator("#examStage")).to_contain_text("The box is beside the gate. (p. 1)")
    page.select_option("#examMode", "short")
    page.click("#examStartBtn")
    page.click("#examSubmitBtn")
    expect(page.locator("#examStage")).to_contain_text("Time expired")
    expect(page.locator("#examStartBtn")).to_be_visible()
    # Flashcards SM-2 flip/rate + Study Planner create/toggle
    page.locator('[data-study-tab="flashcards"]').click()
    expect(page.locator("#fcStage")).to_contain_text("Where is the box located?")
    page.click("#fcGenBtn")
    expect(page.locator("#notice")).to_contain_text("Existing cards keep their review dates")
    page.click("#fcFlipBtn")
    expect(page.locator("#fcStage")).to_contain_text("Beside the gate.")
    page.locator('[data-sm2-rating="5"]').click()
    expect(page.locator("#notice")).to_contain_text("2026-01-10")
    assert study_reviews and study_reviews[0]["rating"] == 5
    page.fill("#planSubject", "Computer Networks")
    page.fill("#planDate", "2099-05-15")
    page.fill("#planMinutes", "45")
    page.fill("#planTopics", "OSI Model, TCP/IP")
    page.click("#planCreateBtn")
    expect(page.locator("#planList")).to_contain_text("Computer Networks")
    with page.expect_download() as calendar:
        page.click(".plan-reminder button")
    contents = calendar.value.path().read_text(encoding="utf8")
    assert "DTSTART:20990514T180000" in contents and "TRIGGER:-PT10M" in contents
    assert "DURATION:PT45M" in contents and "SUMMARY:Revise Computer Networks" in contents
    page.locator("#planList input[type='checkbox']").first.check()
    expect(page.locator("#planList")).to_contain_text("1 / 2 topics completed")
    page.locator('[data-study-tab="overview"]').click()
    expect(page.locator("#studyBody")).to_contain_text("Computer Networks · 45 min")
    # Phase 8: Intelligence Hub
    nav("Intelligence")
    expect(page.locator("#intelFormatStrip")).to_contain_text(".docx")
    expect(page.locator("#intelFormatStrip")).to_contain_text("Audio (disabled)")
    page.fill("#intelUrl", "https://example.org/article")
    page.click("#intelUrlBtn")
    expect(page.locator("#intelUrlOut")).to_contain_text("Webpage imported")
    page.set_input_files("#intelFile", {"name": "notes.md", "mimeType": "text/markdown", "buffer": b"Hello"})
    page.click("#intelUploadBtn")
    expect(page.locator("#intelUploadOut")).to_contain_text("Already in your library")
    expect(page.locator("#intelUploadOut")).to_contain_text("notes.md")
    # Entities & Equations + suggested prompts
    page.locator('[data-intel-tab="entities"]').click()
    expect(page.locator("#intelPromptsOut")).to_contain_text("Summarize the gate location.")
    page.click("#intelExtractBtn")
    expect(page.locator("#intelEntitiesOut")).to_contain_text("2026-01-01")
    expect(page.locator("#intelEntitiesOut")).to_contain_text("E = mc^2")
    expect(page.locator("#intelEntitiesOut")).to_contain_text("Gate code — A-7")
    expect(page.locator("#intelEntitiesOut")).to_contain_text("Only part")
    page.locator("#intelPromptsOut button").first.click()
    expect(page.locator("#doc")).to_have_value("sample")
    expect(page.locator("#question")).to_have_value("Summarize the gate location.")
    nav("Intelligence")
    # Compare & Conflicts
    page.locator('[data-intel-tab="compare"]').click()
    page.click("#intelMatrixBtn")
    expect(page.locator("#intelCompareOut")).to_contain_text("North gate")
    expect(page.locator("#intelCompareOut")).to_contain_text("Gates.pptx · Slide 1")
    page.click("#intelConflictsBtn")
    expect(page.locator("#intelCompareOut")).to_contain_text("Contradictions (1)")
    expect(page.locator("#intelCompareOut")).to_contain_text("Agreements (1)")
    page.click("#intelCrossBtn")
    expect(page.locator("#intelCompareOut")).to_contain_text("Gate location varies across documents")
    # Version Diff
    page.locator('[data-intel-tab="diff"]').click()
    page.click("#intelDiffBtn")
    expect(page.locator("#intelDiffOut")).to_contain_text("Change ratio: 40%")
    expect(page.locator("#intelDiffOut")).to_contain_text("south gate")
    expect(page.locator("#intelDiffOut")).to_contain_text("3 unchanged")
    # Evaluation Dashboard
    page.locator('[data-intel-tab="evaluation"]').click()
    expect(page.locator("#intelBody")).to_contain_text("Historical Offline Benchmark")
    expect(page.locator("#intelBody")).to_contain_text("Full 104 / Holdout 56")
    expect(page.locator("#intelBody")).to_contain_text("73/78 (93.6%)")
    expect(page.locator("#intelBody")).to_contain_text("10/14 (71.4%)")
    expect(page.locator("#intelBody")).to_contain_text("👍 12")
    expect(page.locator("#intelBody")).to_contain_text("10/10")
    expect(page.locator("#intelBody")).to_contain_text("15/15")
    expect(page.locator("#intelBody")).to_contain_text("420 ms")
    expect(page.locator("#intelBody")).to_contain_text("1150 ms")
    expect(page.locator("#intelBody")).to_contain_text("2026-04-02")
    expect(page.locator("#intelBody")).to_contain_text("2134")
    expect(page.locator("#intelBody")).to_contain_text("Test retrieval")
    expect(page.locator("#intelBody")).to_contain_text("Your feedback")
    expect(page.locator("#intelBody")).not_to_contain_text("Cache")
    expect(page.get_by_role("row").filter(has_text="Test retrieval").locator("td")).to_have_text(
        ["Test retrieval", "75.0%", "85.1%", "69.2%"]
    )
    expect(page.locator("#intelBody")).to_contain_text("Synthetic benchmark for QA.")
    # Phase 9: Global banner + Workspaces collaboration
    expect(page.locator("#platformBanner")).to_contain_text("Scheduled maintenance")
    nav("Workspaces")
    page.get_by_role("button", name="Open", exact=True).click()
    expect(page.locator("#wsHeaderBadges")).to_contain_text("Operations")
    expect(page.locator("#wsCommentsList")).to_contain_text("@teammate@example.org")
    expect(page.locator("#wsCommentsList .ws-inline-badge")).to_have_text("Sample.pdf")
    expect(page.locator("#wsActivityList")).to_contain_text("document.shared")
    expect(page.locator("#wsTransferPanel")).to_contain_text("Transfer Ownership")
    page.locator("#wsSettings summary").click()
    expect(page.locator("#wsUsage")).to_contain_text("8 page reads")
    page.fill("#wsQuestion", "quartz")
    page.select_option("#wsCollection", "Operations")
    page.click("#wsSearch button")
    expect(page.locator("#wsHits")).to_contain_text("A quartz specimen")
    page.select_option("#wsCommentDoc", "sample")
    page.select_option("#wsKind", "annotation")
    page.fill("#wsCommentBody", "Review the table")
    page.click("#wsCommentForm button[type=submit]")
    expect(page.locator("#wsCommentsList")).to_contain_text("annotation · Page 1")
    page.select_option("#wsKind", "comment")
    page.select_option("#wsThread", "c1")
    page.fill("#wsCommentBody", "Looks good @teammate@example.org")
    page.click("#wsCommentForm button[type=submit]")
    expect(page.locator("#wsCommentsList article article")).to_contain_text("Looks good")
    page.select_option(".ws-role-select", "admin")
    expect(page.locator("#notice")).to_contain_text("admin")
    page.get_by_role("button", name="Approve", exact=True).click()
    expect(page.locator("#sharedDocs")).to_contain_text("approved")
    nav("Help & Support")
    page.fill("#newTicket input", "PDF rendering")
    page.fill("#newTicket textarea", "The preview appears blank.")
    page.click("#newTicket button")
    expect(page.locator("#ticketsList")).to_contain_text("PDF rendering")
    # Phase 9: Analytics, published plans, step-up, support and announcements
    page = admin_page
    nav("Plans & Subscriptions")
    expect(page.locator("#analyticsBody")).to_contain_text("14")
    expect(page.locator("#analyticsBody")).to_contain_text("82")
    expect(page.locator("#analyticsBody")).to_contain_text("Simulated (Test Mode)")
    expect(page.locator("#analyticsBody")).to_contain_text("Complimentary (Admin)")
    expect(page.locator("#analyticsBody")).to_contain_text("Paid (Live)")
    expect(page.locator("#analyticsBody")).not_to_contain_text("Latency")
    expect(page.locator("#analyticsBody")).not_to_contain_text("Indexing")
    expect(page.locator("#adminMatrixCard")).to_contain_text("Enforced")
    expect(page.locator("#subscriptionMatrixBody")).to_contain_text("₹2,499")
    pro = page.locator(".admin-plan-card").filter(has=page.get_by_role("heading", name="Pro", exact=True))
    pro.locator("summary").click()
    pro.locator("input[name=workspaces]").fill("11")
    pro.get_by_role("button", name="Publish", exact=True).click()
    page.fill("#adminPublishPlanDialog input", "PUBLISH PRO")
    page.click("#adminPublishPlanDialog button[type=submit]")
    expect(page.locator("#adminStepUpDialog input")).to_have_count(1)
    page.fill("#adminStepUpDialog input[type=password]", "fixture-password")
    page.click("#adminStepUpDialog button[type=submit]")
    expect(page.locator("#notice")).to_contain_text("Pro plan published")
    assert verified_passwords == [True] and len(published_plans) == 1
    assert published_plans[0]["confirm"] == "PUBLISH PRO"
    assert published_plans[0]["config"]["workspaces"] == 11
    assert published_plans[0]["config"]["priority_indexing"] is True
    with page.expect_download() as analytics_dl:
        page.click("#exportAnalyticsCsv")
    assert "DAU" in analytics_dl.value.path().read_text(encoding="utf-8-sig")
    nav("Support Tickets")
    expect(page.locator("#ticketsList")).to_contain_text("Upload timeout on large scan")
    card = page.locator(".admin-ticket-card").filter(has_text="Upload timeout on large scan")
    capture_admin("support-dark", 1440, 1080, "dark")
    capture_admin("support-mobile", 390, 960, "dark")
    card.locator("select[name=status]").select_option("in_progress")
    card.locator("select[name=priority]").select_option("high")
    card.locator("textarea[name=message]").fill("Investigating upload limit.")
    page.once("dialog", lambda d: d.accept())
    card.locator("button[type=submit]").click()
    expect(card.locator(".admin-ticket-badge")).to_have_text("In progress")
    expect(card).to_contain_text("High priority")
    assert tickets_state[0]["reply"] == "Investigating upload limit."
    nav("Announcements")
    page.fill("#newsEditor input[name=title]", "Faster previews")
    page.fill("#newsEditor textarea", "Try a PDF in the library.")
    expect(page.locator("#newsEditor article")).to_contain_text("Faster previews")
    expect(page.locator("#newsEditor option[value=draft]")).to_have_count(0)
    page.select_option("#newsEditor select[name=delivery]", "in_app")
    page.select_option("#newsEditor select[name=action]", "publish")
    page.once("dialog", lambda d: d.accept())
    page.click("#newsEditor button[type=submit]")
    expect(page.locator("#newsList")).to_contain_text("Faster previews")
    assert announcements[0]["delivery"] == "in_app"
    expect(page.locator("#newsList")).to_contain_text("Published")
    page.click("#platformSettingsPanel summary")
    page.once("dialog", lambda d: d.accept())
    page.fill("#pmAnnouncement", "Updated platform announcement.")
    expect(page.locator("#pmUploadLimit, #pmMaintenance")).to_have_count(0)
    page.click("#platformSettingsForm button[type=submit]")
    expect(page.locator("#pmStatus")).to_have_text("Announcement saved.")
    expect(page.locator("#platformBanner")).to_contain_text("Updated platform announcement.")
    page.click("#platformBanner button[aria-label='Dismiss announcement']")
    expect(page.locator("#platformBanner")).to_have_count(0)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert page.evaluate("document.querySelectorAll('[style]').length === 0")
    nav("Team & roles")
    page.fill("#promoteEmail", "candidate@example.org")
    page.once("dialog", lambda d: d.dismiss())
    page.click("#promoteAdmin button")
    assert not promoted
    page.once("dialog", lambda d: d.accept())
    page.click("#promoteAdmin button")
    expect(page.locator("#adminTeamList")).to_contain_text("Sample Admin")
    expect(page.locator("#promoteEmail")).to_have_value("")
    verified_passwords.clear()
    revoke = page.locator("#adminTeamList").get_by_role("button", name="Revoke admin access", exact=False)
    expect(revoke).to_have_count(1)
    page.once("dialog", lambda d: d.dismiss())
    revoke.click()
    assert promoted
    page.once("dialog", lambda d: d.accept())
    revoke.click()
    expect(page.locator("#adminStepUpDialog input[type=password]")).to_be_visible()
    assert promoted
    page.fill("#adminStepUpDialog input[type=password]", "fixture-password")
    page.click("#adminStepUpDialog button[type=submit]")
    expect(page.locator("#adminTeamList")).not_to_contain_text("Sample Admin")
    expect(page.locator("#adminTeamList")).to_contain_text("Second Owner")
    expect(revoke).to_have_count(0)
    assert verified_passwords == [True] and not promoted
    assert not test_checkout_requests
    assert not billing_mutations
    page.close()

    user_page.close()
    # A regular account must hide cache data even if an older API includes it.
    profile_state["role"] = "user"
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    page.route("**/*", serve)
    page.add_init_script("sessionStorage.setItem('session', JSON.stringify({access_token:'fixture'}))")
    page.goto(BASE)
    nav("Intelligence")
    page.locator('[data-intel-tab="evaluation"]').click()
    expect(page.locator("#intelBody")).to_contain_text("Your feedback")
    expect(page.locator("#intelBody")).not_to_contain_text("Cache")
    page.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--navigation-only", action="store_true")
    args = parser.parse_args()
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=os.getenv("PLAYWRIGHT_CHANNEL") or None)
        if args.navigation_only:
            check(browser, navigation_only=True)
        else:
            check_status(browser)
            check_password_reset(browser)
            check(browser)
        browser.close()
    print("PASS navigation and themes" if args.navigation_only else
        "PASS Study Center, password reset, user directory, navigation race, chat deletion, cross-language search, citations, exports, summary refresh, repeated page views, Team inquiries, simulator, workspaces, admin plans, step-up, support and announcements"
    )
