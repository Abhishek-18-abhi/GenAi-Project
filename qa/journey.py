import asyncio
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
from pathlib import Path

import psycopg
import pymupdf
import uvicorn
from app.core.config import settings
from app.main import app
from app.workers.ingestion import step
from fastapi.staticfiles import StaticFiles
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright
from report import render

assert (
    os.environ["DATABASE_URL"] == os.environ["DATABASE_URL_UNPOOLED"]
    and not settings.neon_auth_base_url
    and not settings.billing_enabled
)
root = Path(os.environ["QA_RUN"])
if not re.fullmatch("qa-browser-[0-9a-f]{10}", root.name):
    raise RuntimeError("Run via the isolated launcher")
db = psycopg.connect(os.environ["DATABASE_URL"], autocommit=True)
email = "sample-" + secrets.token_hex(4) + "@example.org"
app.mount("/", StaticFiles(directory="../public", html=True))
loop = asyncio.SelectorEventLoop()
server = uvicorn.Server(
    uvicorn.Config(
        app, host="127.0.0.1", port=18954, access_log=False, log_level="error"
    )
)
threading.Thread(
    target=lambda: loop.run_until_complete(server.serve()), daemon=True
).start()
t = time.monotonic()


def stamp(name):
    with open(root / "steps.txt", "a") as file:
        print(f"{time.monotonic() - t:.1f} {name}", file=file)


if db.execute("select count(*) from users").fetchone()[0]:
    raise RuntimeError("Fresh test database required")
db.execute("update plans set summaries_daily=10 where name='Free'")
last = t
count = 0
errors = []


def shot(name, detail="", ok=True):
    global count, last
    name = re.sub(r"^\d+[a-z]?_", "", name)
    count += 1
    title = name.replace("_", " ").capitalize()
    stamp(title)
    p.wait_for_timeout(450)
    image = f"{count:02d}_{name}.png"
    p.screenshot(path=root / image, full_page=True)
    overflow = p.evaluate("document.documentElement.scrollWidth-innerWidth")
    if overflow > 1:
        detail += f" Overflow {overflow}px"
        ok = False
    now = time.monotonic()
    state = "PASS" if ok else "FAIL"
    if not ok:
        errors.append(name)
    row = {
        "title": title,
        "time": round(now - t, 2),
        "duration": round(now - last, 2),
        "status": state,
        "detail": detail,
        "image": image,
    }
    with (root / "events.jsonl").open("a", encoding="utf8") as f:
        print(json.dumps(row), file=f)
    last = now
    print(f"{now - t:.1f}s {image} {state}", flush=True)


def nav(name, target):
    p.locator("#nav").get_by_text(name, exact=True).click()
    p.wait_for_selector(target)


def export(kind):
    with p.expect_download() as d:
        p.click("#md")
    d.value.save_as(root / (kind + ".md"))
    p.evaluate("window.print=()=>{window.didPrint=true}")
    p.click("#pdf")
    assert p.evaluate("window.didPrint")
    p.evaluate("window.didPrint=false")
    p.emulate_media(media="print")
    p.pdf(path=root / (kind + ".pdf"))
    with pymupdf.open(root / (kind + ".pdf")) as doc:
        text = " ".join(page.get_text() for page in doc)
        doc[0].get_pixmap().save(root / (kind + "-print.png"))
    md = (root / (kind + ".md")).read_text(encoding="utf8")
    p.evaluate("window.dispatchEvent(new Event('afterprint'))")
    shot(
        kind + "_export",
        f"Markdown {len(md)} characters, Chromium PDF {len(text)} characters",
        bool(md.strip() and text.strip()),
    )
    p.emulate_media(media="screen")


def process():
    row = db.execute(
        "select user_id,id from documents where user_id=(select id from users where email=%s) and status=%s",
        (email, "pending"),
    ).fetchone()
    if row:
        asyncio.run_coroutine_threadsafe(step(*row), loop).result(120)


