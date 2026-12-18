# PaperLens — AI PDF Summarization, Grounded Q&A & Study Studio

> **Architecture & Interview Deep-Dive:** Read [`docs/INTERVIEW_NOTES.md`](./docs/INTERVIEW_NOTES.md) (chunking, RRF math, hybrid vs. BM25 trade-offs, hallucination guardrails, security model), [`docs/MODEL_CARD.md`](./docs/MODEL_CARD.md) (rhetorical classifier benchmarks & limitations), and [`docs/PROJECT_WORKFLOW_AND_GUIDE.md`](./docs/PROJECT_WORKFLOW_AND_GUIDE.md) (detailed module walkthrough).

**PaperLens** is a Generative AI Document Intelligence web application built on a **Python FastAPI backend** serving a zero-bundler **vanilla JavaScript, HTML, and CSS frontend**. It supports **PDF summarization** (Direct and Map-Reduce synthesis + local fallback NLP), **grounded conversational Question Answering** using **Hybrid Retrieval (Dense Vectors + Okapi BM25 / Postgres GIN FTS fused via Reciprocal Rank Fusion, `k=60`)**, **cross-document comparison**, **PyMuPDF citation highlighting**, **multilingual support** (English, Hindi, Marathi), **document collections & read-only share links**, and **Markdown / PDF export**.

Live Production App: **https://documind-ai-xi-seven.vercel.app**

---

## Architecture Overview

```mermaid
flowchart TD
    UI["Browser SPA (Vanilla JS / HTML / CSS + Web Speech STT/TTS)"] -->|Cookie JWT + X-CSRF-Token| API["FastAPI App (main.py)\nRate Limits, Security Headers, CSP, Request ID"]
    API --> AUTH["Auth & OTP Router\nPBKDF2 600k, Single-Use DB OTP, Lockout"]
    API --> DOCS["Ingestion & RAG Pipeline\npypdf / pdfplumber Tables / Tesseract or Vision OCR"]
    DOCS --> CACHE["SHA-256 Embedding Cache & Async Ingest Jobs"]
    API --> RAG["Hybrid RAG Engine\nQuery Rewrite -> Dense + BM25 RRF -> Cross-Rerank + MMR -> Neighbor Expansion -> Citation Verifier"]
    RAG --> LLM["Selectable LLM Provider\nGemini | Claude | Ollama | Local Fallback NLP"]
    API --> FEAT["Workspace Features\nFeedback / Eval Review, Compare PDFs, PyMuPDF Highlights, Collections, Share Links, Insights/Outline, PDF Export"]
    DOCS --> DB["Pluggable Persistence Repositories\nLocal SQLite + Filesystem  OR  Neon Postgres (pgvector) + S3"]
    RAG --> DB
    FEAT --> DB
```

![PaperLens RAG Ablation Chart](docs/screenshots/rag_ablation_chart.png)

![PaperLens Workspace Workflow Cards](docs/screenshots/workflow_cards_showcase.png)

---

## Project Structure

```text
├── api/
│   └── index.py                           # Vercel Python serverless entrypoint
├── backend/
│   ├── app/
│   │   ├── main.py                        # FastAPI lifespan, security headers, CSP, error sanitization
│   │   ├── config.py                      # Environment settings, provider config & startup guards
│   │   ├── dependencies.py                # Singleton DI, Bearer/cookie auth + CSRF validation
│   │   ├── models.py                      # Pydantic v2 schemas
│   │   ├── routers/                       # health.py, auth.py, documents.py, features.py, realtime.py
│   │   ├── services/                      # pdf_processor, retrieval, llm_client, llm_provider, nlp_engine,
│   │   │                                  # summarizer, qa_engine, quiz_engine, comparator, insights,
│   │   │                                  # exporter, multilingual, notifier, realtime, rate_limit, store
│   │   │   └── repositories/              # base, pg_conn, users_repo, documents_repo, chunks_repo,
│   │   │                                  # chat_repo, usage_repo, features_repo
│   │   └── web/                           # router.py, pages.py, static/{app.js, styles.css, cards/*.svg}
│   ├── eval/
│   │   ├── data/                          # 4 real public PDFs, 56-Q&A benchmark_qa.json, 1,250-sentence JSONL
│   │   ├── evaluate_rag.py                # Offline + optional LLM-judge RAG ablation & regression CLI
│   │   ├── eval_results.json              # Verified 56-question ablation output
│   │   ├── EVAL_REPORT.md                 # Detailed ablation tables
│   │   ├── ablation_chart.svg             # Vector comparison chart
│   │   └── model_training_metrics.json    # Rhetorical classifier 5-fold CV & held-out test metrics
│   ├── tests/
│   │   ├── test_pipeline.py               # Core pipeline, security, reliability & RAG tests (18 tests)
│   │   ├── test_coverage_modules.py       # Auth, notifier, Postgres pool & realtime tests (4 tests)
│   │   └── test_phase4_features.py        # Provider, multilingual, feedback, highlight, compare & export tests (3 tests)
│   ├── check_config.py                    # Startup model, Neon, and SMS validation CLI
│   ├── Dockerfile                         # Container image with /api/health HEALTHCHECK
│   └── requirements.txt                   # Full dev, PDF/OCR & test dependencies
├── docs/
│   ├── INTERVIEW_NOTES.md                 # Architecture Q&A & retrieval/security explanations
│   ├── MODEL_CARD.md                      # Rhetorical classifier card, confusion matrix & limits
│   ├── PROJECT_WORKFLOW_AND_GUIDE.md      # Complete file-by-file team guide
│   └── screenshots/                       # Exported chart and showcase visuals
├── ml_finetuning/
│   ├── train_paperlens_model.py           # Group-stratified 5-class classifier training + baselines
│   └── finetune_flan_t5_lora.py           # Optional LoRA fine-tuning script
├── neon/
│   └── schema.sql                         # Postgres + pgvector tables & hybrid RRF SQL function
├── .github/workflows/ci.yml               # Ruff + Mypy + Pytest (>=80% cov) + RAG regression CI
├── .ruff.toml / mypy.ini / pytest.ini     # Lint, type-check & test configuration
├── docker-compose.yml                     # Local zero-account Docker stack (+ optional postgres/ollama profiles)
├── requirements.txt                       # Lean Vercel production dependencies (<50 MB lambda)
├── .pre-commit-config.yaml                # Gitleaks secret detection hook
└── README.md
```

