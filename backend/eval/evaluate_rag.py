"""Automated Retrieval & Summarization Evaluation Benchmark for DocuMind AI.

Compares BM25-only vs Dense-only vs Hybrid RRF retrieval (Hit@1, Hit@3, MRR)
and computes pure-Python ROUGE-1 / ROUGE-L scores for summarization quality.
Run locally:
    python eval/evaluate_rag.py
Run with live Gemini embeddings & generation (requires GEMINI_API_KEY):
    python eval/evaluate_rag.py --live
"""

import argparse
import asyncio
from collections import Counter
import json
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import get_settings
from app.services.llm_client import GeminiAIClient, _deterministic_fallback_embedding
from app.services.retrieval import compute_bm25_scores, cosine_similarity, hybrid_rank_chunks, tokenize

CORPUS_CHUNKS = [
    {
        "id": "ch-1",
        "document_id": "eval-doc",
        "filename": "genai_handbook.pdf",
        "page_number": 1,
        "chunk_index": 0,
        "content": (
            "Retrieval-Augmented Generation (RAG) grounds language model outputs in retrieved "
            "external passages, dramatically lowering hallucination rates in enterprise QA."
        ),
    },
    {
        "id": "ch-2",
        "document_id": "eval-doc",
        "filename": "genai_handbook.pdf",
        "page_number": 2,
        "chunk_index": 1,
        "content": (
            "Reciprocal Rank Fusion (RRF) merges ranked lists using score = 1 / (k + rank), "
            "where k=60 prevents top outliers from dominating multi-retriever combinations."
        ),
    },
    {
        "id": "ch-3",
        "document_id": "eval-doc",
        "filename": "genai_handbook.pdf",
        "page_number": 3,
        "chunk_index": 2,
        "content": (
            "Map-Reduce summarization splits long PDFs exceeding 28,000 characters into batches, "
            "summarizes each batch independently, and merges them in a final Reduce synthesis."
        ),
    },
    {
        "id": "ch-4",
        "document_id": "eval-doc",
        "filename": "genai_handbook.pdf",
        "page_number": 4,
        "chunk_index": 3,
        "content": (
            "Low-Rank Adaptation (LoRA) freezes pre-trained transformer weights and injects "
            "trainable rank-decomposition matrices (r=16, alpha=32) to cut GPU memory usage."
        ),
    },
    {
        "id": "ch-5",
        "document_id": "eval-doc",
        "filename": "genai_handbook.pdf",
        "page_number": 5,
        "chunk_index": 4,
        "content": (
            "pgvector stores dense embeddings inside PostgreSQL and supports HNSW indexing "
            "with cosine distance operators (<=>) alongside full-text GIN indexes."
        ),
    },
    {
        "id": "ch-6",
        "document_id": "eval-doc",
        "filename": "genai_handbook.pdf",
        "page_number": 6,
        "chunk_index": 5,
        "content": (
            "Matryoshka Representation Learning (MRL) lets embedding models truncate vectors from "
            "3072 down to 768 dimensions while preserving retrieval accuracy after L2 normalization."
        ),
    },
]

TEST_QUERIES = [
    {"query": "Why does RAG reduce hallucinations?", "expected_id": "ch-1"},
    {"query": "What constant k=60 is used in RRF formula?", "expected_id": "ch-2"},
    {"query": "How does Map-Reduce handle large PDFs?", "expected_id": "ch-3"},
    {"query": "Which LoRA hyperparameters r=16 and alpha=32 reduce memory?", "expected_id": "ch-4"},
    {"query": "How does pgvector index embeddings in Postgres?", "expected_id": "ch-5"},
    {"query": "How does Matryoshka truncation to 768 dims work?", "expected_id": "ch-6"},
]


def rouge_1_f1(prediction: str, reference: str) -> float:
    """Compute unigram ROUGE-1 F1 score."""
    pred_tokens = tokenize(prediction)
    ref_tokens = tokenize(reference)
    if not pred_tokens or not ref_tokens:
        return 0.0
    overlap = sum((Counter(pred_tokens) & Counter(ref_tokens)).values())
    precision = overlap / len(pred_tokens)
    recall = overlap / len(ref_tokens)
    if precision + recall == 0:
        return 0.0
    return round(2 * precision * recall / (precision + recall), 4)


def rouge_l_f1(prediction: str, reference: str) -> float:
    """Compute Longest Common Subsequence ROUGE-L F1 score."""
    a = tokenize(prediction)
    b = tokenize(reference)
    if not a or not b:
        return 0.0
    dp = [[0] * (len(b) + 1) for _ in range(len(a) + 1)]
    for i in range(1, len(a) + 1):
        for j in range(1, len(b) + 1):
            if a[i - 1] == b[j - 1]:
                dp[i][j] = dp[i - 1][j - 1] + 1
            else:
                dp[i][j] = max(dp[i - 1][j], dp[i][j - 1])
    lcs = dp[-1][-1]
    precision = lcs / len(a)
    recall = lcs / len(b)
    if precision + recall == 0:
        return 0.0
    return round(2 * precision * recall / (precision + recall), 4)