if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
with sync_playwright() as playwright:
    b = playwright.chromium.launch(
        channel=os.getenv("PLAYWRIGHT_CHANNEL") or None, headless=True
    )
    c = b.new_context(
        viewport={"width": 1360, "height": 900},
        record_video_dir=root,
        record_video_size={"width": 1360, "height": 900},
    )
    p = c.new_page()
    p.set_default_timeout(60000)
    p.on("pageerror", lambda e: errors.append("pageerror " + type(e).__name__))
    p.on(
        "response",
        lambda r: (
            stamp(
                str(r.status)
                + " "
                + r.url.split("/api/v1/")[-1].split("/")[0].split("?")[0]
            )
            if "/api/v1/" in r.url
            else None
        ),
    )
    try:
        p.goto("https://genai-demo-documind.vercel.app/")
        p.wait_for_selector("#login")
        shot("01_login")
        p.click("#switch")
        p.wait_for_selector("#name")
        shot("02_signup")
        p.set_viewport_size({"width": 390, "height": 844})
        p.click("#switch")
        shot("03_mobile")
        p.click("#verify-link")
        assert not p.locator("#email").evaluate("e=>e.validity.valid")
        stamp("invalid email blocked")
        p.set_viewport_size({"width": 1360, "height": 900})
        p.goto("https://genai-demo-documind.vercel.app/privacy.html")
        p.wait_for_selector("main")
        shot("04_privacy")

        response = p.goto("https://genai-demo-documind.vercel.app/missing-qa-page")
        shot("live_error_page", f"HTTP {response.status}", response.status == 404)
        response = p.goto("http://127.0.0.1:18954/")
        p.wait_for_selector("#login")
        shot("local_login")
        p.click("#switch")
        p.wait_for_selector("#name")
        shot("local_signup")
        p.fill("#name", "Sample Reader")
        p.fill("#email", email)
        p.fill("#pass", secrets.token_urlsafe())
        p.click("#login button[type=submit]")
        p.wait_for_selector("#add")
        p.wait_for_selector("#list", state="attached")
        shot("dashboard_empty_library")
        p.click("#add")
        p.wait_for_selector("#upload")
        shot("06_upload")
        p.set_input_files(
            "#upload",
            {"name": "empty.pdf", "mimeType": "application/pdf", "buffer": b""},
        )
        p.click("#fileform button[type=submit]")
        p.wait_for_selector("#notice")
        shot("07_invalid")
        upload_started = time.monotonic()
        p.set_input_files("#upload", "../docs/handbook.pdf")
        p.click("#fileform button[type=submit]")
        p.wait_for_selector("#list .item")
        shot(
            "processing_queue",
            "Queued before worker step",
            p.locator("#list progress").count() > 0,
        )
        process()
        p.wait_for_selector("#list button.primary")
        shot(
            "ready",
            f"Upload to ready with explicit worker step {time.monotonic() - upload_started:.2f} s",
        )
        p.fill("#search", "nothinghere")
        shot("10_search")
        p.fill("#search", "")
        p.locator("#list button.primary").first.click()
        p.fill("#question", "Where is the after-hours return box?")
        query_started = time.monotonic()
        p.click("#ask button[type=submit]")
        shot("11_loading")
        p.wait_for_function(
            "!document.getElementById('answer') || !document.getElementById('answer').textContent.includes('Finding passages')",
            timeout=255000,
        )
        first_token = time.monotonic() - query_started
        p.wait_for_selector("#md", timeout=260000)
        shot(
            "chat",
            f"First visible text {first_token:.2f}s, saved answer {time.monotonic() - query_started:.2f}s. Expected the east gate with a page citation",
            "east gate" in p.inner_text("#turns").lower()
            and p.locator(".citation").count() > 0,
        )
        export("chat")
        if p.locator(".citation").count():
            p.locator(".citation").first.click()
            p.wait_for_selector("#page-image:visible")
            shot(
                "citation",
                "Page 2 with a highlighted passage",
                "Highlighted passage" in p.get_attribute("#page-image", "alt")
                and p.inner_text("#page-number").startswith("2 /"),
            )
            for k in ["zoom", "prev", "cited", "next", "cited"]:
                p.click("#" + k)
                p.wait_for_timeout(600)
            with p.expect_download() as d:
                p.click("#save-page")
            d.value.save_as(root / "page.pdf")
            p.click("#dismiss")
        p.fill("#question", "Where did the ZX-9184 biplane land?")
        p.click("#ask button[type=submit]")
        p.locator("#turns .assistant").nth(1).wait_for()
        shot(
            "not_found",
            "No citation expected",
            "could not find" in p.locator("#turns .assistant").last.inner_text().lower()
            and not p.locator("#turns .assistant").last.locator(".citation").count(),
        )
        nav("Summaries", "#summarize")
        for i, mode in enumerate(
            ["short", "detailed", "bullets", "sections", "executive", "beginner"], 14
        ):
            p.select_option("#mode", mode)
            p.click("#summarize button[type=submit]")
            p.wait_for_selector("#regenerate:visible", timeout=265000)
            shot(
                mode,
                "Generated handbook summary",
                bool(p.inner_text("#summary").strip()),
            )
            if i == 14 and p.locator("#md").count():
                export("summary")
        nav("Tools", "#tool")
        p.click("#build")
        p.wait_for_selector("#json")
        shot("20_tools")
        for k in ["json", "csv"]:
            with p.expect_download() as d:
                p.click("#" + k)
            d.value.save_as(root / ("extract." + k))
        p.select_option("#action", "study")
        p.click("#build")
        p.click("#flash")
        p.click("#answers button")
        shot("21_flashcards")
        p.click("#quiz")
        if p.locator("#guess").count():
            p.fill("#guess", "Example")
        p.locator("#answers button").first.click()
        shot("22_quiz")
        nav("Plan", "#billing")
        shot("23_plan")
        nav("Workspaces", "#spaceName")
        p.fill("#spaceName", "Sample group")
        p.click("#createSpace button")
        p.get_by_text("Sample group", exact=False).first.wait_for()
        shot("24_workspace")
        p.click("#accountButton")
        p.click("#accountProfile")
        p.wait_for_selector("#erase")
        shot("25_profile")
        nav("Library", "#list .item")
        uid = db.execute("select id from users where email=%s", (email,)).fetchone()[0]
        p.set_viewport_size({"width": 390, "height": 844})
        shot("29_mobile_library")
        p.set_viewport_size({"width": 1360, "height": 900})
        db.execute("update users set role='admin' where id=%s", (uid,))
        p.reload()
        p.wait_for_selector("#list .item")
        p.click("#accountButton")
        p.click("#accountMode")
        p.wait_for_selector("#adminOverview")
        shot("admin", "Synthetic user granted admin in isolated database")
        db.execute("update users set role='user' where id=%s", (uid,))
        nav("Switch to User Mode", "#resumeReading")
        nav("Workspaces", "#spaces")
        p.get_by_role("button", name="Open", exact=True).click()
        p.click("#shareDoc button")
        p.get_by_role("button", name="Read", exact=True).click()
        p.click("#later")
        p.get_by_text("east gate", exact=False).first.wait_for()
        shot("31_shared_read")
        p.click("#earlier")
        p.get_by_text("Borrowing rules", exact=False).first.wait_for()
        p.get_by_role("button", name="Stop sharing").click()
        p.get_by_text("No PDFs shared yet.", exact=True).wait_for()
        p.click("#spacesBack")
        p.wait_for_selector("#spaces button")
        nav("Upload", "#upload")
        p.set_input_files("#upload", "../docs/dispatch.pdf")
        p.click("#fileform button")
        p.wait_for_selector("#list progress")
        process()
        p.wait_for_selector("#list progress", state="detached", timeout=60000)
        nav("Tools", "#tool")
        p.select_option("#action", "compare")
        p.click("#build")
        p.wait_for_selector("#output")
        shot("32_compare")
        nav("Library", "#list .item")
        p.once("dialog", lambda d: d.accept("Renamed.pdf"))
        p.get_by_role("button", name="Rename").first.click()
        p.get_by_text("Renamed.pdf", exact=True).wait_for()
        shot("33_rename")
        db.execute(
            "update usage_records set documents_processed=10 where user_id=%s", (uid,)
        )
        nav("Upload", "#upload")
        p.set_input_files("#upload", "../docs/handbook.pdf")
        p.click("#fileform button")
        p.wait_for_selector("#notice button")
        shot("limit", "Staged Free quota at ten uploads")
        p.click("#notice button")
        p.wait_for_selector("#billing")
        shot("upgrade", "Billing disabled. No payment initiated.")
        nav("Library", "#list .item")
        p.once("dialog", lambda d: d.accept())
        p.get_by_role("button", name="Delete", exact=True).first.click()
        p.get_by_text("Renamed.pdf", exact=True).wait_for(state="detached")
        shot("36_deleted")
        p.click("#accountButton")
        p.click("#accountSignOut")
        p.wait_for_selector("#login")
        shot("37_logout")

        with subprocess.Popen(
            [
                sys.executable,
                "-m",
                "streamlit",
                "run",
                "app.py",
                "--server.port=18955",
                "--server.address=127.0.0.1",
                "--server.headless=true",
                "--browser.gatherUsageStats=false",
            ],
            cwd="../frontend",
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        ) as streamlit:
            try:
                for _ in range(45):
                    try:
                        if c.request.get(
                            "http://127.0.0.1:18955/_stcore/health", timeout=1000
                        ).ok:
                            break
                    except PlaywrightError:
                        time.sleep(1)
                p.goto("http://127.0.0.1:18955/")
                p.locator('[data-testid="stForm"]').first.wait_for()
                shot("streamlit_login")
            finally:
                streamlit.terminate()
        if errors:
            stamp("Browser errors or failed checks")
            if any(error.startswith("pageerror ") for error in errors):
                shot("browser_error", "An uncaught JavaScript error occurred.", False)
        stamp("COMPLETE")
    except Exception as e:  # noqa: BLE001 - finalize the recording without printing request data
        import traceback

        line = next(
            x.lineno
            for x in traceback.extract_tb(e.__traceback__)
            if x.filename == __file__
        )
        stamp("Stopped at line " + str(line) + " " + type(e).__name__)
        shot("error", f"{type(e).__name__} at line {line}", False)
    finally:
        c.close()
        p.video.save_as(root / "journey.webm")
        p.video.delete()
        b.close()
        server.should_exit = True
        db.close()
        render(root)
if errors:
    raise SystemExit("Failed checks: " + ", ".join(errors))
