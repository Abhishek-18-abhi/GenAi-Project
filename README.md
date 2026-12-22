# DocuMind AI

Ask a question about a PDF, then open the page that supports the answer. DocuMind searches one document or your whole library, streams the answer and links each cited passage back to its source.

[Run the Python frontend](#python-course-demo) · [Open the web demo](https://genai-demo-documind.vercel.app/) · [Deployment guide](DEPLOYMENT.md) · [API reference](docs/API.md) · [Evaluation](backend/benchmark/expanded/report.md) · [Privacy](https://genai-demo-documind.vercel.app/privacy.html)

## Python course demo

The course version uses **Streamlit for the frontend** and **FastAPI for the backend**. Both are Python. The [Vercel demo](https://genai-demo-documind.vercel.app/) keeps the static web interface and Google sign-in. Both clients use the same API.

From the repository root in Windows PowerShell, install the frontend once and start it with Python 3.12.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r frontend/requirements.txt
.\.venv\Scripts\python.exe course.py
```

Open [Streamlit on this computer](http://127.0.0.1:8502) and use a verified email and password. On subsequent runs, use just the last command. The launcher defaults to the hosted API. Uploads persist and use your real account quota. For a separate local backend, see the [course setup](DEPLOYMENT.md#course-demo).

| Your library | Page 2 of a shared PDF |
| --- | --- |
| [![Streamlit library with three indexed documents](docs/screenshots/streamlit-library.png)](docs/screenshots/streamlit-library.png) | [![Streamlit workspace showing the library return instructions](docs/screenshots/streamlit-workspace.png)](docs/screenshots/streamlit-workspace.png) |

These screenshots show the running Streamlit client in Chrome with fictional account and library responses. The shared text comes from the sample handbook.

## Web demo

![DocuMind answers a library question and shows the supporting sentence on page 2](docs/screenshots/chat.png)

## Try it with two sample PDFs

1. Download the [library handbook](docs/handbook.pdf) and [shipment register](docs/dispatch.pdf). Both are fictional. Use non-sensitive files on the public demo.
2. Create an account, verify your email and upload the handbook. When its status changes to **Ready**, open **Chat** and ask *Where is the after-hours return box?*
3. Open citation **[1]**. In Streamlit, expand the reference and select **View highlighted PDF page**. Page 2 places the box beside the east gate. Check the highlight against the PDF. When an exact highlight is unavailable, use the quoted passage.
4. Upload the shipment register. In **Document tools** (**Tools** on the web), select **Extract data**, choose `dispatch.pdf` and run the tool. Find shipment **LM-470** and verify the destination **Bhopal** before downloading JSON or CSV.

| Check the original page | Inspect the table before export |
| --- | --- |
| [![Highlighted return-box location](docs/screenshots/source.png)](docs/screenshots/source.png) | [![Shipment fields, values and page numbers](docs/screenshots/extract.png)](docs/screenshots/extract.png) |

[View the document library](docs/screenshots/library.png). These Chrome screenshots show the real web client with a demo account fixture, a [recorded benchmark answer](backend/benchmark/results/cases.json) and data extracted from the included samples.

## What you can do

| Area | Capabilities |
| --- | --- |
| Library | Upload PDFs, follow indexing progress, retry failed jobs and search filenames. English OCR handles image-only pages. |
| Chat | Ask follow-up questions, inspect citations and save a flattened page. Browser translation of English excerpts depends on device language packs. |
| Summaries | Choose short, detailed, key points, by section, executive or beginner. Reopen cached results and export Markdown or print to PDF. |
| Workspaces | Invite registered readers in either client and share selected PDFs as read-only page text. Accept or decline under Workspaces. |
| Developer access | Create expiring metadata or page-text keys in **Developer keys** or the web **Profile**. [Scopes and endpoints](docs/API.md#developer-keys) |
| Extraction | Export JSON or CSV. Select **Only labeled fields and table cells** to skip prose. |
| Study and comparison | Review each answer with its page. Retry missed questions in the web quiz. Compare PDFs and hide unchanged values within changed fields. Reworded passages can appear separately. |
| Account | Sign in with Google in the hosted browser or use email. Review usage, limits and payment receipts. Cancel billing before deleting an account. Admins can inspect estimated model costs per user. |

The default Free plan includes three PDFs and 30 questions per UTC month, with up to 20 pages and 10 MiB per file. Pro allows 100 PDFs, up to 300 pages and 50 MiB each, with a configurable fair-use limit. Paid checkout requires a configured Razorpay account.

Tools process up to 500 entries or 120,000 field and value characters per document and flag partial results. Check OCR, numbers and AI output against the original before relying on them.

## How it works

```mermaid
flowchart TB
    Web["Browser · public/"] -->|HTTPS| API["FastAPI · /api/v1"]
    Course["Course browser · localhost"] --> UI["Python · Streamlit"]
    UI -->|Server-side REST calls| API
    Client["Developer client"] -->|Scoped read-only key| API
    API -->|Workspace permissions| DB
    Cron["Daily recovery"] -->|Overdue jobs| API
    API -->|Sign in| Bridge["Node SDK bridge"]
    Bridge --> Auth["Neon Auth · Better Auth"]
    Auth <-->|Web sign-in| Google["Google"]
    API -->|Save PDF and job| DB[("Neon Postgres · pgvector")]
    API -->|Signed job IDs| Queue["Vercel Queue"]
    Queue -->|Node callback| Worker["FastAPI indexing worker"]
    Worker --> Parse["PDF text, tables and English OCR"]
    Parse --> Embed["BGE embeddings"]
    Embed -->|Pages, chunks and vectors| DB
    API --> Search["Cosine and full-text search"]
    Search <--> DB
    Search --> Rank["Rank fusion, reranking and evidence check"]
    Rank -->|Supported excerpts| Model["Local or hosted model provider"]
    Model -->|Stream with references| API
    API <-->|Checkout and signed webhooks| Pay["Razorpay · optional"]
```

- **Indexing** commits PDF bytes and job state before responding. The [worker](backend/app/workers/ingestion.py) checkpoints batches and retries interrupted work. Local development uses a database poller. [Recovery and stress results](docs/RELIABILITY.md)
- **Retrieval** combines vector and keyword results with reciprocal rank fusion. The [reranker](backend/app/services/ranking.py) checks focused passages and rejects weak matches. If nothing qualifies, chat returns a missing-evidence response. [Search and OCR details](PHASE_B.md)
- **Generation** uses quantized BGE and a CPU SmolLM2 decoder on the hosted local setting. A cold start may download model files. The hosted chat adapter can fall back to labeled extracts. Local development uses Qwen by default with `LLM_PROVIDER=local`. [Provider selection](backend/app/llm/factory.py)
- **Isolation** combines owner-scoped queries with Postgres row policies for document data. The API issues revocable sessions after a verified identity exchange. Deletion removes the account, stored PDFs, vectors and conversations from the active database. Anonymous monthly service totals remain.

## Recorded retrieval results

The [104-question evaluation](backend/benchmark/expanded/report.md) compares two hybrid retrieval releases on 13 synthetic English PDFs. The holdout includes 56 questions written after both releases were frozen.

| Metric | All · 7efe3c3 | All · 03caea4 | Holdout · 7efe3c3 | Holdout · 03caea4 |
| --- | ---: | ---: | ---: | ---: |
| Correct document and page at rank 1 | 91.0% | 94.9% | 85.7% | 90.5% |
| Citation accuracy | 85.9% | 89.9% | 82.5% | 81.4% |
| Questions with a correct citation | 85.9% | 91.0% | 78.6% | 83.3% |
| Expected evidence in answer text | 74.4% | 59.0% | 64.3% | 50.0% |
| Correct missing-evidence responses | 73.1% | 80.8% | 71.4% | 64.3% |

These snapshots predate the Phase D fix for line breaks in cited answers. The newer release found more correct pages. On fresh examples, it declined 9 of 14 unsupported questions, down from 10. Some answers stopped before the key detail even when the citation contained it. The answer text check also penalizes valid paraphrases. Review the [scoring rules](backend/benchmark/README.md), [offline comparison](backend/benchmark/expanded/comparison.html) and [earlier six-PDF results](backend/benchmark/results/report.md).

## Run and test

Use Python 3.12 and Node.js 24. Follow the [local setup](DEPLOYMENT.md#local-development) for a separate development database and the [Vercel release checklist](DEPLOYMENT.md#vercel-release) for production. The two clients share the same FastAPI backend.

From the repository root with the development environment active, run the offline checks with the live test flags unset.

```sh
cd backend
python -m pytest -q
cd ../frontend
python -m pytest test_ui.py -q
cd ..
node --check public/app.js
```

## Next on the roadmap

1. Expand the evaluation set with paraphrases and missing attributes in whole-library searches.
2. Add workspace search with membership checks on every request.
3. Add activity history for workspace owners.
