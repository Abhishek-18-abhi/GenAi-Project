"""Train PaperLens's lightweight Multi-Class Sentence Rhetorical Role Classifier.

Trains a 5-class L2-regularized Softmax Logistic Regression model over the 20 shared
structural, lexical, and distributional features in `app.services.nlp_engine`:
    classes: overview | finding | method | definition | noise

Outputs:
    - backend/app/services/trained_weights.json (loaded at runtime in <1ms, zero heavy deps)
    - backend/eval/model_training_metrics.json (validation accuracy & per-class F1 report)

Usage:
    python ml_finetuning/train_paperlens_model.py
    python ml_finetuning/train_paperlens_model.py --jsonl path/to/custom_sentences.jsonl
"""

import argparse
import json
import math
from pathlib import Path
import random
import sys

ROOT_DIR = Path(__file__).resolve().parents[1]
BACKEND_DIR = ROOT_DIR / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services.nlp_engine import ROLE_CLASSES, extract_sentence_features  # noqa: E402

# Curated multi-domain labeled corpus: (text, rel_pos, page_number, label)
TRAINING_CORPUS: list[tuple[str, float, int, str]] = [
    # --- OVERVIEW ---
    ("This whitepaper presents a multi-tenant PDF intelligence platform designed to synthesize long documents with verifiable citations.", 0.02, 1, "overview"),
    ("We introduce an adaptive summarization framework that prevents context overflow in large technical manuals.", 0.05, 1, "overview"),
    ("This study investigates retrieval-augmented generation architectures for enterprise legal and academic corpora.", 0.04, 1, "overview"),
    ("Our project aims to bridge fast lexical search with dense semantic matching inside a lightweight web studio.", 0.08, 1, "overview"),
    ("The objective of this report is to evaluate cost-effective deployment topologies for serverless AI applications.", 0.06, 1, "overview"),
    ("In this chapter, we examine foundational principles of attention-based neural networks and sequence modeling.", 0.05, 1, "overview"),
    ("This paper proposes a unified hybrid pipeline for document indexing, active recall quiz generation, and cited Q&A.", 0.03, 1, "overview"),
    ("The primary purpose of this specification is to standardize cross-service authentication and encrypted session tokens.", 0.1, 1, "overview"),
    ("This document summarizes quarterly financial performance, operating margins, and regional growth initiatives.", 0.04, 1, "overview"),
    ("We present a compact training methodology for domain adaptation without requiring full model retraining.", 0.07, 1, "overview"),
    ("This guide provides an end-to-end overview of cloud database pooling and stateless serverless backend scaling.", 0.09, 1, "overview"),
    ("The study focuses on minimizing hallucination rates in automated scientific literature question answering.", 0.05, 1, "overview"),
    ("Senior full-stack machine learning engineer focused on distributed inference pipelines and production NLP systems.", 0.03, 1, "overview"),
    ("This manual outlines standard operating procedures, safety thresholds, and inspection checklists for plant engineers.", 0.06, 1, "overview"),
    ("An empirical survey of modern vector quantization techniques for high-throughput semantic search engines.", 0.02, 1, "overview"),
    ("This report examines renewable grid integration challenges across regional distribution substations.", 0.12, 1, "overview"),
    ("Our system is built to help students and researchers digest dense academic textbooks within seconds.", 0.08, 1, "overview"),
    ("The paper introduces a novel curriculum learning schedule for low-resource abstractive text summarization.", 0.04, 1, "overview"),
    ("This architecture review covers API gateway routing, database schema migrations, and zero-trust verification.", 0.11, 1, "overview"),
    ("We investigate how structural sentence ranking complements large neural models in constrained edge deployments.", 0.07, 1, "overview"),
    ("This clinical trial protocol evaluates patient outcomes following early preventive intervention therapy.", 0.05, 1, "overview"),
    ("This thesis explores efficient parameter sharing across multilingual document encoders.", 0.03, 1, "overview"),
    ("Designed to deliver sub-second PDF insights, the platform integrates hybrid retrieval directly with cloud storage.", 0.14, 1, "overview"),
    ("This handbook presents practical design guidelines for resilient event-driven microservices.", 0.06, 1, "overview"),
    ("Our work addresses the gap between extractive sentence ranking and readable user-facing executive briefings.", 0.09, 1, "overview"),
    ("Summary of annual climate resilience benchmarks across coastal infrastructure projects.", 0.08, 1, "overview"),
    ("This work evaluates lightweight transformer adapters on domain-specific biomedical abstracts.", 0.1, 1, "overview"),
    ("We design an interactive study companion that automatically turns uploaded lecture slides into flashcards.", 0.05, 1, "overview"),

    # --- FINDING ---
    ("Experimental results demonstrate that hybrid RRF improves retrieval MRR by 18.4% over dense search alone.", 0.82, 5, "finding"),
    ("Evaluation benchmarks show 100% Hit@3 accuracy across technical queries with an average latency of 1.21 ms.", 0.85, 6, "finding"),
    ("Our method significantly reduces hallucinated claims compared with ungrounded zero-shot prompting.", 0.78, 4, "finding"),
    ("In conclusion, combining TF-IDF centrality with diversity re-ranking outperforms single-pass truncation.", 0.94, 8, "finding"),
    ("LoRA fine-tuning preserves 98.2% of baseline accuracy while reducing trainable parameters by more than 99%.", 0.81, 4, "finding"),
    ("The system achieved a ROUGE-1 F1 score of 0.54 and cut end-to-end response latency to under 120 ms.", 0.88, 5, "finding"),
    ("Ablation studies confirm that overlapping 160-character chunk windows prevent mid-thought context loss.", 0.76, 3, "finding"),
    ("Quarterly revenue increased by 24% year-over-year while infrastructure compute costs declined by 15%.", 0.84, 4, "finding"),
    ("A key limitation is that scanned image-only PDFs without embedded OCR text cannot be indexed directly.", 0.91, 6, "finding"),
    ("Future work will incorporate multi-modal layout parsing for complex financial balance sheet tables.", 0.95, 7, "finding"),
    ("Test results show that connection pooling prevents socket exhaustion under high concurrent serverless bursts.", 0.83, 5, "finding"),
    ("These findings indicate that sentence-level diversity filtering removes redundant repetition across long papers.", 0.89, 7, "finding"),
    ("Benchmark latency improved 3.4x after migrating repeated token lookups into a cached normalized index.", 0.79, 4, "finding"),
    ("However, excessive batch sizes can degrade gradient convergence without warmup learning rate scheduling.", 0.72, 3, "finding"),
    ("Overall customer retention rose to 91.5% following the introduction of automated onboarding workflows.", 0.86, 5, "finding"),
    ("Our experiments show that L2 normalization is strictly required after Matryoshka dimension truncation.", 0.65, 3, "finding"),
    ("A major challenge remains evaluating long multi-page reasoning without exceeding strict serverless timeouts.", 0.9, 6, "finding"),
    ("Compared to greedy extraction, MMR diversity increases unique topic coverage by 37% on 20-page PDFs.", 0.82, 5, "finding"),
    ("The treatment group showed a statistically significant 31% reduction in recovery time across 420 patients.", 0.87, 4, "finding"),
    ("Consequently, stateless signed capability tokens isolate multi-tenant queries safely at database boundaries.", 0.92, 6, "finding"),
    ("Observed accuracy dropped when query terms appeared only in unindexed graphical figure labels.", 0.84, 5, "finding"),
    ("Results confirm that strict JSON schema validation eliminates malformed flashcard outputs.", 0.8, 4, "finding"),
    ("Net operating income reached $4.2M in Q4, exceeding initial forecast targets by 11%.", 0.89, 3, "finding"),
    ("The risk of cold-start latency spikes is reduced by keeping runtime dependencies under 25 MB.", 0.81, 4, "finding"),
    ("Empirical validation shows stronger F1 generalization when using L2 weight decay regularization.", 0.77, 4, "finding"),
    ("In summary, grounded retrieval transforms raw documents into trustworthy, auditable decision briefs.", 0.96, 8, "finding"),
    ("User completion rates improved from 62% to 88% after streamlining the inline flashcard review flow.", 0.88, 5, "finding"),
    ("These outcomes prove that structured study notes accelerate exam revision without external network calls.", 0.93, 7, "finding"),

    # --- METHOD ---
    ("The ingestion pipeline extracts cleaned text page by page and splits each page into 900-character chunks.", 0.35, 2, "method"),
    ("First, the document processor strips NUL bytes and repairs soft line-wrap hyphenation across paragraphs.", 0.28, 2, "method"),
    ("Map-Reduce splits PDFs exceeding 28,000 characters into batches and merges intermediate notes in a Reduce pass.", 0.42, 3, "method"),
    ("During retrieval, the system computes both BM25 lexical scores and 768-dimensional cosine similarity vectors.", 0.48, 2, "method"),
    ("Next, we construct a weighted sentence similarity graph and iterate PageRank damping over 16 steps.", 0.52, 3, "method"),
    ("The backend stores user accounts in PostgreSQL and uploads original PDF payloads via S3 presigned storage.", 0.44, 3, "method"),
    ("Model weights are optimized via stochastic gradient descent using L2 regularization on normalized features.", 0.55, 3, "method"),
    ("Every incoming chat request embeds the question, fetches top candidates, and streams SSE frames incrementally.", 0.46, 2, "method"),
    ("To train the adapter, LoRA freezes transformer layers and injects trainable matrices on query and value projections.", 0.5, 4, "method"),
    ("Authentication verifies email codes and Twilio SMS OTP tokens before issuing a signed HS256 JWT.", 0.38, 2, "method"),
    ("Chunk boundaries search backward for paragraph breaks, newlines, and period delimiters within a 50% floor.", 0.33, 2, "method"),
    ("The classifier standardizes input feature vectors using stored training means and standard deviations.", 0.6, 4, "method"),
    ("We apply Maximal Marginal Relevance to balance sentence relevance against cosine redundancy.", 0.58, 4, "method"),
    ("Queries bind parameters through explicit SQL escaping before dispatching over SSL pg8000 connections.", 0.51, 3, "method"),
    ("Training runs for 350 epochs with a fixed random seed and evaluates macro F1 on the held-out validation split.", 0.62, 4, "method"),
    ("Using sliding overlapping windows, the parser preserves context across adjacent textbook paragraphs.", 0.4, 2, "method"),
    ("The export workflow bundles generated summaries, Q&A transcripts, and flashcards into a downloadable Markdown kit.", 0.68, 5, "method"),
    ("At runtime, feature extraction computes positional priors, acronym density, and cue matches in pure Python.", 0.45, 3, "method"),
    ("Data cleaning drops repeated headers across 55% or more pages before splitting text into clean sentences.", 0.36, 2, "method"),
    ("Each batch is summarized sequentially at temperature 0.15 before final hierarchical synthesis.", 0.53, 3, "method"),
    ("We initialize class weights cleanly and update softmax gradients using cross-entropy loss.", 0.49, 3, "method"),
    ("User passwords are salted with 16 random bytes and hashed through 180,000 PBKDF2-SHA256 iterations.", 0.41, 2, "method"),
    ("The frontend caches workspace snapshots in localStorage to render instantly on slow mobile networks.", 0.63, 4, "method"),
    ("Pre-processing filters punctuation-heavy lines and short fragments containing fewer than six tokens.", 0.47, 3, "method"),
    ("For multi-document Q&A, retrieval pools chunks across all PDFs owned by the authenticated workspace.", 0.56, 3, "method"),
    ("Flashcards are constructed by extracting key definitions and pairing each claim with its source page number.", 0.66, 4, "method"),
    ("Feature scaling divides each centered dimension by its empirical standard deviation across training examples.", 0.54, 4, "method"),
    ("Requests retry transient 502 or 504 gateway errors with progressive backoff timers in the client.", 0.64, 4, "method"),

    # --- DEFINITION ---
    ("Retrieval-Augmented Generation (RAG) is a technique that grounds language models in external retrieved context.", 0.25, 1, "definition"),
    ("Reciprocal Rank Fusion (RRF) refers to combining multiple ranked lists via the formula 1 / (k + rank).", 0.32, 2, "definition"),
    ("Low-Rank Adaptation (LoRA) is a parameter-efficient fine-tuning method that adds small trainable matrices.", 0.45, 3, "definition"),
    ("Matryoshka Representation Learning (MRL) enables vector truncation from 3072 down to 768 dimensions safely.", 0.5, 4, "definition"),
    ("Okapi BM25 is a probabilistic lexical ranking function weighting term frequency and inverse document frequency.", 0.29, 2, "definition"),
    ("Maximal Marginal Relevance (MMR) defines a selection criterion balancing relevance and diversity across passages.", 0.55, 3, "definition"),
    ("TextRank is an unsupervised graph-based ranking algorithm modeled after PageRank for sentence salience.", 0.37, 2, "definition"),
    ("Hierarchical Navigable Small World (HNSW) indexing provides approximate nearest neighbor vector search.", 0.48, 3, "definition"),
    ("Softmax regression generalizes binary logistic regression to mutually exclusive multi-class classification.", 0.41, 2, "definition"),
    ("Active recall is a cognitive learning strategy where learners actively retrieve answers instead of passive reading.", 0.35, 2, "definition"),
    ("Self-attention allows neural sequence models to weigh relationships between any pair of input tokens directly.", 0.24, 1, "definition"),
    ("Precision stands for the fraction of retrieved predictions that match verified ground truth targets.", 0.61, 4, "definition"),
    ("A JSON Web Token (JWT) represents compact URL-safe claims cryptographically signed by the issuer.", 0.39, 2, "definition"),
    ("Server-Sent Events (SSE) is an HTTP streaming standard enabling servers to push live token updates to browsers.", 0.52, 3, "definition"),
    ("Generalized Intersection Over Union (GIoU) denotes a bounding box regression metric used in visual detection.", 0.46, 3, "definition"),
    ("Entropy means the expected uncertainty or information content associated with a discrete probability distribution.", 0.3, 2, "definition"),
    ("Cross-validation refers to partitioning data into multiple folds to estimate out-of-sample model accuracy.", 0.44, 3, "definition"),
    ("Overfitting occurs when a statistical model memorizes training noise rather than generalizable patterns.", 0.38, 2, "definition"),
    ("Pgvector is an open-source PostgreSQL extension that adds vector data types and cosine similarity operators.", 0.47, 3, "definition"),
    ("TF-IDF stands for Term Frequency-Inverse Document Frequency, measuring how distinctive a word is to a document.", 0.27, 2, "definition"),
    ("Idempotency denotes an API property ensuring repeated identical calls produce the same side effects.", 0.57, 3, "definition"),
    ("Multi-tenancy architecture allows a single application instance to serve strictly isolated customer workspaces.", 0.34, 2, "definition"),
    ("Inverse document frequency scales down ubiquitous filler words while amplifying rare domain terms.", 0.43, 3, "definition"),
    ("Extractive summarization selects representative source sentences directly from the original manuscript.", 0.31, 2, "definition"),
    ("Abstractive synthesis generates newly phrased concise summaries grounded in source passages.", 0.36, 2, "definition"),
    ("Cosine similarity measures the normalized dot product angle between two embedding vectors.", 0.4, 2, "definition"),
    ("Gradient clipping prevents exploding step updates during iterative neural optimization.", 0.53, 3, "definition"),
    ("Stopwords are frequent grammatical function words removed during lexical indexing.", 0.42, 3, "definition"),

    # --- NOISE ---
    ("Page 3 of 14", 0.5, 3, "noise"),
    ("Copyright 2026 Acme Research Labs. All rights reserved.", 0.99, 10, "noise"),
    ("https://arxiv.org/abs/2501.01234", 0.95, 9, "noise"),
    ("Table of Contents ............................ 12", 0.1, 1, "noise"),
    ("Smith et al., Proceedings of NeurIPS, 2024, doi:10.1145/123456.", 0.97, 9, "noise"),
    ("Figure 2:", 0.45, 3, "noise"),
    ("contact@research-example.org | www.example-labs.io", 0.02, 1, "noise"),
    ("1 2 3 4 5", 0.5, 2, "noise"),
    ("ISSN 1932-6203", 0.98, 8, "noise"),
    ("Downloaded from https://library.university.edu/pdf/doc123 on 12/16/2026.", 0.99, 7, "noise"),
    ("CONFIDENTIAL — INTERNAL DRAFT", 0.01, 1, "noise"),
    ("Chapter 4 ............... 48", 0.12, 1, "noise"),
    ("arXiv:2405.09876v2 [cs.CL] 18 May 2025", 0.01, 1, "noise"),
    ("References", 0.91, 8, "noise"),
    ("Ack.", 0.9, 8, "noise"),
    ("Appendix B", 0.94, 9, "noise"),
    ("A. Doe et al. J. Mach. Learn. Res. 2023.", 0.96, 10, "noise"),
    ("Page 7", 0.7, 7, "noise"),
    ("ISBN 978-0-12-345678-9", 0.03, 1, "noise"),
    ("See Figure 4", 0.6, 4, "noise"),
    ("www.paperlens.ai/docs", 0.05, 1, "noise"),
    ("12.4   18.2   24.1   9.8", 0.65, 5, "noise"),
    ("All Rights Reserved © 2025", 0.99, 10, "noise"),
    ("J. Smith, M. Patel et al., IEEE Trans. 2022.", 0.96, 9, "noise"),
    ("Index ........ 102", 0.98, 12, "noise"),
    ("Table 1.", 0.35, 3, "noise"),
    ("http://github.com/org/repo", 0.93, 8, "noise"),
    ("Version 1.0", 0.04, 1, "noise"),
]


