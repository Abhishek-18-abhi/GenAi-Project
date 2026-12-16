"""Hybrid retrieval combining dense cosine similarity and BM25 via RRF."""

from collections import Counter
import math
import re

from app.models import SourceCitation

_STOPWORDS = frozenset(
    {
        "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "has",
        "he", "in", "is", "it", "its", "of", "on", "that", "the", "to", "was",
        "were", "will", "with", "what", "when", "where", "which", "who", "why",
        "how", "this", "these", "those", "can", "could", "should", "would",
    }
)


def _light_stem(token: str) -> str:
    """Lightweight suffix normalization so plurals/inflections align cleanly."""
    if len(token) <= 4:
        return token
    if token.endswith("ies") and len(token) > 5:
        return token[:-3] + "y"
    if token.endswith("ing") and len(token) > 6:
        return token[:-3]
    if token.endswith("ed") and len(token) > 5:
        return token[:-2]
    if token.endswith("es") and len(token) > 5 and not token.endswith("ses"):
        return token[:-2]
    if token.endswith("s") and not token.endswith("ss"):
        return token[:-1]
    return token


def tokenize(text: str) -> list[str]:
    """Tokenize text into normalized informative terms."""
    tokens = re.findall(r"[a-z0-9]+", text.lower())
    filtered = [_light_stem(tok) for tok in tokens if tok not in _STOPWORDS and len(tok) > 1]
    return filtered or [_light_stem(tok) for tok in tokens]


def l2_normalize(vector: list[float]) -> list[float]:
    """Return L2-normalized unit vector (required for truncated MRL embeddings)."""
    if not vector:
        return []
    norm = math.sqrt(sum(v * v for v in vector))
    if norm == 0.0:
        return vector
    return [v / norm for v in vector]


def cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
    """Compute cosine similarity between two equal-length vectors."""
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    dot = sum(a * b for a, b in zip(vec_a, vec_b))
    norm_a = math.sqrt(sum(a * a for a in vec_a))
    norm_b = math.sqrt(sum(b * b for b in vec_b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


def compute_bm25_scores(
    query: str,
    documents: list[str],
    k1: float = 1.5,
    b: float = 0.75,
) -> list[float]:
    """Compute Okapi BM25 lexical relevance scores across candidate chunks."""
    if not documents:
        return []

    query_terms = tokenize(query)
    if not query_terms:
        return [0.0] * len(documents)

    tokenized_docs = [tokenize(doc) for doc in documents]
    num_docs = len(tokenized_docs)
    avg_dl = sum(len(doc) for doc in tokenized_docs) / max(num_docs, 1)
    avg_dl = max(avg_dl, 1.0)

    doc_freqs: Counter[str] = Counter()
    for doc_tokens in tokenized_docs:
        for term in set(doc_tokens):
            doc_freqs[term] += 1

    scores: list[float] = []
    for doc_tokens in tokenized_docs:
        dl = len(doc_tokens)
        tf_map = Counter(doc_tokens)
        score = 0.0
        for term in query_terms:
            df = doc_freqs.get(term, 0)
            if df == 0:
                continue
            idf = math.log(1.0 + (num_docs - df + 0.5) / (df + 0.5))
            tf = tf_map.get(term, 0)
            if tf == 0:
                continue
            denom = tf + k1 * (1.0 - b + b * (dl / avg_dl))
            score += idf * ((tf * (k1 + 1.0)) / denom)
        scores.append(score)

    return scores


def hybrid_rank_chunks(
    query: str,
    query_embedding: list[float],
    candidates: list[dict],
    top_k: int = 5,
    rrf_k: int = 60,
) -> list[SourceCitation]:
    """Fuse semantic vector ranks and BM25 lexical ranks via Reciprocal Rank Fusion."""
    if not candidates:
        return []

    texts = [item["content"] for item in candidates]
    bm25_scores = compute_bm25_scores(query, texts)
    semantic_scores = [
        cosine_similarity(query_embedding, item.get("embedding") or [])
        if query_embedding and item.get("embedding")
        else 0.0
        for item in candidates
    ]

    sem_order = sorted(
        range(len(candidates)),
        key=lambda idx: semantic_scores[idx],
        reverse=True,
    )
    bm25_order = sorted(
        range(len(candidates)),
        key=lambda idx: bm25_scores[idx],
        reverse=True,
    )

    sem_rank = {idx: rank + 1 for rank, idx in enumerate(sem_order)}
    bm25_rank = {idx: rank + 1 for rank, idx in enumerate(bm25_order)}

    has_semantic = any(score > 0.0 for score in semantic_scores)
    has_keyword = any(score > 0.0 for score in bm25_scores)

    scored: list[tuple[float, int]] = []
    for idx in range(len(candidates)):
        rrf_score = 0.0
        if has_semantic and semantic_scores[idx] > 0.0:
            rrf_score += 0.85 / (rrf_k + sem_rank[idx])
        if has_keyword and bm25_scores[idx] > 0.0:
            rrf_score += 1.15 / (rrf_k + bm25_rank[idx])
        elif has_keyword:
            rrf_score += 0.2 / (rrf_k + bm25_rank[idx])
        scored.append((rrf_score, idx))

    scored.sort(key=lambda pair: pair[0], reverse=True)

    results: list[SourceCitation] = []
    for rrf_score, idx in scored[:top_k]:
        item = candidates[idx]
        content = item["content"]
        snippet = content if len(content) <= 320 else f"{content[:317].rstrip()}..."
        results.append(
            SourceCitation(
                chunk_id=str(item["id"]),
                document_id=str(item["document_id"]),
                filename=str(item.get("filename", "document.pdf")),
                page_number=int(item["page_number"]),
                chunk_index=int(item["chunk_index"]),
                snippet=snippet,
                full_text=content,
                semantic_score=round(float(semantic_scores[idx]), 4),
                keyword_score=round(float(bm25_scores[idx]), 4),
                hybrid_score=round(float(rrf_score), 6),
            )
        )
    return results
