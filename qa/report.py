"""Render a portable single-file visual report from the journey event log."""

import base64
import csv
import html
import json
import sys
from pathlib import Path

import pymupdf


def verify_files(root, rows):
    """Read exported artifacts independently of the browser's success UI."""

    def check(title, passed, note):
        row = next(r for r in rows if r["title"] == title)
        row["detail"] += " " + note
        if not passed:
            row["status"] = "FAIL"

    if "COMPLETE" not in (root / "steps.txt").read_text():
        return
    data = json.loads((root / "extract.json").read_text(encoding="utf8"))
    with (root / "extract.csv").open(encoding="utf-8-sig", newline="") as stream:
        csv_rows = list(csv.DictReader(stream))
    check(
        "Tools",
        bool(data)
        and csv_rows == [{k: str(v) for k, v in item.items()} for item in data],
        f"Compared {len(data)} JSON records with {len(csv_rows)} CSV rows.",
    )
    with pymupdf.open(root / "page.pdf") as pdf:
        check(
            "Citation",
            len(pdf) == 1 and bool(pdf[0].get_images() or pdf[0].get_text()),
            "Checked the saved single-page PDF.",
        )
    for kind in ("chat", "summary"):
        md = (root / (kind + ".md")).read_text(encoding="utf8")
        with pymupdf.open(root / (kind + ".pdf")) as doc:
            text = " ".join(" ".join(p.get_text() for p in doc).split())
        pieces = (
            ["east gate", "handbook.pdf"]
            if kind == "chat"
            else [" ".join(md.split())[:25]]
        )
        if "Upload Chat Summaries Tools" in text:
            row = next(r for r in rows if r["title"] == kind.capitalize() + " export")
            row["status"] = "PARTIAL"
            row["detail"] += (
                " The recorded PDF includes navigation. The test runner now resets print emulation before each PDF."
            )
        check(
            kind.capitalize() + " export",
            all(s and s in " ".join(md.split()) and s in text for s in pieces),
            "Checked sample content in both files.",
        )


def render(root):
    rows = [
        json.loads(line)
        for line in (root / "events.jsonl").read_text(encoding="utf8").splitlines()
    ]
    verify_files(root, rows)
    page = """<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><title>DocuMind | Browser QA</title>
<style>body{background:#f4f7f5;color:#122e2b;font:16px/1.55 system-ui;margin:auto;max-width:1050px;padding:4%}a{color:#126957}section{padding:2%;margin:24px 0;background:white;border-radius:12px}img{display:block;width:100%;margin-top:12px}b{color:#116650}strong{color:#a73820}small{color:#465960}h2{font-size:19px}</style>
<h1>DocuMind AI · Browser QA</h1><p>Python Playwright · Chrome / Chromium · synthetic records only</p>
<p>The first five checks cover public Vercel screens. Signed-in checks use local FastAPI, a disposable Neon database, local authentication and CPU inference. The test drives the ingestion worker, raises the synthetic summary allowance, stages a Free quota and grants admin to the test user. Payment processing and external identity providers are excluded.</p>
<p><a href="journey.webm">Watch the continuous recording</a> · <a href="steps.txt">Timestamped event log</a></p>
<h2>Changes under test</h2><p>Earlier checks found stale navigation, missing chat deletion and summary refresh, inaccurate guide facts and weak multilingual retrieval. The fixes discard stale responses, support explicit deletion and regeneration, preserve quoted facts and separate search language from answer language. Print now expands cited passages only. The browser print button is intercepted and Chromium renders the print stylesheet to PDF.</p>"""
    for state in ("PASS", "FAIL", "PARTIAL"):
        page += f"<b>{state} {sum(r['status'] == state for r in rows)}</b> &nbsp;"
    if "COMPLETE" not in (root / "steps.txt").read_text():
        page += "<p><strong>Incomplete journey. Later steps were not verified in this recording.</strong></p>"
    page += "<p>Each screen check records the visible state and tests for horizontal overflow. Additional checks appear alongside the screenshot. Times include browser waits. Print previews use the generated PDF.</p>"
    page += '<video controls preload="none" style="width:100%" src="journey.webm"></video><div id="caption" aria-live="polite"></div>'
    chapters = []
    page += "<ol>"
    for index, row in enumerate(rows, 1):
        title = html.escape(row["title"])
        chapters.append([max(0, row["time"] - row["duration"]), row["title"]])
        page += f'<li><a href="#step{index}">{title}</a> · {row["time"]} s · {row["status"]}</li>'
    page += "</ol>"
    page += (
        "<script>const labels="
        + json.dumps(chapters).replace("<", r"\u003c")
        + """;
const video=document.querySelector('video');
video.ontimeupdate=()=>{const i=labels.findLastIndex(([s])=>s<=video.currentTime);document.getElementById("caption").textContent=(i+1)+" / "+labels.length+" · "+labels[i][1]};
</script>"""
    )
    for index, row in enumerate(rows, 1):
        status = row["status"]
        label = "b" if status == "PASS" else "strong"
        page += f"<section id='step{index}'><small>{row['time']} s elapsed · {row['duration']} s since previous check</small><h2><{label}>{status}</{label}> · {html.escape(row['title'])}</h2>{html.escape(row['detail'])}"
        if row["image"]:
            filename = {
                "Chat export": "chat-print.png",
                "Summary export": "summary-print.png",
            }.get(row["title"], row["image"])
            image = base64.b64encode((root / filename).read_bytes()).decode()
            page += f'<img loading="lazy" alt="{row["image"]}" src="data:image/png;base64,{image}">'
        page += '<p><a href="#">Back to checklist</a></p></section>'
    replay = root / "summary-recheck.pdf"
    if replay.exists():
        with pymupdf.open(replay) as pdf:
            text = " ".join(pdf[0].get_text().split())
            if "Upload Chat Summaries Tools" in text or "east gate" not in text:
                raise ValueError("Unexpected PDF replay")
            image = base64.b64encode(pdf[0].get_pixmap().tobytes()).decode()
        page += f'<section><h2>Summary print recheck · PASS</h2>Replayed the recorded Markdown in Chrome with print media enabled. The export keeps the handbook text and omits navigation. <a href="summary-recheck.pdf">Open corrected PDF</a><img alt="Corrected print preview" src="data:image/png;base64,{image}"></section>'
    proof = root / "summary-recheck.png"
    if proof.exists():
        image = base64.b64encode(proof.read_bytes()).decode()
        page += f"""<section><h2>Separate Chrome regression · summary formatting</h2><p>The recorded detailed view showed literal Markdown markers. The updated renderer creates headings and emphasis using text nodes. A separate browser check with simulated API responses verified inert HTML, formatting after a failed refresh and unmodified Markdown downloads. The screenshot deliberately contains a literal HTML tag and a simulated quota notice.</p><img alt="Post-fix regression" src="data:image/png;base64,{image}"></section>"""
    (root / "report.html").write_text(page, encoding="utf8")
    if any(r["status"] == "FAIL" for r in rows):
        raise SystemExit("Review failed checks in report.html")


if __name__ == "__main__":
    render(Path(sys.argv[1]))