---

## Quick Start — Local Mode (No External Accounts Required)

You can run PaperLens completely locally without Gemini, Neon, or Twilio accounts using SQLite + deterministic offline NLP/embeddings (or a local **Ollama** server).

### Option A: Python Virtual Environment

1. **Create virtual environment & install dependencies:**
   ```powershell
   cd backend
   python -m venv .venv
   .\.venv\Scripts\pip.exe install -r requirements.txt
   cd ..
   Copy-Item .env.example backend\.env
   ```
2. **Verify local defaults in `backend/.env` (development only):**
   ```env
   APP_ENV=development
   STORAGE_MODE=local
   DEV_OTP_PREVIEW=true
   APP_SECRET=local-dev-secret-at-least-32-characters
   LLM_PROVIDER=gemini   # Or "ollama" for local Ollama inference, or leave GEMINI_API_KEY blank for offline NLP fallback
   ```
3. **Start the server:**
   ```powershell
   .\start_dev.ps1
   ```
   Open **http://localhost:8000** (Swagger API docs at **http://localhost:8000/docs**). With `DEV_OTP_PREVIEW=true` in local development, registration displays preview verification codes cleanly without an SMS provider.

### Option B: Docker Compose (Zero-Config Local Stack)

```bash
docker compose up --build
# Optional local Postgres + pgvector or Ollama:
# docker compose --profile postgres --profile ollama up --build
```

---

## Engineering Upgrades Implemented (Phases 0–4)

### Phase 0 — Security Hardening
- **Rate Limiting & Lockout:** DB-backed fixed-window rate limits (`429` + `Retry-After`) on login, OTP start/verify, upload, compare, and Q&A endpoints, plus temporary account lockout after repeated failed logins.
- **OTP & Password Safety:** Server-side hashed OTP challenges (single use, 10-minute expiry, max 5 attempts), `600,000`-iteration PBKDF2-SHA256 hashing with transparent legacy rehash on login, and fail-fast production startup checks blocking `DEV_OTP_PREVIEW=true` or empty `APP_SECRET`.
- **SQL & Upload Defense:** Native parameterized queries (`?` / `%s`) across SQLite and Postgres (`pg8000` transaction-pinned PgBouncer compatibility), `%PDF-` magic-byte verification, streaming size caps (`413`), page-count caps (`422`), and filename sanitization.
- **Web Security & Packaging:** Strict `Content-Security-Policy` (`script-src 'self'`), security headers, sanitized server error responses with `request_id`, `HttpOnly`/`SameSite` session cookies paired with double-submit `X-CSRF-Token`, `.vercelignore` excludes for data/secrets, and `.pre-commit-config.yaml` with `gitleaks`.

