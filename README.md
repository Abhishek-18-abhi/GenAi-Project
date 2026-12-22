# GenAi-Demo · DocuMind AI

[Open the hosted workspace](https://genai-demo-documind.vercel.app)

The hosted edition uses a static web client in public, FastAPI on Vercel, the Neon Auth SDK, Postgres storage, quantized BGE embeddings and a CPU-hosted SmolLM2 decoder. The original Streamlit client and offline Qwen decoder are available for local deployment. Use sample documents for this public demo. The first request downloads pinned model assets into temporary storage. The web client splits PDFs above 4 MiB into signed 3 MiB parts. If the decoder is unavailable it returns labeled extracts. Check quotations and model answers against the original. Neon email verification uses a one-time code on the hosted site.

Upload a text PDF or an English scan, choose one document or the entire library, and ask a question. Click a numbered citation to open the cited PDF page, inspect the highlight and download a flattened PDF page. See [how search, OCR and citations work](PHASE_B.md). Short, detailed, bullet and section summaries are cached per document. Chat and summary exports support Markdown and PDF.

## Local installation

The existing Windows setup uses the Neon project `documind-ai`, branch `main`, database `documind`. Start from this directory with `.\run.ps1`. Open [DocuMind](http://127.0.0.1:8502) and choose **Create account**. Enter a name, email and a password of 8–128 characters. Visit [API docs](http://127.0.0.1:8012/docs) for the request schemas. The parent application has separate ports and configuration.

For a fresh checkout, use Python 3.12, Node 24+ and npm.

1. In the Neon console create a project with a database named `documind` or select the existing project. Keep the pooled and direct URLs private. The first migration enables pgvector and creates the cosine HNSW index.
2. Install the CLI and link this directory. On a new project replace the project ID. The commands below target the existing main branch.

```powershell
npm install -g neon@latest
npm ci --ignore-scripts
neon init -y --project-id weathered-rice-79611824 --branch main --services postgres,auth
neon deploy
```

3. Confirm the ignored `.env.local` contains DATABASE_URL (pooler), DATABASE_URL_UNPOOLED (direct), NEON_AUTH_BASE_URL and NEON_AUTH_JWKS_URL. Keep them together for the same database and branch. Add JWT_SECRET using 48 random bytes and set LLM_PROVIDER to local or choose a cloud provider. On this Windows installation supplementary settings including JWT_SECRET live under `%LOCALAPPDATA%\DocuMindAI\.env`. Environment variables override files. A project `.env` takes precedence over `.env.local`, which takes precedence over AppData. Avoid empty overrides. See [.env.example](.env.example).
4. Install and migrate. The Windows setup used uv. Standard pip works in an activated virtual environment too.

```powershell
uv venv --python 3.12 .venv
uv pip install -r backend/requirements.txt -r frontend/requirements.txt pytest
.\.venv\Scripts\python.exe -m alembic -c backend/alembic.ini upgrade head
.\run.ps1
```

On Linux run `python serve.py` from backend and `streamlit run app.py --server.port 8502` from frontend with the environment activated. Model files download on first use. BGE uses sentence-transformers by default. For Windows set EMBEDDING_BACKEND=onnx to use the same BGE weights with ONNX Runtime. The local decoder uses quantized Qwen2.5 1.5B on CPU. Allow several GB of RAM and disk space. For cloud inference choose openai, anthropic or gemini and set only its server-side API key. Retrieved text and summaries then leave the local machine. Use LLM_MODEL to override provider defaults.

## Architecture

```mermaid
flowchart LR
    UI[Streamlit] -->|REST and NDJSON| API[FastAPI]
    API -->|private process pipe| SDK[Neon Auth SDK]
    SDK --> Auth[Managed Better Auth]
    API -->|async SQLAlchemy| DB[(Neon Postgres and pgvector)]
    API --> Jobs[Postgres job records and Vercel Queues]
    Jobs --> Disk[PDF storage]
    Jobs --> BGE[BGE embeddings]
    BGE --> DB
    API --> RAG[Retrieval and map-reduce]
    RAG --> Models[Qwen or cloud provider]
    API <--> Razorpay
```

The SDK bridge runs one isolated Node process per authentication. It performs signUp.email or signIn.email, checks getSession against the returned identity, and signs out the temporary Neon session. FastAPI maps the stable Neon ID to a profile and issues a revocable 15-minute access token and rotating 14-day refresh token. Managed accounts have no local password hash. Each authenticated request checks that the managed account is still verified, present and enabled. Credential changes invalidate older sessions. The web client receives the refresh token in a secure HttpOnly cookie. Without a Neon Auth URL the separate Argon2 path is available for local accounts only. Existing local accounts require explicit migration to managed identity.

The repository binds query values and scopes owner reads and writes. Child tables enforce composite owner keys. Organization fields are reserved for Team. Admin access requires a role granted by an operator. Grant it only after verifying the account identity. Private document tables also use transaction-scoped Postgres row-level security with the restricted runtime role. Keep database credentials off the client.

## API

All routes below use the `/api/v1` prefix. Signup, email verification, login, refresh and signed service callbacks omit the bearer access token. `GET /health` checks database access and returns the migration number.

| Method | Path | Purpose |
|---|---|---|
| POST | /auth/signup, /auth/send-code, /auth/verify-email, /auth/login, /auth/refresh, /auth/logout | Session lifecycle |
| GET | /auth/me | Protected profile |
| GET, POST | /documents | Search via q or upload multipart file |
| PATCH, DELETE | /documents/{id} | Rename or remove and cascade |
| GET, POST | /chat | List conversations or stream an answer |
| GET | /chat/{id} | Ordered history and citations |
| GET | /documents/{id}/pages/{number} | Owner-only rendered PDF page. Optional chunk_id, offset, length and format=image or pdf |
| POST | /summaries/{id} | short, detailed, bullets or sections |
| GET | /usage | Current limits, reservations and up to six months of usage |
| GET | /admin, /admin/costs | Admin totals and current UTC month estimates by account |
| GET | /billing/receipts | Personal receipts for captured payments |
| POST | /auth/delete-account | Confirm password and type DELETE to erase the signed-in account |
| POST | /billing/checkout, /billing/cancel, /billing/webhook | Subscription lifecycle |

## Verification

Run these commands inside backend with the virtual environment active.

- `python -m pytest -q` runs deterministic unit tests. The live test is opt-in.
- Set TEST_NEON=1 for a disposable two-account integration test with local Argon2 authentication, actual Neon and BGE. Add TEST_MODEL=1 to use the configured model. The test deletes its own sample accounts and documents. Clear both variables afterward.
- `python verify_signup.py` exercises managed signup and login with a random example.com account. It checks the SDK session, profile and logout twice. Each run retains a new QA identity but discards the password. This does not test mailbox delivery.
- [Compare Phase A and B](backend/benchmark/results/report.md) on 48 questions over six PDFs. [Evaluation setup and scoring](backend/benchmark/README.md) includes a searchable offline viewer.
- `python evaluate.py` measures top-one retrieval on three generated PDF pages. This is a smoke test, not a general accuracy benchmark.
- Inside frontend run `python -m pytest test_ui.py` for Streamlit rendering with stubbed responses.

## Plans and billing

Plan limits live in the plans table. Default Free limits are three documents per UTC calendar month, 20 pages per document, 10 MB and 30 questions. Pro allows 100 documents, 300 pages per document, 50 MB and a configurable 1,000-question fair-use ceiling. Usage resets on the first of each UTC month, independently of a subscription anniversary. A failed ingestion refunds its reservation. Team is inactive.

Configure a monthly Razorpay plan and add its ID, key ID, key secret and webhook secret to server settings. Set up [subscription checkout](https://razorpay.com/docs/api/payments/subscriptions/create-subscription/) and [signed webhooks](https://razorpay.com/docs/webhooks/validate-test/) at the public HTTPS endpoint /api/v1/billing/webhook. Subscribe to subscription.charged, subscription.cancelled, subscription.completed and subscription.expired. Test a captured payment, duplicate delivery and cancellation in test mode before going live. Pro activation requires the matching signed charge. Set RAZORPAY_AMOUNT_MINOR and RAZORPAY_CURRENCY before setting BILLING_ENABLED. Cloud model requests require USD_PER_MILLION_TOKENS to cover the highest applicable per-token rate.

## Screenshots

To capture a clean walkthrough, use a non-sensitive sample PDF. Show the Create account tab with empty fields, the ready document in Library, a Chat answer with the page excerpt expanded and the Summaries export buttons. Avoid including user emails or account credentials.

## Deployment and roadmap

See [DEPLOYMENT.md](DEPLOYMENT.md). See [Phase A controls and recovery](PHASE_A.md) for worker, quota and access checks. Future features include shared workspaces, Google login and developer API keys.


### Privacy, deletion and account costs

Run migration 009 before deploying this version. It creates the session-scoped deletion function and a table of anonymous monthly totals so account removal cannot reset the shared AI budget. Use the database owner for migrations and the restricted web role for requests. Managed identities must belong to this application's Neon Auth branch. Deleting the identity affects every client using that identity.

Read the [privacy policy](public/privacy.html) before uploading sensitive material. Under **Plan**, save receipts and cancel any checkout or recurring billing before using **Profile** to delete an account. Receipts acknowledge captured payments and do not serve as tax invoices. The admin cost view estimates model costs from recorded token ceilings, including unsettled reservations. It excludes hosting costs.

### Document tools

Open **Tools** with one or more indexed PDFs. Extraction shows page and row numbers from indexed text, including table cells, labeled fields and passages. JSON preserves extracted values. CSV quotes fields and prefixes potential spreadsheet formulas with an apostrophe. Check OCR results against the PDF. Study creates up to 20 flashcards and a scored quiz from the same entries. Comparison uses matching field labels and passages, so paraphrases can appear on separate sides. Tools read up to 500 entries or 120,000 field and value characters per document and flag partial results. They require no extra model calls.

**Summaries** includes Executive brief and Beginner guide. The hosted extractive model groups original sentences with stored page references. Other providers receive style instructions. For English extracts, choose an answer language in **Chat** and allow the on-device language pack where supported. The web client keeps the original quote and citations in history. Translations are temporary and browser support varies. Generative providers receive the selected language directly.

Run python -m pytest tests/test_tools.py -q from the backend folder. For a manual check, upload two versions of a report containing different values for the same field, compare them, download both formats and complete a quiz.
