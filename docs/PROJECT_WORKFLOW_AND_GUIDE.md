# PaperLens — Complete Project Architecture, File Reference & Group Developer Workflow Guide

> **Audience:** Every member of the project team (Frontend/UI, Backend API, AI/ML & RAG, Database/Cloud, and QA/Deployment).  
> Reading this single document gives you a complete picture of **what each folder and file does**, **how data moves end to end**, **how the trained ML + LLM pipelines work**, and **how teammates should set up, modify, test, and deploy changes without breaking shared infrastructure**.

---

## Table of Contents

1. [Project Overview & Core Capabilities](#1-project-overview--core-capabilities)
2. [Project Folder & File Structure](#2-project-folder--file-structure)
3. [Detailed File-by-File Reference](#3-detailed-file-by-file-reference)
4. [End-to-End Application Workflows](#4-end-to-end-application-workflows)
5. [Database Schema & Storage Architecture](#5-database-schema--storage-architecture)
6. [Complete Web & REST API Reference](#6-complete-web--rest-api-reference)
7. [ML Training & RAG Evaluation Pipeline](#7-ml-training--rag-evaluation-pipeline)
8. [Local Setup & Environment Configuration](#8-local-setup--environment-configuration)
9. [Group Collaboration & Deployment Checklist](#9-group-collaboration--deployment-checklist)

---

## 1. Project Overview & Core Capabilities

**PaperLens** is an AI-based **PDF Summarization, Grounded Question Answering, and Active-Recall Study SaaS** built on a **Python FastAPI backend serving a zero-bundler vanilla JS/HTML/CSS UI** with zero required Node.js build step for end users.

### Key Features
- **Strict Authenticated Workspace:** Public landing overview at `/`, mandatory login/registration at `/login` before accessing any document upload or AI endpoint, real email domain validation (blocking disposable domains), SMS OTP verification (Twilio Verify / Fast2SMS / Webhook), 3-step Forgot-Password email reset, and permanent self-service Delete Account.
- **PDF Ingestion & Dual Storage:** Uploads up to 25 MB per PDF, extracts page-wise text using `pypdf`, chunks text into overlapping 900-character blocks (160-character overlap), embeds chunks into 768-dim vectors, and stores PDFs + vectors in either **Neon Cloud** (`Postgres + pgvector + Object Storage S3`) or **Local SQLite** (`backend/data/documind.db` + `backend/uploads/`).
- **4-Mode Adaptive Summarization:** `executive`, `bullets`, `detailed`, and `study_notes` modes with Direct synthesis (`<= 28,000` chars), Map-Reduce batching (`> 28,000` chars) via Gemini (`gemini-4-hydrogen` / `gemini-3.5-flash-lite`), or the built-in trained **`paperlens-ml-v1`** model (Softmax Rhetorical Classifier + TextRank + MMR).
- **Hybrid Retrieval & Streaming Grounded Q&A:** Combines semantic cosine similarity (`768-dim`) and lexical matching (`BM25` locally / `tsvector` GIN in Postgres) via **Reciprocal Rank Fusion (RRF, `k=60`)**, streams live responses over **Server-Sent Events (`SSE`)**, and renders clickable `[Page X]` pills synced with the side-by-side reader pane.
- **Interactive Study Quiz Flashcards:** Generates concept/method/finding Q&A flashcards with mastery tracking and Markdown study-pack export.

---

## 2. Project Folder & File Structure

```text
Gen Ai Project/
├── api/
│   └── index.py                           # Vercel serverless FastAPI entrypoint
├── backend/
│   ├── app/
│   │   ├── __init__.py
│   │   ├── main.py                        # FastAPI app factory, GZip, CORS, error handler, routers, /static mount
│   │   ├── config.py                      # Pydantic Settings (Gemini, Neon, Twilio, SMTP, limits, paths)
│   │   ├── dependencies.py                # Singleton DI providers & strict Bearer JWT auth (`get_current_user`)
│   │   ├── models.py                      # All Pydantic v2 request/response/domain schemas
│   │   ├── routers/
│   │   │   ├── __init__.py
│   │   │   ├── health.py                  # GET /api/health & GET /api/eval
│   │   │   ├── auth.py                    # Register, SMS/Email OTP, Login, Forgot Password, Neon Auth, Delete Account
│   │   │   ├── documents.py               # Upload, Sample PDF, Search, Pages, Raw PDF, Summarize, Chat, Ask/SSE, Quiz
│   │   │   └── realtime.py                # Sealed live SQL query endpoints for Neon Realtime (JWE capabilities)
│   │   ├── services/
│   │   │   ├── __init__.py
│   │   │   ├── pdf_processor.py           # `pypdf` extraction, cleaning, recursive overlapping chunking, Sample PDF
│   │   │   ├── retrieval.py               # Tokenizer/stemmer, L2 normalize, Cosine, Okapi BM25, Hybrid RRF (`k=60`)
│   │   │   ├── llm_client.py              # `google-genai` wrapper + retries + subword/stem fallback vectorizer
│   │   │   ├── nlp_engine.py              # Pure-Python ML classifier inference + TextRank + MMR summarizer/QA/quiz
│   │   │   ├── trained_weights.json       # Trained 5-class Softmax weights exported by `train_paperlens_model.py`
│   │   │   ├── summarizer.py              # Direct / Map-Reduce / Trained NLP summarization orchestrator
│   │   │   ├── qa_engine.py               # Prompt builder, SSE streaming, intent-aware fallback Q&A
│   │   │   ├── quiz_engine.py             # LLM JSON flashcard generator & trained NLP flashcard fallback
│   │   │   ├── store.py                   # `BaseStore`, `LocalSQLiteStore`, and `NeonPostgresStore` (+ pg8000 pooling & S3)
│   │   │   ├── neon_auth_client.py        # Async HTTP client for Managed Neon Auth (Better Auth)
│   │   │   ├── notifier.py                # Email validation, phone formatting (+91 default), SMTP & Twilio/Fast2SMS OTP
│   │   │   └── realtime.py                # AES-256-GCM Direct JWE capability sealer for Neon Realtime
│   │   └── web/
│   │       ├── __init__.py
│   │       ├── router.py                  # HTML page routes (`GET /`, `/workspace`, `/login`)
│   │       ├── pages.py                   # Server-side Python HTML templates & inline SVG icons
│   │       └── static/
│   │           ├── styles.css             # Dark Studio UI theme, responsive grid, prose Markdown, flashcard styles
│   │           ├── app.js                 # Client runtime (auth views, offline cache, SSE streaming, Markdown, quiz, PDF reader)
│   │           └── cards/                 # Feature showcase SVG illustrations (6 cards)
│   │               ├── cited-qa.svg
│   │               ├── cross-pdf.svg
│   │               ├── exec-brief.svg
│   │               ├── reader-sync.svg
│   │               ├── study-pack.svg
│   │               └── study-quiz.svg
│   ├── eval/
│   │   ├── evaluate_rag.py                # Automated Hit@1, Hit@3, MRR & ROUGE-1/ROUGE-L benchmark runner
│   │   ├── eval_results.json              # Latest evaluation metrics output
│   │   └── model_training_metrics.json    # Latest classifier validation & per-class F1 training report
│   ├── tests/
│   │   └── test_pipeline.py               # Pytest unit + FastAPI TestClient integration suite (12 tests)
│   ├── check_config.py                    # CLI diagnostic verifying Neon Postgres, Auth, S3, SMS, and Gemini
│   ├── Dockerfile                         # Container definition for Docker / Render deployment
│   └── requirements.txt                   # Full local + test dependencies (includes `pytest`)
├── ml_finetuning/
│   ├── train_paperlens_model.py           # Trains Softmax Rhetorical Classifier -> `trained_weights.json`
│   └── finetune_flan_t5_lora.py           # Optional Google Colab GPU LoRA seq2seq training (`google/flan-t5-base`)
├── neon/
│   └── schema.sql                         # Postgres + `pgvector` schema, HNSW/GIN indexes, & `match_chunks_hybrid` SQL RPC
├── .env.example                           # Safe template listing all supported environment variables (no secrets)
├── .gitignore                             # Excludes `.env*`, `.venv/`, `data/`, `uploads/`, `.vercel/`
├── .vercelignore                          # Keeps Vercel lambda bundle minimal (<50 MB)
├── neon.ts                                # Neon CLI infrastructure config (Auth, S3 `pdfs` bucket, Realtime origins)
├── package.json                           # Neon CLI config/env tooling metadata (`@neon/config`, `@neon/env`)
├── requirements.txt                       # Lean production dependencies for Vercel serverless (`<50 MB`)
├── start_dev.ps1                          # One-click PowerShell dev server launcher (`http://localhost:8000`)
├── vercel.json                            # Vercel build & routing rules (`api/index.py` + `backend/app/**`)
├── docs/
│   ├── INTERVIEW_NOTES.md                 # Plain-language architecture & RAG interview notes
│   ├── MODEL_CARD.md                      # Rhetorical classifier benchmark & limitations
│   └── PROJECT_WORKFLOW_AND_GUIDE.md      # This complete architecture, file & workflow guide
└── README.md                              # Project summary & quick start
```

---

## 3. Detailed File-by-File Reference

### A. Root Configuration & Deployment Files

| File | Purpose & Responsibility | Team Owner |
|---|---|---|
| [vercel.json](file:///a:/Gen%20Ai%20Project/vercel.json) | Routes all traffic `/(.*)` to `api/index.py`, packages `backend/app/**`, enforces `50mb` lambda limit. | DevOps / Backend |
| [api/index.py](file:///a:/Gen%20Ai%20Project/api/index.py) | Adds `backend/` to `sys.path` and exports FastAPI `app` for Vercel Python runtime. | DevOps / Backend |
| [requirements.txt](file:///a:/Gen%20Ai%20Project/requirements.txt) | Lean production dependencies installed by Vercel (`fastapi`, `pypdf`, `google-genai`, `pg8000`, `boto3`, etc.). **Never add PyTorch/heavy libs here.** | Backend / ML |
| [backend/requirements.txt](file:///a:/Gen%20Ai%20Project/backend/requirements.txt) | Same runtime dependencies plus `pytest>=8.3.0` for local dev and CI tests. | Backend / QA |
| [.vercelignore](file:///a:/Gen%20Ai%20Project/.vercelignore) | Prevents `.venv`, `ml_finetuning`, `tests`, `eval`, `.env*`, and `node_modules` from bloating Vercel uploads. Keeps `backend/app/services/trained_weights.json`. | DevOps |
| [neon.ts](file:///a:/Gen%20Ai%20Project/neon.ts) | Declarative Neon IaC enabling Neon Auth, private S3 bucket `pdfs`, and Realtime origins. | Database / Cloud |
| [neon/schema.sql](file:///a:/Gen%20Ai%20Project/neon/schema.sql) | Postgres DDL enabling `vector` extension, creating tables, HNSW/GIN indexes, and `match_chunks_hybrid(...)` RRF SQL function. | Database |
| [docker-compose.yml](file:///a:/Gen%20Ai%20Project/docker-compose.yml) | Zero-account local Docker Compose stack (+ optional `postgres` and `ollama` profiles). | DevOps |
| [start_dev.ps1](file:///a:/Gen%20Ai%20Project/start_dev.ps1) | Launches `backend\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8000`. | Everyone |
| [.env.example](file:///a:/Gen%20Ai%20Project/.env.example) | Template for `backend/.env` documenting Gemini, Neon, S3, Twilio SMS, SMTP, and limit variables. | Everyone |

### B. Core Backend Application (`backend/app/`)

| File | Key Symbols & Behavior | Team Owner |
|---|---|---|
| [config.py](file:///a:/Gen%20Ai%20Project/backend/app/config.py) | `Settings`, `get_settings()`. Loads `.env` / `.env.local` consistently whether run from root or `backend/`. Automatically maps `data_dir` & `uploads_dir` to `/tmp/...` when `VERCEL` env is present, or `backend/data` & `backend/uploads` locally. Resolves HMAC secret (`resolve_hmac_secret`). | Backend |
| [models.py](file:///a:/Gen%20Ai%20Project/backend/app/models.py) | Pydantic v2 models: `DocumentSummary` (`direct`, `map_reduce`, `trained_nlp`, `extractive_fallback`), `DocumentInfo`, `SourceCitation`, `AskRequest/Response`, `QuizCard/Response`, Auth & OTP models, `SystemStatus`. | Backend / Frontend |
| [dependencies.py](file:///a:/Gen%20Ai%20Project/backend/app/dependencies.py) | `get_store()`, `get_ai_client()`, `get_current_user()` (parses `Authorization: Bearer <token>` and verifies identity via `store.verify_user`). Zero anonymous workspace access. | Backend |
| [main.py](file:///a:/Gen%20Ai%20Project/backend/app/main.py) | `create_app()` mounts GZip (`>=500B`), CORS, global `500` JSON exception handler (preserving CORS headers), API routers, web router, and `/static`. | Backend |

### C. API Routers (`backend/app/routers/`)

| Router | Prefix & Responsibilities | Team Owner |
|---|---|---|
| [health.py](file:///a:/Gen%20Ai%20Project/backend/app/routers/health.py) | `/api/health` (storage backend, Gemini status, Neon flags), `/api/eval` (reads `eval_results.json` or triggers offline evaluation). | Backend / QA |
| [auth.py](file:///a:/Gen%20Ai%20Project/backend/app/routers/auth.py) | Complete dual-mode auth: **Neon Auth routes** (`/neon/register`, `/neon/login`, `/neon/verify-email`, `/neon/forgot-*` + pre-registration Twilio SMS OTP via `/phone-otp/*`) and **Local Auth routes** (`/register/start`, `/register/verify`, `/login`, `/forgot-password/*`). Also serves `/me`, `/bootstrap`, and `DELETE /account`. | Backend |
| [documents.py](file:///a:/Gen%20Ai%20Project/backend/app/routers/documents.py) | Handles PDF upload/dedup/sample creation, listing, page extraction view, raw PDF download, delete, `POST /search`, `POST /summarize` (with DB caching), `GET/DELETE /messages`, `POST /quiz`, `POST /ask`, and `POST /ask/stream` (SSE). | Backend / AI |
| [realtime.py](file:///a:/Gen%20Ai%20Project/backend/app/routers/realtime.py) | Seals scoped SQL statements into AES-256-GCM JWE capability tokens for `@neon/realtime` (`/documents-live`, `/messages-live`, `/usage-live`). | Backend / Cloud |

### D. AI, Retrieval & Storage Services (`backend/app/services/`)

| Service | Key Logic & Responsibility | Team Owner |
|---|---|---|
| [pdf_processor.py](file:///a:/Gen%20Ai%20Project/backend/app/services/pdf_processor.py) | `extract_pdf_pages()` validates encryption/page count/min text (`>=30` chars); `_split_text_recursive()` chunks along `\n\n`, `\n`, `. `, `' '` (`900` chars, `160` overlap); `build_sample_pdf_bytes()` builds the 3-page sample whitepaper. | AI / Backend |
| [retrieval.py](file:///a:/Gen%20Ai%20Project/backend/app/services/retrieval.py) | `_light_stem()`, `tokenize()`, `l2_normalize()`, `cosine_similarity()`, `compute_bm25_scores()` (`k1=1.5, b=0.75`), and `hybrid_rank_chunks()` fusing semantic (`0.85/(60+rank)`) + BM25 (`1.15/(60+rank)`). | AI / ML |
| [llm_client.py](file:///a:/Gen%20Ai%20Project/backend/app/services/llm_client.py) | `GeminiAIClient` wrapping `google-genai` Interactions (`gemini-4-hydrogen`, `gemini-3.5-flash-lite`) and 768-dim MRL embeddings (`gemini-embedding-001`) with exponential backoff retries. When no API key is set, `_deterministic_fallback_embedding()` builds 768-dim word + prefix-stem + char-3gram + bigram + numeric vectors. | AI / ML |
| [nlp_engine.py](file:///a:/Gen%20Ai%20Project/backend/app/services/nlp_engine.py) | **Core built-in ML/NLP engine** (`paperlens-ml-v1`): unwraps PDF lines, removes repeated headers/footers, runs 20-feature Softmax classifier (`trained_weights.json`) + TextRank graph + MMR (`_select_mmr`), synthesizes 4 summary formats (`synthesize_summary`), question-intent answers (`synthesize_qa_answer`), and flashcards (`synthesize_flashcards`). | AI / ML |
| [trained_weights.json](file:///a:/Gen%20Ai%20Project/backend/app/services/trained_weights.json) | Pre-trained standardization means/stds, weights, and biases for the 5-class sentence classifier (`paperlens-rhetorical-softmax-v1`). | AI / ML |
| [summarizer.py](file:///a:/Gen%20Ai%20Project/backend/app/services/summarizer.py) | Routes `<= 28,000` chars to Gemini Direct, `> 28,000` chars to Gemini Map-Reduce (`11,000`-char batches), or `nlp_engine.synthesize_summary` when offline or on Gemini error fallback. | AI / ML |
| [qa_engine.py](file:///a:/Gen%20Ai%20Project/backend/app/services/qa_engine.py) | Retrieves evidence (`retrieve_evidence`), persists user + assistant messages in DB, increments daily query count, streams SSE frames (`sources` -> `token` -> `done`), and falls back smoothly to `synthesize_qa_answer`. | AI / ML |
| [quiz_engine.py](file:///a:/Gen%20Ai%20Project/backend/app/services/quiz_engine.py) | Samples up to 18 evenly distributed chunks across PDF; parses strict JSON flashcards from Gemini or generates flashcards via `synthesize_flashcards`. | AI / ML |
| [store.py](file:///a:/Gen%20Ai%20Project/backend/app/services/store.py) | `BaseStore` interface with two complete implementations: `LocalSQLiteStore` and `NeonPostgresStore` (custom `pg8000` SSL pooler, `_bind_simple_sql`, `match_chunks_hybrid` calls, Neon S3 boto3 upload/download with Postgres `bytea` fallback). | Database / Backend |
| [neon_auth_client.py](file:///a:/Gen%20Ai%20Project/backend/app/services/neon_auth_client.py) | Integrates with Neon Better Auth REST endpoints (`/sign-in/email`, `/sign-up/email`, `/email-otp/*`, `/request-password-reset`, `/reset-password`). | Backend / Auth |
| [notifier.py](file:///a:/Gen%20Ai%20Project/backend/app/services/notifier.py) | Enforces real email validation (rejects placeholder/disposable domains), E.164 phone normalization (defaults `+91`), sends real SMS via Twilio Verify / Twilio SMS / Fast2SMS / webhook, and sends email OTPs via SMTP. | Backend / Auth |
| [realtime.py](file:///a:/Gen%20Ai%20Project/backend/app/services/realtime.py) | Implements `seal_live_query()` producing AES-256-GCM Direct JWE capabilities (`nrt_live_1...` secret). | Cloud / Backend |

### E. Frontend Web UI (`backend/app/web/`)

| File | Responsibility | Team Owner |
|---|---|---|
| [router.py](file:///a:/Gen%20Ai%20Project/backend/app/web/router.py) | Serves `/`, `/workspace`, and `/login` HTML shells with `DOCUMIND_BOOT` flags (`neon_auth_enabled`, `twilio_sms_enabled`, `initial_view`). | Frontend / Backend |
| [pages.py](file:///a:/Gen%20Ai%20Project/backend/app/web/pages.py) | Renders full HTML for Landing page, Auth card views (7 views including eye toggles, OTP verification, 3-step forgot password), Studio Workspace (`Library`, `Summarize`, `Ask AI`, `Study Quiz`, `PDF/Text Reader`), and Command Palette (`Ctrl+K`). | Frontend |
| [styles.css](file:///a:/Gen%20Ai%20Project/backend/app/web/static/styles.css) | Complete responsive styling (`--bg-canvas: #090b10`), marketplace cards, markdown headings (`h1`–`h4`), citation pills, chat bubbles, flashcard UI, mobile breakpoints (`1120px`, `960px`, `560px`). | Frontend |
| [app.js](file:///a:/Gen%20Ai%20Project/backend/app/web/static/app.js) | Manages JWT parsing (both 2-part local HMAC and 3-part Neon JWTs in `readFreshToken()`), auth state machine, `localStorage` offline caching (low-internet optimization), fetch timeouts/retries, SSE parsing, Markdown-to-HTML rendering, Quiz state, and PDF blob/text navigation. | Frontend |
| [static/cards/*.svg](file:///a:/Gen%20Ai%20Project/backend/app/web/static/cards/) | 6 custom vector illustrations displayed on Landing workflow showcase cards. | Frontend / Design |

---

## 4. End-to-End Application Workflows

### Workflow 1: Authentication, Phone OTP & Security Gate

```text
User visits / or /workspace
   │
   ├── No valid JWT in localStorage (`readFreshToken()` supports 2-part HMAC & 3-part JWT)
   │     ├── At `/`          -> Shows Public Landing Overview (`#landing-view`)
   │     └── At `/workspace` -> Redirects immediately to `/login`
   │
   ├── Registration (`/login?mode=register`):
   │     1. Validate Email (rejects invalid & disposable domains via `validate_real_email`)
   │     2. Normalize Phone (`+91` default -> E.164 via `validate_phone_number`)
   │     3. Validate Password (min 8 chars + letter + digit + confirm match)
   │     4. Send SMS OTP (`POST /api/auth/phone-otp/start` or `/register/start`) via Twilio Verify
   │     5. Verify OTP + Email Code -> Issue token & enter Workspace
   │
   ├── Forgot Password (3 Steps):
   │     1. Enter registered email -> send Reset OTP to email
   │     2. Enter Reset OTP + New Password -> verify & send Confirmation OTP to email
   │     3. Enter Confirmation OTP -> account ready to Sign In
   │
   └── Account Deletion (`DELETE /api/auth/account`):
         Deletes user chats, chunks, documents (including S3 objects), daily usage, and user record.
```

### Workflow 2: PDF Upload, Extraction & Indexing

```text
Client selects/drops PDF (<= 25 MB) -> POST /api/documents/upload
   │
   ├── Enforce daily free upload quota (`daily_usage`, default 10/day)
   ├── Compute SHA-256 `file_hash`
   ├── Extract page text (`pypdf.PdfReader`) -> clean whitespace/NULs
   ├── Reject empty, corrupted, encrypted, or image-only (<30 chars) PDFs -> HTTP 400
   ├── Recursive chunking (`chunk_size=900`, `overlap=160`) -> preserves page numbers
   ├── Generate 768-dim embeddings:
   │     ├── If `GEMINI_API_KEY` set -> Gemini `gemini-embedding-001` (MRL 768-dim + L2 normalize)
   │     └── If unset / error      -> `_deterministic_fallback_embedding` (word + stem + trigram + bigram)
   └── Persist:
         ├── PDF binary -> Neon Object Storage (S3 `pdfs` bucket) or Postgres `bytea` / local `uploads/`
         └── Metadata & chunks -> Neon Postgres (`document_chunks` with HNSW + GIN) or Local SQLite
```

### Workflow 3: Adaptive Summarization (4 Modes)

```text
User selects mode (Executive / Key Bullets / Detailed / Study Notes) & clicks Generate
   │
   ├── POST /api/documents/{id}/summarize { mode, force_refresh }
   │
   ├── If cached in `doc.summaries[mode]` and `not force_refresh` -> return immediately
   │
   ├── Else if `GEMINI_API_KEY` is configured:
   │     ├── Total chars <= 28,000 -> Direct Synthesis (`gemini-4-hydrogen`)
   │     └── Total chars >  28,000 -> Map-Reduce:
   │           1. Split into 11,000-char batches
   │           2. Map each batch using `gemini-3.5-flash-lite`
   │           3. Reduce all sections into final summary using `gemini-4-hydrogen`
   │
   └── Else (Built-in Trained Model `paperlens-ml-v1` / Gemini fallback on error):
         1. Unwrap wrapped PDF lines into complete paragraphs (`_rejoin_pdf_paragraphs`)
         2. Strip repeated running headers/footers across pages
         3. Extract 20 features per sentence -> classify (`overview|finding|method|definition|noise`)
         4. Build TF-IDF cosine graph -> PageRank centrality (`TextRank`)
         5. Select mode-weighted diverse sentences via Maximal Marginal Relevance (`MMR`)
         6. Format mode-specific Markdown + clickable `[Page X]` citations -> save to DB (`summaries` JSONB)
```

### Workflow 4: Hybrid RRF Retrieval & Grounded Streaming Q&A

```text
User submits question in Ask AI (`scope = "document" | "workspace"`)
   │
   ├── POST /api/documents/{id}/ask/stream
   ├── 1. Embed query into 768-dim vector
   ├── 2. Hybrid Retrieval (`top_k = 5`, `rrf_k = 60`):
   │        - Neon Postgres: `public.match_chunks_hybrid` (pgvector `<=>` + `ts_rank_cd` GIN FTS)
   │        - Local SQLite: `hybrid_rank_chunks` (`0.85/(60+sem_rank)` + `1.15/(60+bm25_rank)`)
   ├── 3. Persist user question in `chat_messages`
   ├── 4. SSE Event `sources` -> browser renders Source Evidence cards & relevance scores immediately
   ├── 5. Stream answer tokens (`SSE Event: token`):
   │        - If Gemini configured -> `stream_text()` grounded strictly in retrieved context
   │        - Else (`paperlens-ml-v1`) -> `synthesize_qa_answer()` detects intent (`definition`, `how`,
   │          `why`, `findings`, `limitations`, `exam_quiz`), scores sentences over full chunks,
   │          and streams grounded Markdown answer with `[Page X]` pills
   └── 6. Persist assistant answer + sources -> increment `daily_usage` -> SSE Event `done`
```

---

## 5. Database Schema & Storage Architecture

Defined in [neon/schema.sql](file:///a:/Gen%20Ai%20Project/neon/schema.sql) (mirrored in SQLite inside [store.py](file:///a:/Gen%20Ai%20Project/backend/app/services/store.py)):

1. **`public.documents`** — Document metadata (`id`, `user_id`, `filename`, `file_size_bytes`, `page_count`, `chunk_count`, `file_hash`, `storage_key`, `pdf_data`, `summaries` JSONB, `created_at`).
2. **`public.document_chunks`** — Chunk content + generated English `fts tsvector` (GIN indexed) + `embedding vector(768)` (HNSW `vector_cosine_ops` indexed). Cascading delete via `document_id`.
3. **`public.chat_messages`** — Persisted `'user'` and `'assistant'` messages + retrieved `sources` JSONB.
4. **`public.daily_usage`** — Per-user daily upload & query counters keyed by `(user_id, usage_date)`.
5. **`public.app_users` & `public.verification_challenges`** — Local/fallback verified accounts and hashed OTP challenges with expiry & attempt counters.
6. **`public.match_chunks_hybrid(...)`** — Postgres SQL RPC joining top `match_count * 4` semantic and keyword candidates for a specific `target_user_id` (enforcing strict tenant isolation at the database level) and fusing ranks via `1/(rrf_k + rank)`.

**Auto-Switching Storage (`STORAGE_MODE`):**
- `auto` (default): Uses `NeonPostgresStore` if `DATABASE_URL` or `DATABASE_URL_UNPOOLED` is configured; otherwise falls back seamlessly to `LocalSQLiteStore` (`backend/data/documind.db`).

---

## 6. Complete Web & REST API Reference

### Web Pages (`backend/app/web/router.py`)
- `GET /` — Public SaaS Landing Showcase (or switches automatically in JS to `#workspace-view` if authenticated)
- `GET /workspace` — Direct Authenticated Studio Workspace (redirects to `/login` if unauthenticated)
- `GET /login?mode=login|register` — Auth Gate (Sign In, Register + OTP, Forgot Password 3-step flow)

### System & Evaluation (`backend/app/routers/health.py`)
- `GET /api/health` — Returns backend readiness, `storage_backend`, `llm_configured`, Neon feature flags, and configured model IDs
- `GET /api/eval` — Returns cached `eval_results.json` or executes offline RAG benchmark

### Authentication (`backend/app/routers/auth.py`)
- `GET /api/auth/mode` — Reports `neon_auth_enabled` and `twilio_sms_enabled`
- `GET /api/auth/me` — Returns authenticated `UserProfile` + daily usage
- `GET /api/auth/bootstrap` — Returns `UserProfile` + user's `documents` list in one fast call
- `POST /api/auth/phone-otp/start` & `/phone-otp/verify` — Pre-signup SMS OTP delivery & verification
- `POST /api/auth/register/start` & `/register/verify` — Local auth 2-factor registration (email + phone OTP)
- `POST /api/auth/login` — Local auth email/password login returning Bearer token
- `POST /api/auth/forgot-password/start|submit|verify` — Local 3-step password reset with final email verification
- `POST /api/auth/neon/login|register|verify-email|forgot-start|forgot-reset|forgot-verify` — Neon Managed Auth integration
- `DELETE /api/auth/account` — Permanently deletes user workspace & account

### Documents & AI (`backend/app/routers/documents.py` — All require Bearer JWT)
- `GET /api/documents` — List caller's PDFs
- `POST /api/documents/upload` — Upload & index PDF (`multipart/form-data`)
- `POST /api/documents/sample` — Load built-in 3-page sample PDF (`PaperLens_RAG_Guide.pdf`)
- `POST /api/documents/search` — Hybrid passage search across caller's PDFs (`Ctrl+K` Command Palette)
- `GET /api/documents/{id}` / `DELETE /api/documents/{id}` — Inspect metadata or delete PDF
- `GET /api/documents/{id}/file` — Stream/download raw PDF binary (`application/pdf`)
- `GET /api/documents/{id}/pages` — Return extracted text page-by-page for fast low-bandwidth reader view
- `POST /api/documents/{id}/summarize` — Summarize document (`executive`, `bullets`, `detailed`, `study_notes`)
- `GET /api/documents/{id}/messages` & `DELETE /api/documents/{id}/messages` — Load or clear chat history
- `POST /api/documents/{id}/ask` — Synchronous grounded Q&A
- `POST /api/documents/{id}/ask/stream` — Streaming grounded Q&A via SSE (`sources`, `token`, `done`, `error`)
- `POST /api/documents/{id}/quiz` — Generate interactive study flashcards

### Neon Realtime (`backend/app/routers/realtime.py` — Require Bearer JWT)
- `POST /api/realtime/documents-live`
- `POST /api/realtime/messages-live`
- `POST /api/realtime/usage-live`

---

## 7. ML Training & RAG Evaluation Pipeline

### A. Training the Built-In Rhetorical Classifier (CPU, < 1 sec)
```powershell
backend\.venv\Scripts\python.exe ml_finetuning\train_paperlens_model.py
```
- **Dataset:** Curated multi-domain labeled sentences (`overview`, `finding`, `method`, `definition`, `noise`) + optional custom dataset via `--jsonl path/to/data.jsonl` (`{"text": "...", "label": "finding", "page_number": 2, "rel_pos": 0.6}`).
- **Output:** Updates `backend/app/services/trained_weights.json` (Validation Accuracy: `0.9200`, Macro-F1: `0.9167`) and `backend/eval/model_training_metrics.json`.

### B. Running the RAG & Summarization Benchmark
```powershell
backend\.venv\Scripts\python.exe backend\eval\evaluate_rag.py
# Or test live Gemini embeddings & generation (requires GEMINI_API_KEY):
backend\.venv\Scripts\python.exe backend\eval\evaluate_rag.py --live
```
Compares **BM25-only**, **Dense-only**, and **Hybrid RRF** (`Hit@1`, `Hit@3`, `MRR`, latency) and computes `ROUGE-1 / ROUGE-L F1` on the real `synthesize_summary` output, saving metrics to `backend/eval/eval_results.json`.

### C. Optional GPU Seq2Seq Fine-Tuning (Google Colab T4)
```bash
pip install -q transformers datasets peft accelerate evaluate rouge_score
python ml_finetuning/finetune_flan_t5_lora.py
```
Fine-tunes `google/flan-t5-base` using PEFT LoRA (`r=16`, `alpha=32`) on `billsum` for research/report comparison against cloud LLM generation.

---

## 8. Local Setup & Environment Configuration

### First-Time Setup (Windows PowerShell)
```powershell
# 1. Clone repo & create virtual environment inside backend/
cd backend
python -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements.txt

# 2. Configure local environment
cd ..
Copy-Item .env.example backend\.env

# 3. For purely offline/local testing (no Neon or Twilio required):
# Inside backend/.env set:
#   STORAGE_MODE=local
#   DEV_OTP_PREVIEW=true

# 4. Verify setup & run app
backend\.venv\Scripts\python.exe backend\check_config.py
.\start_dev.ps1
```
Open **http://localhost:8000** (or **http://localhost:8000/docs** for interactive OpenAPI Swagger docs).

### Important Environment Variables (`.env.example`)
- **AI Models:** `GEMINI_API_KEY` (server-side owner key only — never exposed in UI), `GEMINI_MODEL` (`gemini-4-hydrogen`), `GEMINI_FAST_MODEL` (`gemini-3.5-flash-lite`), `GEMINI_EMBEDDING_MODEL` (`gemini-embedding-001`), `EMBEDDING_DIMENSION` (`768`).
- **Storage & Database:** `STORAGE_MODE` (`auto` | `local` | `neon`), `DATABASE_URL`, `DATABASE_URL_UNPOOLED`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_ENDPOINT_URL_S3`, `AWS_REGION`, `NEON_STORAGE_BUCKET`.
- **Auth & OTP:** `NEON_AUTH_BASE_URL`, `NEON_AUTH_JWKS_URL`, `DEV_OTP_PREVIEW` (`false` in production!), `DEFAULT_PHONE_COUNTRY_CODE` (`+91`), `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_VERIFY_SERVICE_SID`, `SMTP_HOST`/`SMTP_USER`/`SMTP_PASSWORD`.

---

## 9. Group Collaboration & Deployment Checklist

### Division of Work Guidelines for Teammates
- **Frontend changes (`backend/app/web/pages.py`, `styles.css`, `app.js`):**
  Always bump the `?v=...` query string in `pages.py` (`styles.css?v=7`, `app.js?v=7`) whenever modifying CSS or JS so browsers do not serve stale cached assets. Verify `readFreshToken()` handles both 2-part and 3-part tokens cleanly.
- **Backend / Database changes (`store.py`, `neon/schema.sql`, routers):**
  Keep `LocalSQLiteStore` and `NeonPostgresStore` method signatures identical under `BaseStore`. Always filter every database query by `user_id` to preserve strict multi-tenant isolation.
- **ML / NLP changes (`nlp_engine.py`, `ml_finetuning/train_paperlens_model.py`):**
  Keep runtime dependencies inside `backend/app/` strictly pure Python / lightweight packages already in root `requirements.txt` so the Vercel deployment bundle stays well under the **50 MB** limit. Do not break `extract_sentence_features()` signature without re-running `ml_finetuning/train_paperlens_model.py` to regenerate `trained_weights.json`.

### Mandatory Pre-Push Verification Commands
Before merging any branch or deploying:
```powershell
$env:PYTHONPATH='backend'
backend\.venv\Scripts\python.exe -m pytest backend\tests\test_pipeline.py -v
backend\.venv\Scripts\python.exe backend\eval\evaluate_rag.py
```

### Security Rules (Never Violate)
1. **Never commit `.env`, `.env.local`, `backend/.env`, `.neon`, or `.vercel`** — `.gitignore` ignores them; always run `git status` before staging.
2. **Never add user-facing API key inputs** — only server environment credentials should be used for external AI calls.
3. **Production Deployment (Vercel):** `git push origin main` followed by `vercel --prod --yes` (only after verifying `pytest` passes locally).