def _load_extra_jsonl(path: Path) -> list[tuple[str, float, int, str]]:
    rows: list[tuple[str, float, int, str]] = []
    valid_labels = set(ROLE_CLASSES)
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        obj = json.loads(line)
        label = str(obj.get("label", "")).strip()
        text = str(obj.get("text", "")).strip()
        if label in valid_labels and text:
            rows.append((text, float(obj.get("rel_pos", 0.5)), int(obj.get("page_number", 1)), label))
    return rows


def _softmax(logits: list[float]) -> list[float]:
    m = max(logits)
    exps = [math.exp(v - m) for v in logits]
    denom = sum(exps) or 1.0
    return [e / denom for e in exps]


def train_softmax_classifier(
    samples: list[tuple[list[float], int]],
    num_classes: int,
    epochs: int = 380,
    lr: float = 0.08,
    l2: float = 0.008,
    seed: int = 42,
) -> dict:
    """Train standardized L2-regularized multinomial logistic regression via pure Python SGD."""
    rng = random.Random(seed)
    n_features = len(samples[0][0])

    # Compute normalization statistics over training fold only
    means = [sum(x[j] for x, _ in samples) / len(samples) for j in range(n_features)]
    stds = []
    for j in range(n_features):
        var = sum((x[j] - means[j]) ** 2 for x, _ in samples) / len(samples)
        stds.append(math.sqrt(var) if var > 1e-8 else 1.0)

    normed = [([(x[j] - means[j]) / stds[j] for j in range(n_features)], y) for x, y in samples]
    weights = [[0.0] * n_features for _ in range(num_classes)]
    biases = [0.0] * num_classes
    v_w = [[0.0] * n_features for _ in range(num_classes)]
    v_b = [0.0] * num_classes
    momentum = 0.85

    for epoch in range(epochs):
        rng.shuffle(normed)
        step_lr = lr / (1.0 + 0.003 * epoch)
        for x, y in normed:
            logits = [sum(weights[c][j] * x[j] for j in range(n_features)) + biases[c] for c in range(num_classes)]
            probs = _softmax(logits)
            for c in range(num_classes):
                err = probs[c] - (1.0 if c == y else 0.0)
                v_b[c] = momentum * v_b[c] - step_lr * err
                biases[c] += v_b[c]
                for j in range(n_features):
                    grad = err * x[j] + l2 * weights[c][j]
                    v_w[c][j] = momentum * v_w[c][j] - step_lr * grad
                    weights[c][j] += v_w[c][j]

    return {
        "means": [round(m, 6) for m in means],
        "stds": [round(s, 6) for s in stds],
        "weights": [[round(w, 6) for w in row] for row in weights],
        "biases": [round(b, 6) for b in biases],
    }


