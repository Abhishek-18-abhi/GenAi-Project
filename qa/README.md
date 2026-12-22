# DocuMind browser QA

Run from the repository root in a Python 3.12 virtual environment. This uses the public Vercel screens and a separate local copy for authenticated operations. It creates a schema-only branch under `main` in the selected Neon project. The branch expires after three hours. Neon compute, storage and branch limits apply. The project needs a `documind` database, the `documind_owner` role and access to provision branches. Avoid concurrent runs. Ports 18954 and 18955 must be free.

## One-time setup

```powershell
python -m pip install -r backend/requirements.txt -r frontend/requirements.txt playwright
python -m playwright install chromium
npm install -g neon@latest
neon login
$env:QA_NEON_PROJECT = "your-neon-project-id"
```

Python Playwright uses Chromium by default. For an installed Google Chrome set `$env:PLAYWRIGHT_CHANNEL = "chrome"`. The first run downloads the BGE and Qwen ONNX weights if missing. Allow extra time for downloads and CPU inference. No LLM API key, existing account or real payment details are needed. The launcher derives the database URL only from the branch it just created and sets a random session secret in the child process. It does not write credentials to the report.

## Repeat the journey

```powershell
python qa/run_all_tests.py
```

The launcher runs the browser regression first, then records the complete journey. Each run creates `qa-output/qa-browser-<random>/`. Set `QA_OUTPUT` to change its parent. Open `report.html` for the screenshot checklist. Keep `journey.webm` and `steps.txt` next to the HTML to use its video and timestamp links. Outputs include ordered full-page PNGs, JSONL measurements, the exported Markdown and PDF files, a highlighted PDF page and structured downloads. Use `python qa/report.py path/to/run` to rebuild just the HTML.

## How to read the result

A screen check records the state reached, browser layout overflow, and any additional content checks stated on that row. Timings include network transfers and browser waits. The first visible text is measured after the loading screenshot. Printed files use the browser print stylesheet through Chromium PDF capture. Native print dialogs are suppressed. The browser records one page continuously across both sites and Streamlit. The step log uses elapsed seconds from local startup.

Only the synthetic account in the fresh database gets admin access. The journey stages a quota and raises the daily summary allowance so every mode can run. It invokes the ingestion worker directly after the queued screenshot. It does not measure production queue delivery, live OAuth, email, checkout or webhook delivery. Streamlit browser coverage is its sign-in screen. Run `python -m pytest frontend/test_ui.py` from a configured environment for the separate Streamlit component suite, or run `python -m pytest test_ui.py` inside `frontend`. Use `python qa/browser_regression.py` for the offline navigation, delete, translated-search, citation and export regression tests with simulated API responses.
