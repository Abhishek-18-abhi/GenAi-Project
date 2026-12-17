# PaperLens Architecture & Engineering Interview Notes

A plain-language walkthrough of PaperLens's core design decisions, RAG pipeline mechanics, failure-handling guarantees, and engineering trade-offs.

---

## 1. Chunking Choices (`backend/app/services/pdf_processor.py`)

- **Default Window (`900` characters, `160` overlap):** Short `500`-char chunks preserve tight precision but often sever multi-sentence definitions or tables across boundaries; long `1500`-char chunks dilute cosine similarity when a single chunk discusses 3 unrelated subtopics. In our 56-question ablation across real PDFs (`backend/eval/EVAL_REPORT.md`), `(900, 160)` delivered `0.9107` Hit@3 and `0.7729` MRR cleanly balancing context completeness and ranking sharpness.
- **Heading & Section Awareness:** Before fixed-size recursive splitting, `_split_sections_with_headings` detects numeric headings (`1. Introduction`), Markdown headings, and Title/ALL-CAPS headings, normalizing uppercase headings and attaching `section_heading` metadata to every chunk so downstream reranking boosts topical matches.
- **Tables & Scanned PDFs:** When `pdfplumber` detects tables, `format_markdown_table` preserves row/column alignment as Markdown instead of scrambling cells into unstructured prose. When extracted page text is too sparse (`< 25` chars), ingestion falls back to local Tesseract OCR (`pytesseract` + `pymupdf`) or Gemini Vision OCR instead of silently dropping scanned pages.

---

## 2. How Reciprocal Rank Fusion (RRF, `k = 60`) Works

BM25 lexical scores and vector cosine similarities live on incompatible numerical scales (`0..25+` unbounded vs. `0..1` bounded). Normalizing and adding raw scores is fragile when one distribution is skewed.

**Reciprocal Rank Fusion** ignores raw score magnitudes and merges **rank positions**:

$$\text{RRF}(d) = \frac{1}{k + \text{rank}_{\text{dense}}(d)} + \frac{1}{k + \text{rank}_{\text{BM25}}(d)}$$

With `k = 60`:
- A chunk ranked #1 by both dense and BM25 scores `1/61 + 1/61 = 0.0328`.
- `k = 60` dampens single-rank noise so a #1 outlier in only one signal doesn't automatically beat a chunk ranked #2 in both signals.
- In Postgres mode (`neon/schema.sql`), `match_chunks_hybrid` runs this exact formula inside SQL across `pgvector` `<=>` cosine distance and `ts_rank_cd` GIN full-text search.

---

## 3. Why Hybrid Retrieval Helps — and Where It Does Not

In our 56-question real PDF benchmark (`backend/eval/EVAL_REPORT.md`):
- **Where Hybrid Helps (`governance` category & paraphrased queries):** On the NIST AI Risk Management Framework (`governance`, `N = 9`), Hybrid RRF (`0.6389` MRR) outperforms both BM25 Only (`0.6204` MRR) and Dense Only (`0.5407` MRR), and recovers when exact lexical tokens miss conceptual phrasing (`Dense` finds semantic paraphrases while `BM25` anchors exact acronyms like `MAP`, `MANAGE`, `LoRA`, `BLEU`). Adding second-stage cross-reranking (`Hybrid RRF + CrossRerank + MMR`) improves `Hit@1` from `0.6429` -> `0.6964` and `MRR` from `0.7729` -> `0.7976`.
- **Where Hybrid Does Not Beat Pure BM25:** In technical ML papers rich in unique proper nouns/acronyms (`architecture`, `exact_metric`), `BM25 Only` achieves `0.8036` MRR vs. `0.7729` for plain RRF because TF-IDF/BM25 exact-term weights already pinpoint formula/table pages, whereas hashed/dense vectors introduce mild topic blur when two pages share high-level vocabulary ("attention", "transformer"). Publishing both results transparently shows real diagnostic engineering rather than cherry-picking.

---

## 4. Map-Reduce Summarization (`backend/app/services/summarizer.py`)