### Phase 1 — Reliability & Architecture
- **Explicit Fallback Telemetry:** Removed silent `except` fallbacks; failures log tracebacks server-side and return explicit `degraded=true` + `degraded_reason` surfaced in the UI as an `"Answered by local fallback model"` badge.
- **Resilience & Concurrency:** Added `CircuitBreaker`, `35s` request timeouts, exponential-backoff retries, Gemini/Ollama health validation in `/api/health?verify=true` & `check_config.py`, and `asyncio.Semaphore(4)` concurrent Map-Reduce batch summarization.
- **Modular Non-Blocking Repositories:** Decomposed monolithic persistence into `backend/app/services/repositories/` (`base`, `pg_conn`, `users_repo`, `documents_repo`, `chunks_repo`, `chat_repo`, `usage_repo`, `features_repo`) with blocking SQLite/PDF work offloaded via `asyncio.to_thread`.
- **Async Ingestion & Hash Caching:** Added `/api/documents/upload/async`, `/api/documents/jobs/{job_id}`, SSE `/stream`, and SHA-256 `embedding_cache` reuse for instant identical PDF re-uploads.

### Phase 2 — RAG Quality
- **Conversational Query Rewriting:** Condenses follow-up questions against recent chat turns before retrieval.
- **Reranking, MMR & Section Chunking:** Second-stage cross-reranking (`lexical_cross` or `llm` over top-20 candidates), MMR diversity filtering (`lambda=0.72`), heading-aware section splitting, and adjacent chunk expansion (`window=1`).
- **Citation Verification & Threshold Refusal:** Rejects off-topic factual queries below minimum relevance thresholds (`"I could not find this in the uploaded document(s)."`) and flags/removes hallucinated `[Page X]` citations not backed by retrieved or neighbor pages.
- **Tables & Scanned PDFs:** Extracts structured tables as Markdown via `pdfplumber` and falls back to Tesseract (`pytesseract` + `pymupdf`) or Gemini Vision OCR for scanned PDFs.

### Phase 3 — Real Benchmark Evaluation & CI
- **56-Question Public PDF Suite:** Built `backend/eval/data/benchmark_qa.json` across 4 real PDFs (`Attention Is All You Need`, `RAG`, `LoRA`, `NIST AI RMF 1.0`).
- **Deconfounded Classifier & Model Card:** Rebuilt `rhetorical_sentences.jsonl` (1,250 real sentences across PubMed 20k RCT + real PDF structural noise) with group-stratified splits, 5-fold CV, confusion matrix, and honest Majority / TF-IDF+LogReg comparisons (`docs/MODEL_CARD.md`).
- **GitHub Actions CI:** `.github/workflows/ci.yml` with `.ruff.toml`, `mypy.ini`, `pytest.ini`, and `.coveragerc` enforce `ruff check`, `mypy backend/app`, `pytest --cov-fail-under=80`, and RAG offline eval gates (`--fail-under-mrr 0.65 --fail-under-hit3 0.85`).

### Phase 4 — Product Features
1. **Selectable Multi-Provider LLM:** Choose `gemini`, `claude`, or `ollama` via `LLM_PROVIDER` (`backend/app/services/llm_provider.py`).
2. **Answer Feedback & Eval Review:** Thumbs up/down + optional improvement notes persisted to `answer_feedback` and aggregated in the workspace **Eval Review** modal (`/api/eval/feedback`).
3. **PyMuPDF Citation Highlighting:** `/api/documents/{id}/highlight` locates bounding boxes on cited PDF pages and renders highlighted page previews in the reader pane.
4. **Two-Document Comparison:** `/api/documents/compare` surfaces similarities, differences, and potential contradictions citing both documents.
5. **Multilingual EN / HI / MR:** Auto-detects Devanagari Hindi/Marathi or honors explicit UI language selection across Q&A and summaries.
6. **Collections & Read-Only Share Links:** Organize PDFs into folders (`/api/collections`) and publish revocable read-only `/share/{token}` snapshots.
7. **Glossary & Mind-Map Insights:** `/api/documents/{id}/insights` extracts key terminology and a hierarchical section outline tree with clickable page jumps.
8. **Markdown & PDF Export:** Download full summaries and Q&A transcripts as `.md` or generated `%PDF-` files (`/api/documents/{id}/export?format=pdf`).
9. **Voice Dictation & Read-Aloud:** Browser Web Speech API microphone input and per-answer Listen playback.

---

## Verified Evaluation & Benchmarks

Run all verification commands locally:

```powershell
# 1. Lint
backend\.venv\Scripts\python.exe -m ruff check backend

# 2. Full Pytest Suite (25 tests, >=80% coverage gate)
$env:PYTHONPATH='backend'
backend\.venv\Scripts\python.exe -m pytest backend\tests --cov=backend/app --cov-report=term-missing --cov-fail-under=80 -v

# 3. Offline 56-Question Real PDF RAG Benchmark & Ablation Gate
backend\.venv\Scripts\python.exe backend\eval\evaluate_rag.py --fail-under-mrr 0.65 --fail-under-hit3 0.85

# 4. Re-train Rhetorical Fallback Classifier (1,250 deconfounded sentences)
backend\.venv\Scripts\python.exe ml_finetuning\train_paperlens_model.py
```

