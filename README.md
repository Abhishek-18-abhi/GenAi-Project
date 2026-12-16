# PaperLens — AI PDF Summarization, Grounded Q&A & Study Studio

> **New to the group or onboarding onto the codebase?**  
> Read **[PROJECT_WORKFLOW_AND_GUIDE.md](./PROJECT_WORKFLOW_AND_GUIDE.md)** for the full file-by-file breakdown, workflow diagrams, API reference, database schema, ML training instructions, and deployment checklist.

**PaperLens** is a 100% Python Generative AI SaaS application for **PDF summarization** (Gemini Direct/Map-Reduce + built-in trained **`paperlens-ml-v1`** classifier & TextRank/MMR), **grounded Question Answering** using **Hybrid Retrieval (768-dim Dense Vectors + BM25 via Reciprocal Rank Fusion, `k=60`)**, streaming Server-Sent Events (`SSE`), clickable page citations, and active-recall **Study Flashcards**.

Live Production App: **https://documind-ai-xi-seven.vercel.app**

---

## Architecture Overview

```text
Python FastAPI Single-Server SaaS (UI + API + Vercel Serverless)
   ├── Web UI (backend/app/web/) -> /, /login, /workspace, /static/*
   │   ├── Public Landing Overview + Mandatory Login/OTP Gate (Neon Auth / Twilio Verify / Local OTP)
   │   ├── 4-Mode Summarizer (Executive, Key Bullets, Detailed, Study Notes) + Persistent DB Save
   │   ├── Streaming Grounded Chat (SSE) + Clickable [Page X] Citation Reader + Command Palette (Ctrl+K)
   │   └── Interactive Study Flashcards + Markdown Study Pack Export
   ├── AI, ML & Hybrid RAG Services (backend/app/services/)
   │   ├── pypdf Page Extractor & Overlapping Chunker (900 chars, 160 overlap)
   │   ├── Hybrid RRF Retriever (Dense Cosine + Okapi BM25 / Postgres GIN FTS, k=60)
   │   ├── Trained Rhetorical Role Classifier (`paperlens-ml-v1`) + TextRank + MMR (`nlp_engine.py`)
   │   └── Google GenAI SDK Client (`gemini-4-hydrogen`, `gemini-3.5-flash-lite`, `gemini-embedding-001`)
   └── Pluggable Persistence Layer (`store.py`)
       ├── Local Mode: SQLite (`backend/data/documind.db`) + Local PDFs (`backend/uploads/`)
       └── Cloud SaaS Mode: Neon Lakebase Postgres (`pgvector` HNSW + GIN) + Neon Auth + S3 Object Storage
```

---

## Project Structure

```text
├── api/
│   └── index.py                           # Vercel Python serverless entrypoint
├── backend/
│   ├── app/
│   │   ├── main.py                        # FastAPI app, CORS, GZip, error handler, /static mount
│   │   ├── config.py                      # Environment settings & dual local/Vercel path resolution
│   │   ├── dependencies.py                # Singleton DI & strict Bearer JWT verification
│   │   ├── models.py                      # Pydantic schemas
│   │   ├── routers/                       # health.py, auth.py, documents.py, realtime.py
│   │   ├── services/                      # pdf_processor, retrieval, llm_client, nlp_engine,
│   │   │                                  # trained_weights.json, summarizer, qa_engine, quiz_engine,
│   │   │                                  # store, neon_auth_client, notifier, realtime
│   │   └── web/                           # router.py, pages.py, static/{app.js, styles.css, cards/*.svg}
│   ├── eval/
│   │   ├── evaluate_rag.py                # Hit@1, Hit@3, MRR & ROUGE-1/ROUGE-L benchmark
│   │   ├── eval_results.json              # Latest benchmark output
│   │   └── model_training_metrics.json    # Rhetorical classifier validation metrics
│   ├── tests/
│   │   └── test_pipeline.py               # 12 Pytest unit + integration tests
│   ├── check_config.py                    # Neon, SMS & Gemini environment verification CLI
│   ├── Dockerfile                         # Container image definition
│   └── requirements.txt                   # Full dev + test dependencies
├── ml_finetuning/
│   ├── train_paperlens_model.py           # Trains 5-class Softmax classifier -> trained_weights.json
│   └── finetune_flan_t5_lora.py           # Optional Google Colab GPU LoRA seq2seq training
├── neon/
│   └── schema.sql                         # Postgres + pgvector tables, indexes, and hybrid RRF RPC
├── .env.example                           # Environment variable template
├── neon.ts / package.json                 # Neon infrastructure-as-code config
├── requirements.txt                       # Lean Vercel production dependencies (<50 MB lambda)
├── start_dev.ps1                          # Local Windows launcher (http://localhost:8000)
├── vercel.json / .vercelignore            # Vercel deployment config
├── PROJECT_WORKFLOW_AND_GUIDE.md          # Complete team guide & architecture documentation
└── README.md
```

---

## Quick Start (Local Development)

1. **Create environment & install dependencies:**
   ```powershell
   cd backend
   python -m venv .venv
   .\.venv\Scripts\pip.exe install -r requirements.txt
   cd ..
   Copy-Item .env.example backend\.env
   ```
2. **Start locally (SQLite + Local OTP preview for quick testing):**
   Set `STORAGE_MODE=local` and `DEV_OTP_PREVIEW=true` in `backend/.env` (or add your Neon + Twilio + Gemini credentials), then run:
   ```powershell
   .\start_dev.ps1
   ```
   Open **http://localhost:8000** (API Swagger docs at **http://localhost:8000/docs**).

---

## Verification, Training & Benchmarks

```powershell
# Run full automated backend test suite (12 tests)
$env:PYTHONPATH='backend'
backend\.venv\Scripts\python.exe -m pytest backend\tests\test_pipeline.py -v

# Re-train PaperLens 5-class sentence rhetorical classifier
backend\.venv\Scripts\python.exe ml_finetuning\train_paperlens_model.py

# Run Retrieval (BM25 / Dense / Hybrid RRF) & Summarization ROUGE benchmark
backend\.venv\Scripts\python.exe backend\eval\evaluate_rag.py
```

Latest verified metrics:
- **Classifier Validation (`model_training_metrics.json`):** `0.9200` Accuracy, `0.9167` Macro-F1
- **Offline Retrieval (`eval_results.json`):** `1.0` Hit@1, `1.0` Hit@3, `1.0` MRR (`3.18 ms` avg latency)

---

## Deployment (GitHub + Vercel + Neon)

1. Provision Neon Postgres + Auth + S3 storage (`neon init` / `neon deploy`, schema in `neon/schema.sql`).
2. Push to GitHub `main` and deploy to Vercel (`vercel --prod --yes`).
3. Keep all secrets inside Vercel Environment Variables / `.env*` files — never commit credentials or expose server API keys to the browser.