def _score_retriever(ranked_ids_per_query: list[list[str]], expected_ids: list[str]) -> dict:
    hit1 = 0
    hit3 = 0
    mrr_total = 0.0
    for ranked, expected in zip(ranked_ids_per_query, expected_ids):
        if ranked and ranked[0] == expected:
            hit1 += 1
        if expected in ranked[:3]:
            hit3 += 1
        if expected in ranked:
            mrr_total += 1.0 / (ranked.index(expected) + 1)
    total = len(expected_ids)
    return {
        "hit_at_1": round(hit1 / total, 4),
        "hit_at_3": round(hit3 / total, 4),
        "mrr": round(mrr_total / total, 4),
    }


async def run_benchmark(use_live_gemini: bool = False) -> dict:
    settings = get_settings()
    ai_client = GeminiAIClient(settings)
    live_mode = use_live_gemini and ai_client.is_configured

    texts = [c["content"] for c in CORPUS_CHUNKS]
    if live_mode:
        chunk_vecs = await ai_client.embed_texts(texts, task_type="RETRIEVAL_DOCUMENT")
        query_vecs = await ai_client.embed_texts(
            [q["query"] for q in TEST_QUERIES], task_type="RETRIEVAL_QUERY"
        )
    else:
        dim = settings.embedding_dimension
        chunk_vecs = [_deterministic_fallback_embedding(t, dim) for t in texts]
        query_vecs = [_deterministic_fallback_embedding(q["query"], dim) for q in TEST_QUERIES]

    candidates = [
        {**chunk, "embedding": vec} for chunk, vec in zip(CORPUS_CHUNKS, chunk_vecs)
    ]

    bm25_runs: list[list[str]] = []
    dense_runs: list[list[str]] = []
    hybrid_runs: list[list[str]] = []

    t0 = time.perf_counter()
    for q_item, q_vec in zip(TEST_QUERIES, query_vecs):
        query = q_item["query"]

        bm25_scores = compute_bm25_scores(query, texts)
        bm25_ranked = [
            CORPUS_CHUNKS[i]["id"]
            for i in sorted(range(len(texts)), key=lambda idx: bm25_scores[idx], reverse=True)
        ]
        bm25_runs.append(bm25_ranked)

        dense_scores = [cosine_similarity(q_vec, vec) for vec in chunk_vecs]
        dense_ranked = [
            CORPUS_CHUNKS[i]["id"]
            for i in sorted(range(len(texts)), key=lambda idx: dense_scores[idx], reverse=True)
        ]
        dense_runs.append(dense_ranked)

        hybrid_hits = hybrid_rank_chunks(query, q_vec, candidates, top_k=len(candidates))
        hybrid_runs.append([hit.chunk_id for hit in hybrid_hits])

    latency_ms = round((time.perf_counter() - t0) * 1000 / len(TEST_QUERIES), 2)
    expected = [q["expected_id"] for q in TEST_QUERIES]

    reference_summary = (
        "RAG reduces hallucinations via grounded retrieval. Hybrid RRF (k=60) fuses BM25 and "
        "pgvector cosine similarity using 768-dim MRL embeddings, while Map-Reduce and LoRA "
        "enable scalable summarization and efficient fine-tuning."
    )
    sample_generated = (
        "Retrieval-Augmented Generation lowers hallucinations by grounding answers. Combining "
        "pgvector 768-dim embeddings with BM25 via RRF (k=60) improves retrieval, and Map-Reduce "
        "summarizes large PDFs alongside LoRA fine-tuning."
    )
    if live_mode:
        sample_generated, _ = await ai_client.generate_text(
            prompt="Summarize these technical notes in 2 sentences:\n" + "\n".join(texts),
            system_instruction="Be concise and factual.",
            temperature=0.1,
        )

    report = {
        "mode": "live_gemini" if live_mode else "offline_deterministic",
        "num_queries": len(TEST_QUERIES),
        "avg_retrieval_latency_ms": latency_ms,
        "retrieval": {
            "bm25_only": _score_retriever(bm25_runs, expected),
            "dense_only": _score_retriever(dense_runs, expected),
            "hybrid_rrf": _score_retriever(hybrid_runs, expected),
        },
        "summarization_rouge": {
            "rouge_1_f1": rouge_1_f1(sample_generated, reference_summary),
            "rouge_l_f1": rouge_l_f1(sample_generated, reference_summary),
        },
    }

    out_path = Path(__file__).resolve().parent / "eval_results.json"
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate DocuMind AI Retrieval & Summarization")
    parser.add_argument("--live", action="store_true", help="Use live Gemini API if configured")
    args = parser.parse_args()
    report = asyncio.run(run_benchmark(use_live_gemini=args.live))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