def evaluate_classifier(
    model_params: dict,
    samples: list[tuple[list[float], int]],
    class_names: tuple[str, ...],
) -> dict:
    """Compute overall accuracy and per-class precision/recall/F1."""
    num_classes = len(class_names)
    means = model_params["means"]
    stds = model_params["stds"]
    weights = model_params["weights"]
    biases = model_params["biases"]

    tp = [0] * num_classes
    fp = [0] * num_classes
    fn = [0] * num_classes
    correct = 0

    for x, y in samples:
        nx = [(x[j] - means[j]) / stds[j] for j in range(len(x))]
        logits = [sum(weights[c][j] * nx[j] for j in range(len(x))) + biases[c] for c in range(num_classes)]
        pred = max(range(num_classes), key=lambda c: logits[c])
        if pred == y:
            correct += 1
            tp[y] += 1
        else:
            fp[pred] += 1
            fn[y] += 1

    per_class = {}
    f1s: list[float] = []
    for idx, cls in enumerate(class_names):
        prec = tp[idx] / max(tp[idx] + fp[idx], 1)
        rec = tp[idx] / max(tp[idx] + fn[idx], 1)
        f1 = (2 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0
        f1s.append(f1)
        per_class[cls] = {
            "precision": round(prec, 4),
            "recall": round(rec, 4),
            "f1": round(f1, 4),
        }

    return {
        "samples": len(samples),
        "accuracy": round(correct / max(len(samples), 1), 4),
        "macro_f1": round(sum(f1s) / max(len(f1s), 1), 4),
        "per_class": per_class,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Train PaperLens Rhetorical Sentence Classifier")
    parser.add_argument("--jsonl", type=Path, default=None, help="Optional extra JSONL dataset")
    args = parser.parse_args()

    corpus = list(TRAINING_CORPUS)
    if args.jsonl and args.jsonl.exists():
        extra = _load_extra_jsonl(args.jsonl)
        print(f"Loaded {len(extra)} custom sentences from {args.jsonl}")
        corpus.extend(extra)

    class_to_id = {c: i for i, c in enumerate(ROLE_CLASSES)}
    by_class: dict[int, list[tuple[list[float], int]]] = {i: [] for i in range(len(ROLE_CLASSES))}
    for text, rel_pos, pg, label in corpus:
        cid = class_to_id[label]
        by_class[cid].append((extract_sentence_features(text, rel_pos=rel_pos, page_number=pg), cid))

    # Stratified 80/20 split for unbiased validation measurement
    rng = random.Random(42)
    train_data: list[tuple[list[float], int]] = []
    val_data: list[tuple[list[float], int]] = []
    for cid, items in by_class.items():
        rng.shuffle(items)
        cut = max(1, int(len(items) * 0.2))
        val_data.extend(items[:cut])
        train_data.extend(items[cut:])

    val_model = train_softmax_classifier(train_data, len(ROLE_CLASSES))
    val_metrics = evaluate_classifier(val_model, val_data, ROLE_CLASSES)

    # Final deployment weights trained on full corpus after validation check
    full_model = train_softmax_classifier(train_data + val_data, len(ROLE_CLASSES))
    train_metrics = evaluate_classifier(full_model, train_data + val_data, ROLE_CLASSES)

    artifact = {
        "model_name": "paperlens-rhetorical-softmax-v1",
        "classes": list(ROLE_CLASSES),
        "num_features": len(train_data[0][0]),
        **full_model,
        "validation_metrics": val_metrics,
    }
    weights_out = BACKEND_DIR / "app" / "services" / "trained_weights.json"
    weights_out.write_text(json.dumps(artifact, indent=2), encoding="utf-8")

    metrics_out = BACKEND_DIR / "eval" / "model_training_metrics.json"
    metrics_out.write_text(
        json.dumps(
            {
                "model_name": artifact["model_name"],
                "corpus_size": len(corpus),
                "train_size": len(train_data),
                "val_size": len(val_data),
                "validation": val_metrics,
                "full_fit": train_metrics,
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    print("Training complete ->", weights_out)
    print(f"Validation Accuracy: {val_metrics['accuracy']:.4f} | Macro-F1: {val_metrics['macro_f1']:.4f}")
    print("Per-class Val F1:", {k: v["f1"] for k, v in val_metrics["per_class"].items()})


if __name__ == "__main__":
    main()