### Real PDF Retrieval Ablation (`56` Questions across `4` Public PDFs, `$0.0000`/query offline)

| Configuration | Hit@1 | Hit@3 | Hit@5 | MRR | Avg Latency (ms/q) |
| --- | ---: | ---: | ---: | ---: | ---: |
| BM25 Only (`900/160`, `k=5`) | 0.6964 | 0.9107 | 0.9464 | **0.8036** | 33.37 |
| Dense Only (`900/160`, `k=5`) | 0.5357 | 0.8214 | 0.9464 | 0.6902 | 47.82 |
| **Hybrid RRF (`900/160`, `k=5`)** | 0.6429 | **0.9107** | 0.9464 | 0.7729 | 106.39 |
| Hybrid RRF + CrossRerank + MMR | **0.6964** | 0.8750 | 0.9464 | 0.7976 | 299.75 |
| Chunk=500, Overlap=100 (Hybrid) | 0.6429 | 0.8929 | 0.9464 | 0.7714 | 136.09 |
| Chunk=1500, Overlap=250 (Hybrid) | 0.6071 | 0.9286 | 0.9464 | 0.7634 | 103.09 |
| Chunk=900, Overlap=0 (Hybrid) | 0.6607 | **0.9286** | **0.9643** | 0.7946 | 100.87 |

- **GT-Page Citation Precision:** `0.4828` (exact ground-truth page cited in generated/extractive output)
- **LLM-as-Judge (QA Faithfulness & Summary Rubric):** `skipped_no_api_key` in offline mode; enabled automatically when `GEMINI_API_KEY` is configured (`secondary_rouge`: `ROUGE-1 F1 = 0.2717`, `ROUGE-L F1 = 0.1265`).

### Rhetorical Classifier Held-Out Test Results (`n = 189`, see [`docs/MODEL_CARD.md`](./docs/MODEL_CARD.md))

| Model (`held_out_test`, `n=189`) | Accuracy | Macro-F1 |
| --- | ---: | ---: |
| Majority Class Baseline (`definition`) | 0.1958 | 0.0655 |
| **PaperLens 20-Feature Softmax (`trained_weights.json`)** | **0.5767** | **0.5380** |
| Unigram+Bigram TF-IDF + L2 Logistic Regression Baseline | **0.7090** | **0.7060** |

---

## Design Decisions and Trade-offs

- **Zero-Bundler Vanilla JS Served by FastAPI vs. Separate Next.js Frontend:** Keeps single-origin deployment simple inside Vercel's Python runtime (`api/index.py`) without CORS preflight overhead or dual build pipelines, at the cost of manual DOM rendering (`escHtml`-guarded HTML strings) instead of typed React JSX.
- **Synchronous `pg8000` + `asyncio.to_thread` vs. Async `psycopg3`:** Avoids native binary wheels that push Vercel serverless deployments past the `50 MB` bundle ceiling (`requirements.txt` stays lean at root, while optional `pymupdf`/`pdfplumber`/`pytesseract` sit in `backend/requirements.txt` with `ImportError` guards).
- **20-Feature Compact Classifier vs. Heavy Neural Embeddings Locally:** Keeps zero-API fallback summarization instant on serverless cold starts, while explicitly acknowledging in `docs/MODEL_CARD.md` that a TF-IDF n-gram model outperforms it when lexical vocabulary dominates.

---

## Known Limitations

1. **LLM-as-Judge Offline Skip:** Faithfulness, answer relevancy, and summary rubric scores in `eval_results.json` require a live `GEMINI_API_KEY` and remain `skipped_no_api_key` during offline CI runs.
2. **Tesseract Binary Requirement for Scanned OCR:** Image-only PDFs require either a host `tesseract` binary (available via Docker/system packages) or live Gemini Vision OCR (`GEMINI_API_KEY`); pure Python Vercel lambdas skip Tesseract unless Vision OCR is enabled.
3. **Browser Voice APIs (`SpeechRecognition` / `speechSynthesis`):** Dictation and Read-Aloud rely on browser Web Speech support (Chrome/Edge) and may prompt or be unavailable in headless/unsupported browsers.
4. **Windows App Control & Local `mypy`:** On hardened Windows hosts blocking `.pyd` compiled mypy plugins, static type checks (`mypy backend/app`) are enforced cleanly in Ubuntu GitHub Actions CI (`.github/workflows/ci.yml`).
5. **Streaming Usage Telemetry Persistence in Stateless Serverless:** Background ingestion tasks work seamlessly in long-lived Uvicorn/Docker containers; on short-lived serverless invocations, very large multi-hundred-page PDFs should be uploaded in chunks or processed under persistent worker hosting.
