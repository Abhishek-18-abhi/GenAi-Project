# DocuMind AI — PDF Summarization & Hybrid RAG SaaS

A production-style Generative AI SaaS application for **PDF summarization** (Direct + Map-Reduce) and **grounded Question Answering** using **Hybrid Retrieval (Dense Semantic Vectors + BM25 via Reciprocal Rank Fusion)**, streaming Server-Sent Events, clickable page citations, and automated RAG evaluation.

## Architecture

```text
Python FastAPI Single-Server SaaS (UI + API on port 8000)
   ├── Pure Python-Served Web UI (/ , /login , /workspace , /static/*)
   │   ├── Drag & Drop PDF Upload + Lightweight Text-First / PDF Viewer
   │   ├── Auth Gate (Real Email Validation, Twilio Verify SMS OTP, Forgot Password, Delete Account)
   │   ├── Summary Modes (Executive, Key Bullets, Detailed Map-Reduce, Study Notes) + Flashcards
   │   └── Real-time Streaming Chat (SSE) + Expandable RRF Source Inspector + Local Offline Cache
   ├── Hybrid Retriever & PDF Pipeline
   │   ├── PDF Extractor & Overlapping Recursive Chunker (pypdf)
   │   ├── Hybrid Retriever: Dense Embeddings + BM25 fused via RRF (k=60)
   │   ├── Gemini Interactions API (gemini-4-hydrogen / gemini-3.5-flash-lite)
   │   └── Gemini Embeddings (gemini-embedding-001, 768-dim MRL L2-normalized)
         │
         ▼  Pluggable Persistence Layer
   ├── Local Mode (Default): SQLite + Local PDF Storage (zero cloud setup)
   └── Cloud SaaS Mode: Neon (Lakebase Postgres pgvector + GIN FTS + Neon Auth + Object Storage)
```

## Project Structure

```text
├── backend/
│   ├── app/
│   │   ├── main.py                # FastAPI app & CORS setup
│   │   ├── config.py              # Pydantic settings
│   │   ├── models.py              # Request/response schemas
│   │   ├── dependencies.py        # Auth & dependency singletons
│   │   ├── routers/               # /api/health, /api/auth, /api/documents, /api/realtime
│   │   ├── web/                   # Pure Python HTML SaaS UI + CSS + interactive client runtime
│   │   └── services/
│   │       ├── pdf_processor.py   # Page extraction + recursive chunking
│   │       ├── retrieval.py       # BM25 + Cosine + RRF hybrid search
│   │       ├── llm_client.py      # google-genai Interactions + Embeddings + retries
│   │       ├── store.py           # LocalSQLiteStore & NeonPostgresStore
│   │       ├── summarizer.py      # Direct & Map-Reduce summarization
│   │       └── qa_engine.py       # Grounded prompt + SSE streaming
│   ├── eval/
│   │   └── evaluate_rag.py        # Hit@1, Hit@3, MRR & ROUGE-1/ROUGE-L benchmark
│   ├── tests/
│   │   └── test_pipeline.py       # Unit + API integration tests
│   ├── Dockerfile
│   └── requirements.txt
├── start_dev.ps1                  # Single-command Python local launcher (port 8000)
├── neon.ts                        # Neon Infrastructure as Code (Auth + Object Storage)
├── neon/schema.sql                # Neon Lakebase Postgres + pgvector + Hybrid RRF RPC
├── ml_finetuning/
│   └── finetune_flan_t5_lora.py   # Optional Colab LoRA fine-tuning pipeline
├── render.yaml                    # Free Render Docker backend blueprint
└── .env.example
```

## Quick Start (Local Development)

### 1. Configure Environment Variables

Get a free Gemini API key from **Google AI Studio** (no credit card required), then copy `.env.example` into `backend/.env`:

```powershell
Copy-Item .env.example backend\.env
```

Edit `backend/.env` and set `GEMINI_API_KEY=...`.  
*(Even without a key, the app runs in Extractive BM25 Preview Mode so you can verify upload, chunking, hybrid retrieval, and UI flows immediately.)*

### 2. Run the Full Python App (Frontend + Backend on One Server)

```powershell
cd backend
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8000
```

Open `http://localhost:8000` (API docs at `http://localhost:8000/docs`).

Or run `.\start_dev.ps1` from the project root.

## Running Tests & RAG Evaluation Benchmarks

```powershell
cd backend
.\.venv\Scripts\python.exe -m pytest -v
.\.venv\Scripts\python.exe eval\evaluate_rag.py
# Or test live Gemini embeddings & generation:
.\.venv\Scripts\python.exe eval\evaluate_rag.py --live
```

## \$0 Cloud SaaS Deployment Guide

1. **Neon (Lakebase Postgres + `pgvector` + Neon Auth + Object Storage)**
   - Sign in with `neon login`, create & link your project (`neon init ...`), and run `neon deploy` to provision Neon Auth + the `pdfs` Object Storage bucket.
   - Apply `neon/schema.sql` against `DATABASE_URL_UNPOOLED` (or let FastAPI apply it automatically on startup).
   - Set `DATABASE_URL`, `DATABASE_URL_UNPOOLED`, `NEON_AUTH_BASE_URL`, `NEON_AUTH_JWKS_URL`, and `AWS_*` in `backend/.env`.
2. **Full App Hosting (Render Free Tier / Railway / Hugging Face Spaces Docker)**
   - Push this repo to GitHub and deploy the single `backend/Dockerfile` container with `GEMINI_API_KEY`, Neon env vars, and Twilio Verify env vars — both the Web UI (`/`) and API (`/api/*`) run inside the same Python server.