- **Short PDFs (`<= 24,000` chars):** Single Direct synthesis pass preserves global narrative flow with `[Page X]` citations.
- **Large PDFs (`> 24,000` chars):** Context windows degrade ("lost in the middle") and hit token limits. PaperLens partitions chunks into sequential page batches (`~18,000` chars each), summarizes batches **concurrently in the Map phase** using `gemini_fast_model` bounded by `asyncio.Semaphore(4)`, and synthesizes the partial notes in a single **Reduce** pass on the primary model.
- **Resilience:** All LLM calls go through per-call timeouts (`35s`), exponential-backoff retries, and a shared `CircuitBreaker`. If an outage or circuit-open event occurs, exceptions are logged with tracebacks and the response returns explicit `degraded=true` + UI badge instead of failing silently.

---

## 5. How Hallucination Is Reduced

PaperLens layers five guardrails rather than trusting a prompt alone:
1. **Strict Grounding Prompt & Low Temperature (`0.15`):** Instructs the model to answer only from supplied excerpts and cite `[Page X]` inline.
2. **Conversational Query Rewriting (`rewrite_conversational_query`):** Expands vague follow-ups ("What are its limitations?") using recent conversation turns so retrieval fetches the right entity.
3. **Neighbor Expansion (`window = 1`) + MMR Diversity:** Expands adjacent chunks around top hits to avoid partial-paragraph cutoffs, while MMR prevents 5 copies of the same paragraph from crowding out answer context.
4. **Minimum Relevance Refusal Threshold (`_is_below_relevance_threshold`):** For factual queries where keyword overlap is `0` and max semantic similarity `< 0.12`, PaperLens skips LLM synthesis and returns `"I could not find this in the uploaded document(s)."` instead of guessing.
5. **Post-Generation Citation Verification (`verify_answer_citations`):** Parses every `[Page X]` cited in the model's answer, verifies `X` belongs to the retrieved or adjacent neighbor pages, strips unsupported page markers (`[unverified citation removed]`), and records them in `unsupported_citations`.

---

## 6. Security Model (`backend/app/`)

- **Stateless Rate Limiting & Login Lockout:** DB-backed fixed-window counters (`rate_limits` + `login_attempts`) work across ephemeral Vercel serverless instances, returning HTTP `429` + `Retry-After` on abuse and temporary lockouts after repeated failed logins.
- **Authentication & Passwords:** Passwords use `600,000`-iteration PBKDF2-SHA256 with constant-time `hmac.compare_digest` verification and transparent legacy-hash upgrades on login. Session JWTs support `HttpOnly`, `SameSite=Lax` cookies protected by double-submit `X-CSRF-Token` validation on state-changing routes.
- **Single-Use Server OTPs:** Email and phone OTP codes are stored server-side as hashes with `10`-minute TTL and a strict `5`-attempt cap before invalidation.
- **Startup Guards & Secret Hygiene:** When `VERCEL` or `APP_ENV=production` is set, startup refuses to boot if `DEV_OTP_PREVIEW=true` or `APP_SECRET` is missing. Error handlers return a generic safe message + `request_id` while keeping full tracebacks server-side.
- **SQL & Upload Defense:** Every SQLite and Postgres query uses native bound parameters (`?` / `%s` — zero string literal interpolation). Uploads verify `%PDF-` magic bytes, enforce streaming `25 MB` byte caps and `150`-page caps, and sanitize filenames. Strict CSP (`script-src 'self'`), HSTS, `X-Frame-Options: DENY`, `.vercelignore`, and `.pre-commit-config.yaml` (`gitleaks`) complete defense-in-depth.

---

## 7. What We Would Improve Next

1. **Quantized Sparse TF-IDF / Distilled Neural Reranker:** Upgrade the 20-feature offline classifier (`0.5767` test accuracy) to a compact n-gram logistic model (which scored `0.7090` on the same held-out test split) or an ONNX cross-encoder in Docker deployments.
2. **Async Postgres Driver (`psycopg3` Pool):** Replace synchronous `pg8000` + `asyncio.to_thread` wrappers with native async `psycopg_pool` for higher Postgres concurrency under burst traffic.
3. **CI Matrix with End-to-End Browser Tests & Scheduled Live LLM-Judge Eval:** Run Playwright UI regression tests on every PR alongside periodic live Gemini Faithfulness / Answer-Relevancy judge runs when API quota is budgeted.
4. **Vector HNSW Tuning & Chunk Deduplication by Document Section:** Store hierarchical parent-child chunk IDs natively in Postgres so neighbor expansion becomes a single indexed join.
