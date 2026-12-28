# DocuMind AI

Ask a question about a PDF, then open the page that supports the answer. DocuMind searches one document or your whole library, streams the answer and links each cited passage back to its source.

[Run the Python frontend](#python-course-demo) · [Open the web demo](https://genai-demo-documind.vercel.app/) · [Deployment guide](DEPLOYMENT.md) · [API reference](docs/API.md) · [Evaluation](backend/benchmark/expanded/report.md) · [Privacy](https://genai-demo-documind.vercel.app/privacy.html)

[QA results and remaining actions](docs/QA-RELEASE.md) · [Repeat the recorded browser journey](qa/README.md)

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

These screenshots show the running Streamlit client in Chrome with fictional account and library responses. The shared text comes from the sample handbook. Streamlit opens its native sidebar expanded, with Read, Organize and Account sections after sign-in. Use the sidebar to reach Profile.

### Reader and admin modes

Web administrators sign in to a dedicated panel. Regular users see their own library. In Streamlit, administrators can choose **Switch to Admin Panel** in the sidebar and **Switch to User Mode** to return. Technical diagnostics stay separate from the business dashboard.

For older imports marked **Index for chat**, run that action before asking a question. Open a citation to read source text for a non-PDF import or view the highlighted PDF page. Evidence labels describe how closely the answer matches excerpts. They do not certify accuracy. Image import offers the OCR languages installed on the server. In Study Center, review due flashcards and revisit weak topics after submitting a practice exam.

## Dedicated Admin Panel (Phases 1–5)

DocuMind includes a dedicated, lazy-loaded Admin Panel (`public/admin.js`) with parity in the Streamlit admin view (`frontend/pages/7_Admin.py`).

- **RBAC & Access Control**: Four platform admin roles (`owner`, `admin`, `support`, `viewer`) enforced server-side with a 30-minute idle timeout, owner-only team role management (cannot demote self or last owner), owner-only **Active admin sessions** inspection and step-up revocation (`GET /api/v1/admin/team/sessions`, `DELETE /api/v1/admin/team/sessions/{sid}`), and metadata-only search (`/api/v1/admin/search`).
- **Password confirmation** protects sensitive operations for a 10-minute window on the current session. The admin panel does not offer TOTP enrollment or recovery codes.
- **Append-Only Audit Logs**: `public.audit_logs` is protected by an immutability trigger (`dm_audit_immutable`) and `REVOKE UPDATE, DELETE`. Audit payloads strip secrets, tokens, and document/chat text and record `actor_role`, `ip_hint`, `user_agent`, `request_id`, `target_id`, `before_state`, `after_state`, `reason`, and `result`.
- **Dashboard KPIs, Needs Attention & SVG Charts**: Period-over-period KPIs (registered users, DAU/WAU/MAU, activation rate, uploads, questions, open tickets, oldest ticket age, first-response hours, inquiries by status), a **Needs attention** summary (tickets older than 24h, grants expiring within 7d, suspended accounts, unassigned inquiries), and inline SVG time-series charts with honest **`Billing not enabled`** status when `BILLING_ENABLED=false`.
- **User Detail Drawer & Bulk Actions**: Metadata-only user detail view (masked email by default, audited reveal-email requiring `admin+` and step-up, internal admin notes, usage counts, grants, tickets, inquiries, and audit history), formula-safe bulk CSV export (up to 200 users), and bulk temporary Pro grants (up to 50 non-admin users, `admin+` + step-up).
- **Versioned Plan Administration (`enforced: true`)**: Real **draft → preview → publish → rollback** workflow backed by `public.plan_drafts` and `public.plan_versions`. Publishing and rollback require `owner` + step-up (publish also requires typed confirmation `PUBLISH <PLAN>`). Subscription overview separates active complimentary grants, 14-day expirations, and history with extend/revoke controls.
- **Inquiry & Ticket Workflows**: State-validated transitions, assignees, priorities, internal-only notes (never exposed to users), built-in inquiry templates, canned responses CRUD, SLA badges (`ok` / `due_soon` ≥24h / `overdue` ≥48h / `closed`), and step-up **approve-grant Business** conversion for team inquiries.
- **Scheduled & Targeted Announcements**: v2 announcements (`admin_announcements`) supporting severity, delivery (`banner`/`in_app`/`both`), audience (`all`/`free`/`pro`/`business`/`new_users`), pinning, start/end schedule windows, archiving, and per-user dismissal.
- **Streamlit Parity**: `frontend/pages/7_Admin.py` includes read-only views for KPIs & Charts, Team & roles, Published plans & subscriptions overview, and Scheduled announcements (v2); step-up actions such as role changes, active admin session revocation, plan publishing/rollback, and announcement editing remain on the web Admin Panel.
- **Contracts & Privacy Regression**: Covered by the **29-endpoint** `qa/contracts/admin.json` contract suite and `backend/tests/test_admin_canary.py` (verifying canary document/chat/filename strings never leak through admin endpoints or audit payloads, and that anonymous/non-admin callers are denied).

## Managing administrator access

If the person is new, ask them to register and verify their email first. In the web admin panel, the platform owner opens **Team & roles**, enters the verified address and confirms the promotion. Recent password confirmation is required. The previous sessions end immediately. On the next sign-in the account opens the admin panel. This grants the administrator role, never ownership.

To return an administrator, support staff member or viewer to a regular account, open **Team & roles**, select **Revoke admin access** on their row and confirm. Only the platform owner can do this. It ends all of the selected account's sessions and records the change in the audit log. The account keeps its documents and subscription. The person can sign back in as a regular user. Owners cannot be removed through this action.

The notification bell shows personal events for all roles. Support staff, administrators and the owner also see open support and inquiry counts. Marking personal events as read leaves outstanding work open.

## Phase 10 — Enterprise Security & Production Readiness

Use **Profile → Security & Privacy** to review active sessions, sign out devices, export personal data or choose a retention period. A new sign-in, a changed device or network, a password reset or a profile change can generate an in-app notice. Device and network hints are approximate. [Neon Auth](https://neon.com/docs/auth/roadmap) does not currently enforce a second factor for this app. Google 2-Step Verification only applies to Google sign-in.

By default files remain in the library. With a retention period of 7–3650 days, loading the library moves ready or failed documents to Trash after that many days since upload, last open or restoration, whichever was most recent. Restore resets the timer. Permanent removal is manual. The JSON export covers account records and study content, not original file binaries or credentials.

See [Privacy](public/privacy.html), [Terms](public/terms.html), [Service status](public/status.html), [Operations](docs/OPERATIONS.md) and the [recovery drill](docs/INCIDENT-RUNBOOK.md). Status reflects a point-in-time check. Process metrics reset on cold starts.

| Security settings · light | Security settings · dark |
| --- | --- |
| [![Security settings with a fictional profile](docs/screenshots/phase10-security-light.png)](docs/screenshots/phase10-security-light.png) | [![Security settings in dark mode](docs/screenshots/phase10-security-dark.png)](docs/screenshots/phase10-security-dark.png) |

The Phase 10 offline rerun matched the [reference scores and reproduction steps](backend/benchmark/expanded/report.md) across 104 questions and the 56-question holdout. The original real-document checks passed 10/10 and the additional layout checks passed 15/15. No hosted model was used.

## Phase 9 — Business Collaboration & Administration

Workspaces support roles, document approvals, comments, mentions, activity history, branding and ownership transfer. The admin panel covers account growth, Team Plan Inquiries, support tickets, plan changes and announcements. Access depends on the administrator's role. Emails are masked by default in user lists and exports. Exporting full addresses requires an administrator or owner to confirm their password and creates an audit entry.

Migration 034 counts uploads and questions across accounts for the dashboard without returning filenames or chat text. See the [permissions matrix](docs/API.md) and [deployment checks](DEPLOYMENT.md).

### Admin preview

These screenshots use fictional accounts.

| Dashboard | Support in dark mode | Mobile support |
| --- | --- | --- |
| [![Business dashboard](docs/screenshots/phase9-admin-dashboard.png)](docs/screenshots/phase9-admin-dashboard.png) | [![Support queue](docs/screenshots/phase9-admin-support-dark.png)](docs/screenshots/phase9-admin-support-dark.png) | [Mobile screenshot](docs/screenshots/phase9-admin-support-mobile.png) |

## Phase 8 — Advanced RAG & Multi-Format Intelligence

The **Intelligence Hub** in both clients accepts DOCX, PPTX, TXT, Markdown, CSV, XLSX and PNG/JPEG. It parses files in bounded worker processes and accepts public HTTPS pages on port 443. Each redirect is checked separately. OCR uses installed local language packs. Audio transcription and visual interpretation of charts are unavailable. Charts with readable labels or source tables can still contribute text.

An identical ready import of the same format in your library opens the existing record without consuming another upload. Repeated chunks share one embedding during indexing and retain their individual source locations. Retrieval caches are scoped to each user. Chat checks current document access before reusing ranked results.

Compare fields across two to five documents, inspect candidate conflicts, review a version diff or follow a source back to its page, slide or sheet. The evaluation view separates historical retrieval scores from personal feedback, response times, model history and library size. These measurements are local to the account and do not establish a production latency guarantee.

| Multi-Format & URL Import | Compare Matrix & Conflicts | Evaluation Dashboard |
| --- | --- | --- |
| [![Multi-format upload and SSRF-safe URL import](docs/screenshots/phase8-intelligence-formats.png)](docs/screenshots/phase8-intelligence-formats.png) | [![Multi-document comparison matrix and contradiction detection](docs/screenshots/phase8-compare-conflicts.png)](docs/screenshots/phase8-compare-conflicts.png) | [![Evaluation dashboard with historical benchmark, feedback, latency and cache](docs/screenshots/phase8-evaluation.png)](docs/screenshots/phase8-evaluation.png) |

## Phase 7 — Student & Examination Mode (Study Center)

Open **Study Center** on the web or in Streamlit and choose a ready PDF. The tools use extracted page text without paid AI calls.

- **Revise** with chapter notes, key concepts, definitions, formulas, interactive mind maps, beginner or advanced excerpts and 2/5/8/10-mark answer outlines. Download study materials or use the revision sheet for practice questions ranked by term frequency.
- **Check coverage** by comparing a syllabus with reference documents. Keyword matches estimate which topics are covered, partial or missing. Past-paper analysis highlights repeated questions and topics. It cannot predict future questions.
- **Practise** with timed mock exams, multiple choice, short answers, descriptive questions or viva prompts. Review scores alongside source pages. Written answers receive a keyword self-check that cannot judge meaning or reasoning.
- **Plan** around an exam date and a daily time goal. Check in-app reminders, weak topics and due SM-2 flashcards. Reviewing a card, submitting an exam or completing a new plan topic counts once per UTC day toward your streak. The Mock Master badge requires at least 80% on a mock exam.

| Study Center Overview | Interactive Mind Map & Notes |
| --- | --- |
| [![Study Center overview with due flashcards, streak, badges and saved guides](docs/screenshots/phase7-study-overview.png)](docs/screenshots/phase7-study-overview.png) | [![Interactive collapsible tree mind map generated from PDF](docs/screenshots/phase7-mindmap.png)](docs/screenshots/phase7-mindmap.png) |

| Syllabus Coverage & PYQ Analysis | SM-2 Flashcards & Study Planner |
| --- | --- |
| [![Syllabus coverage mapper and PYQ frequency analysis with disclaimer](docs/screenshots/phase7-syllabus-pyq.png)](docs/screenshots/phase7-syllabus-pyq.png) | [![SM-2 spaced-repetition flashcards and exam-date study planner](docs/screenshots/phase7-flashcards-planner.png)](docs/screenshots/phase7-flashcards-planner.png) |

## Phase 6 — Productivity & Split-Screen Workspace

DocuMind now includes a personalized **Dashboard**, collapsible desktop sidebar + mobile drawer, **`Ctrl+K` Command Palette** global search, **Notification center**, Library **folders/subfolders, tags, auto-categories, Favorites, Recent, Grid/List views, multi-file drag-and-drop upload with duplicate detection, bulk actions, and Trash recovery**, a **split-screen PDF reader + Chat + Notes** modal (with rotate, zoom, in-doc search, reading position memory), enhanced **Chat** (pinned threads, folders, saved answers, Copy, Regenerate, thumbs feedback, response-time badge, pure-DOM Markdown tables/code blocks), and **Profile** editing (display name, default answer preferences, validated avatar).

| Personalized Dashboard | Split-Screen PDF Reader & Chat |
| --- | --- |
| [![Personalized dashboard with stats, continue reading and quick actions](docs/screenshots/phase6-dashboard.png)](docs/screenshots/phase6-dashboard.png) | [![Side-by-side split-screen PDF reader with highlighted passage, search, rotate and chat](docs/screenshots/phase6-split-reader.png)](docs/screenshots/phase6-split-reader.png) |

<details>
<summary><strong>More Phase 6 views (Command palette, Library folders/tags, Trash, Chat, Profile, Dark mode, Mobile)</strong></summary>

| Screen | Preview | Screen | Preview |
| --- | --- | --- | --- |
| Command Palette (`Ctrl+K`) | [![Global search command palette](docs/screenshots/phase6-command-palette.png)](docs/screenshots/phase6-command-palette.png) | Library (Folders, Tags, Grid) | [![Document library with folders, categories, tags and favorites](docs/screenshots/phase6-library.png)](docs/screenshots/phase6-library.png) |
| Trash and restore | [![Trash view with restore and permanent delete](docs/screenshots/phase6-trash.png)](docs/screenshots/phase6-trash.png) | Enhanced Chat | [![Chat with pinned thread, folder, table, feedback and latency](docs/screenshots/phase6-chat.png)](docs/screenshots/phase6-chat.png) |
| Profile & Preferences | [![Profile editor with avatar and default preferences](docs/screenshots/phase6-profile.png)](docs/screenshots/phase6-profile.png) | Dark Mode Dashboard | [![Dark mode dashboard and sidebar](docs/screenshots/phase6-dark-mode.png)](docs/screenshots/phase6-dark-mode.png) |
| Mobile Dashboard (`390px`) | [![Responsive mobile dashboard](docs/screenshots/phase6-mobile.png)](docs/screenshots/phase6-mobile.png) | | |

</details>

## Web demo

![The handbook answer cites page 2 and offers follow-up questions](docs/screenshots/chat.png)

This Chrome capture shows the local web client using a synthetic reader, FastAPI response fixtures, and the included sample handbook. On smaller screens, use the menu drawer to switch pages. Chat has a separate history drawer. The theme follows the device preference until you choose Dark mode or Light mode in **Settings**, and the browser remembers your choice.

## Try it with two sample PDFs

1. Download the [library handbook](docs/handbook.pdf) and [shipment register](docs/dispatch.pdf). Both are fictional. Use non-sensitive files on the public demo.
2. Create an account, verify your email and upload the handbook. When its status changes to **Ready**, open **Chat** and ask *Where is the after-hours return box?*
3. Open citation **[1]**. In Streamlit, expand the reference and select **View highlighted PDF page**. Page 2 places the box beside the east gate. Check the highlight against the PDF. When an exact highlight is unavailable, use the quoted passage.
4. Upload the shipment register. In **Document tools** (**Tools** on the web), select **Extract data**, choose `dispatch.pdf` and run the tool. Find shipment **LM-470** and verify the destination **Bhopal** before downloading JSON or spreadsheet-safe CSV.

| Check the original page | Inspect the table before export |
| --- | --- |
| [![Highlighted return-box location](docs/screenshots/source.png)](docs/screenshots/source.png) | [![Shipment fields, values and page numbers](docs/screenshots/extract.png)](docs/screenshots/extract.png) |

| Plans (Free, Pro & Business) | Admin dashboard with sample data |
| --- | --- |
| [![Plan and usage with Free, Pro and Business pricing](docs/screenshots/billing.png)](docs/screenshots/billing.png) | [![Admin dashboard showing registrations, current plans, open inquiries and tickets](docs/screenshots/phase9-admin-dashboard.png)](docs/screenshots/phase9-admin-dashboard.png) |

<details>
<summary><strong>More screenshots (15 additional views: login, upload, summaries, quiz, workspaces, checkout, contact, dark mode, mobile)</strong></summary>

| Screen | Preview | Screen | Preview |
| --- | --- | --- | --- |
| Login & registration | [![Login screen with Google sign-in and password toggle](docs/screenshots/login.png)](docs/screenshots/login.png) | Document library | [![Document library with ready and processing PDFs](docs/screenshots/library.png)](docs/screenshots/library.png) |
| PDF upload | [![Upload PDF form inside Library](docs/screenshots/upload.png)](docs/screenshots/upload.png) | Chat history & rename | [![Chat rename dialog and conversation history](docs/screenshots/chat-history.png)](docs/screenshots/chat-history.png) |
| Summaries | [![Executive brief summary view](docs/screenshots/summaries.png)](docs/screenshots/summaries.png) | Flashcards & quiz | [![Quiz generated from indexed PDF](docs/screenshots/quiz.png)](docs/screenshots/quiz.png) |
| Shared workspaces | [![Shared workspace with readers and documents](docs/screenshots/workspaces.png)](docs/screenshots/workspaces.png) | Simulated checkout (Test Mode) | [![Business simulated checkout using predefined fictional methods](docs/screenshots/checkout.png)](docs/screenshots/checkout.png) |
| Request Business plan access | [![Business plan contact inquiry form](docs/screenshots/contact.png)](docs/screenshots/contact.png) | Settings & appearance | [![Theme appearance settings](docs/screenshots/settings.png)](docs/screenshots/settings.png) |
| Admin audit log | [![Admin append-only audit log and CSV export](docs/screenshots/admin-audit.png)](docs/screenshots/admin-audit.png) | Team Plan Inquiries | [![Admin Team Plan Inquiries with badge and status filter](docs/screenshots/admin-inquiries.png)](docs/screenshots/admin-inquiries.png) |
| Dark mode | [![Chat interface in dark mode](docs/screenshots/dark-mode.png)](docs/screenshots/dark-mode.png) | Mobile menu drawer | [![Responsive slide-over navigation drawer at 390px](docs/screenshots/mobile-menu.png)](docs/screenshots/mobile-menu.png) |

</details>

All web screenshots above are genuine Chrome captures rendered from `public/` using synthetic fixtures and the fictional sample PDFs in `docs/` (zero personal emails, real accounts or private documents).

## What you can do

| Area | Capabilities |
| --- | --- |
| Library | Personalized Dashboard, folders/subfolders, tags & auto-categories, Favorites, Recent, Grid/List views, multi-file drag-and-drop upload with duplicate detection, bulk actions, Trash recovery, indexing progress, retry, and English OCR. |
| Split Reader & Chat | Side-by-side resizable PDF reader & Chat (zoom, rotate 90°, in-doc search, reading position memory, notes/bookmarks/saved passages). Pinned chats, folders, saved answers, Copy, Regenerate, thumbs feedback, response-time badge, pure-DOM Markdown tables/code, read-aloud and cross-language search. |
| Summaries | Choose short, detailed, key points, by section, executive or beginner. Reopen cached results, regenerate within your allowance and export Markdown or PDF. Local models use page-linked excerpts for executive and beginner guides, chapter summaries and long documents. |
| Workspaces | Invite registered readers in either client and share selected PDFs as read-only page text. Accept or decline under Workspaces. |
| Extraction | Export JSON or CSV. Select **Only labeled fields and table cells** to skip prose. |
| Study and comparison | Review each answer with its page. Retry missed questions in the web quiz. Compare PDFs and hide unchanged values within changed fields. Reworded passages can appear separately. |
| Account | Sign in with Google in the hosted browser or use email. Review usage, limits and payment receipts. Cancel billing before deleting an account. Admins can inspect estimated model costs per user. |

From **Plan & usage**, select **Choose Business** and then **Contact our team** (**Request Business plan access**) to submit a private inquiry. The account reply address, optional organization, team size and message are stored until account deletion. Admins can filter and mark inquiries handled in **Team Plan Inquiries**. Submission sends no automatic email and starts no payment. Avoid sensitive information in messages.

| Plan | Price | Monthly PDFs | Pages per PDF | File size | Questions |
| --- | --- | --- | --- | --- | --- |
| **Free** | ₹0 | 10 PDFs / month | 100 pages | 10 MiB | 30 / month |
| **Pro** | ₹2,499 / month | 100 PDFs / month | 300 pages | 50 MiB | Configurable fair use |
| **Business** *(internal DB key `Team`)* | ₹20,000 / month | 1,000 PDFs / month | Unlimited | 100 MiB | Need more? Contact our team |

Paid checkout requires a configured Razorpay account. With `BILLING_ENABLED=false` (the default), both **Pro** and **Business** open a clearly labeled **TEST MODE** simulator using **predefined fictional methods** (placeholder QR, `demo-sandbox@documind.test`, `Demo Visa •••• 4242`) with **no editable card, CVV or UPI inputs**. Choosing **Simulate success**, **Simulate failure**, or **Simulate cancellation** never calls billing endpoints, never contacts a payment gateway, never deducts money, and leaves the actual subscription unchanged.

Tools process up to 500 entries or 120,000 field and value characters per document and flag partial results. Check OCR, numbers and AI output against the original before relying on them.

## How it works

```mermaid
flowchart TB
    Web["Browser · public/"] -->|HTTPS| API["FastAPI · /api/v1"]
    Course["Course browser · localhost"] --> UI["Python · Streamlit"]
    UI -->|Server-side REST calls| API
    API -->|Workspace permissions| DB
    Web -->|Availability| Status["Public status · /api/v1/status"]
    Status -->|Readiness| DB
    API -->|Route template, time and result| Logs["Instance logs · no request bodies"]
    API -->|Account events| Notices["In-app security notices"]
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
    API --> Query["Original question or English search translation"]
    Query --> Search["Cosine and full-text search"]
    DB -->|Ordered pages| Digest["Screened page and chapter summaries"]
    Digest -->|Cache by document and mode| DB
    API -->|Read or regenerate| Digest
    Search <--> DB
    Search --> Rank["Rank fusion, reranking and evidence check"]
    Rank -->|Supported excerpts| Model["Local or hosted model provider"]
    Model -->|Stream with references| API
    API <-->|Checkout and signed webhooks| Pay["Razorpay · optional"]
```

- **Indexing** commits PDF bytes and job state before responding. The [worker](backend/app/workers/ingestion.py) checkpoints batches and retries interrupted work. Local development uses a database poller. [Recovery and stress results](docs/RELIABILITY.md)
- **Retrieval** combines vector and keyword results with reciprocal rank fusion. The [reranker](backend/app/services/ranking.py) checks focused passages and rejects weak matches. If nothing qualifies, chat returns a missing-evidence response. [Search and OCR details](PHASE_B.md)
- **Generation** on Vercel uses Vercel AI Gateway with `google/gemini-3.1-flash-lite`, authenticated by Vercel OIDC; it does not use the local decoder there. Local development defaults to `LLM_PROVIDER=local` and Qwen2.5-1.5B-Instruct on CPU. Local operators can select `LLM_PROVIDER=gateway` (using `AI_GATEWAY_API_KEY` or a Vercel OIDC token), or direct OpenAI, Anthropic and Gemini providers with `OPENAI_API_KEY`, `ANTHROPIC_API_KEY` or `GEMINI_API_KEY`; `LLM_MODEL` optionally overrides the provider default. Cloud generation is fail-closed unless `USD_PER_MILLION_TOKENS` is set above zero. Gateway requests allow 0.8 seconds for the first token and 20 seconds total, with one retry only before any output for HTTP 408/429/5xx, transport errors or a first-token timeout. If generation is unavailable, chat can return screened, cited source extracts. Request timing records include auth, embedding, retrieval, reranking and first-token measurements; they are per-request diagnostics, not published performance claims. [Provider selection](backend/app/llm/factory.py) · [Gateway behavior](backend/app/llm/openai_provider.py)
- **Embeddings** use `BAAI/bge-small-en-v1.5` on CPU. Vercel builds bundle the pinned quantized ONNX model and tokenizer from revision `ea104dacec62c0de699686887e3f920caeb4f3e3` after SHA-256 verification; local development uses Sentence Transformers by default and can select ONNX with `EMBEDDING_BACKEND=onnx`. The embedding provider is cached in-process. A local first use may download model files; the Vercel build bundles them to avoid a runtime model download. Static browser assets `app.js`, `style.css` and `favicon.svg` receive the configured 60-second browser and 300-second edge cache; this does not describe model or user-data caching. [Embedding implementation](backend/app/services/embeddings.py) · [Vercel build step](backend/bundle_bge.py)
- **Isolation** combines owner-scoped queries with forced Postgres row policies for document, workspace and billing data as of revision 013. The restricted runtime login cannot own tenant tables or bypass row security. Users and sessions support identity checks before a tenant is established. The API issues revocable sessions after a verified identity exchange. Deletion removes the account, stored PDFs, vectors and conversations from the active database. Anonymous monthly service totals remain.

## API overview

Paths are relative to `/api/v1`. See the [request guide](docs/API.md) for bodies, citations and limits or open [local API docs](http://127.0.0.1:8012/docs) with FastAPI running.

| Area | Representative requests |
| --- | --- |
| Identity | `POST /auth/signup`, `POST /auth/verify-email`, `POST /auth/login`, `GET /auth/me` |
| PDFs | `POST /documents`, `GET /documents`, `GET /documents/{id}/pages/{number}`, `DELETE /documents/{id}` |
| Answers and history | `POST /chat` streams newline-delimited JSON. Use `GET /chat`, `GET /chat/{id}` and `DELETE /chat/{id}` for history. |
| Summaries and tools | `POST /summaries/{id}` and `POST /tools` |
| Sharing | `GET /workspaces`, `POST /workspaces` |
| Plans and administration | `GET /usage`, `GET /billing/receipts` and admin-only `GET /admin/costs` |

## Recorded retrieval results

The [104-question evaluation](backend/benchmark/expanded/report.md) records the earlier comparison on 13 synthetic English PDFs. Its 56-question holdout was written after both releases were frozen. The current main run used the same 13 PDFs and the offline cited-excerpts fallback after [the benchmark worker change](https://github.com/Abhishek-18-abhi/GenAi-Project/commit/cb3f418). It used no metered gateway credentials.

| Current main metric | All 104 | Holdout 56 |
| --- | ---: | ---: |
| Correct document and page at rank 1 | 93.6% | 88.1% |
| Citation accuracy | 92.2% | 85.4% |
| Questions with a correct citation | 91.0% | 83.3% |
| Expected evidence in answer text | 91.0% | 83.3% |
| Correct missing-evidence responses | 84.6% | 71.4% |

All five measures matched the pre-plan baseline. Rank 1, citation coverage and answer evidence use the 78 answerable questions (42 holdout). Citation accuracy counts references, and missing-evidence accuracy uses the 26 unsupported questions (14 holdout). The focused checks covered 10 of 10 original real-document cases and 15 of 15 real-layout cases. The current run uses source extracts and does not measure paid model quality or production latency. Literal evidence scoring can miss valid paraphrases. There is no separate blind folder for this run. The [evaluation report](backend/benchmark/expanded/report.md#scope-and-reproduction) includes the current reproduction commands. See the [scoring rules](backend/benchmark/README.md), [historical offline comparison](backend/benchmark/expanded/comparison.html) and [earlier six-PDF results](backend/benchmark/results/report.md).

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
node --test backend/tests/origin.test.mjs
```

See the [QA fixes and test commands](docs/QA-FIXES.md) for the regression suite, cleanup rationale and language limitations.

### Browser checks

After [one-time QA setup](qa/README.md#one-time-setup), run `python qa/run_all_tests.py` from the root. The launcher creates a disposable schema-only Neon branch, checks the public demo, then runs the signed-in journey locally. Each run writes an HTML report, screenshots, downloads, a timing log and a WebM under `qa-output/` by default.

## Deploy the web app

1. Follow [local setup](DEPLOYMENT.md#local-development) to install Python and Node dependencies. Copy [.env.example](.env.example) only for a new environment.
2. Follow [database provisioning](DEPLOYMENT.md#production-database) for Neon, pgvector, the restricted app login and Neon Auth. Run Alembic with the direct owner `MIGRATION_DATABASE_URL` in an isolated runner. Revision `012` removes developer keys irreversibly, `013` forces tenant row security, `014` updates Free plan PDF limits, `015` adds private Team inquiries, `016` adds administrator profile search and complimentary Pro controls, and `017` forces append-only RLS on `public.audit_logs` for administrator audit entries. Apply through `036` for productivity, study, multi-format imports, collaboration, account security, business reporting, in-app event notifications, server-side exam sessions, daily study streaks, workspace enhancements, support tickets, plan administration, management reporting, admin roles, session confirmation and immutable audit columns (`030`), admin user notes (`031`), versioned plan enforcement (`032`), and Phase 4 inquiry/ticket workflows, canned responses, and v2 announcements (`033`), and privacy-preserving dashboard totals (`034`). Drain the old release before upgrading and roll back only to an application compatible with revision 034.
3. Import the repository root into Vercel. The build runs `npm run build:css && python backend/bundle_bge.py` (compiled **Tailwind CSS v4** from `src/input.css` to `public/style.css` with zero external CDN, plus bundled BGE ONNX embeddings). Configure only the pooled restricted `DATABASE_URL` for runtime, alongside managed Auth, origin, independent session and cron secrets, and queue settings in the [Vercel release guide](DEPLOYMENT.md#vercel-release). Vercel uses Gateway with OIDC. Keep billing disabled during setup.
4. Check staging with separate credentials. Verify public `GET /health` returns only `{"status":"ok"}`; use admin-authenticated `GET /api/v1/admin/health` for database and migration details. Test an upload, a cited answer and a summary. Follow the [release checks](DEPLOYMENT.md#release-checks) before promoting. Streamlit runs separately.

## Next on the roadmap

1. Expand the evaluation set with paraphrases and missing attributes in whole-library searches.
2. Add workspace search with membership checks on every request.
3. Add activity history for workspace owners.

## Test payments

Leave `BILLING_ENABLED=false`. Both **Pro (₹2,499 / month)** and **Business (₹20,000 / month · 1,000 PDFs/month · Unlimited pages)** include an in-browser **Test Mode checkout** using predefined fictional methods only (placeholder QR code, `demo-sandbox@documind.test`, and `Demo Visa •••• 4242` — **no editable card, CVV or UPI credential inputs**). Selecting **Simulate success**, **Simulate failure**, or **Simulate cancellation** displays *"Payment Mode is currently in Test Mode"*, never contacts any payment gateway, never deducts money, and leaves the actual subscription unchanged. Organizations needing more than 1,000 PDFs/month can select **Contact our team** (**Request Business plan access**). Real checkout requires explicit backend configuration and `BILLING_ENABLED=true`.

Use **Forgot password** on sign-in to reset a managed password with an emailed code. A successful reset revokes existing app sessions. In **Admin** (both web and Streamlit), view the **System health** runtime-role card (`GET /api/v1/admin/health`), global monthly AI budget and token progress bars, the open-inquiry badge count, **Open / Handled / All** inquiry filters, profile search, complimentary Pro Grant/Revoke (with an optional reason), **Mask emails** toggle (display & CSV only — not full anonymization; original database records remain unchanged), spreadsheet-safe **CSV exports** (Costs & Audit, synchronized immediately after Grant/Revoke), and the append-only **Admin audit log** (`GET /api/v1/admin/audit`). In **Chat**, answers include a **Read aloud** button and smart Markdown export filenames. These Admin changes do not collect payments or alter paid subscriptions.

## Styling (Tailwind CSS v4)

The web frontend uses compiled **Tailwind CSS v4** (`@tailwindcss/cli`) with no external CDN and zero inline `style` attributes so the strict `Content-Security-Policy: default-src 'self'` header stays intact. Edit `src/input.css` and run `npm run build:css` (or `npm run watch:css` during development) to regenerate the minified `public/style.css`.
