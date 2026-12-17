"""Hybrid retrieval, pairwise cross-reranking, MMR diversity, and RRF scoring."""

from collections import Counter
import json
import logging
import math
import re
from typing import Any, Literal

from app.models import SourceCitation

logger = logging.getLogger(__name__)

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


def lexical_cross_score(query: str, content: str, section_heading: str = "") -> float:
    """Pairwise cross-encoder-style relevance scorer measuring exact phrase, bigram, numeric & proximity alignment."""
    q_terms = tokenize(query)
    c_terms = tokenize(content)
    if not q_terms or not c_terms:
        return 0.0

    q_set = set(q_terms)
    c_set = set(c_terms)
    term_coverage = len(q_set & c_set) / max(len(q_set), 1)

    q_bigrams = set(zip(q_terms, q_terms[1:]))
    c_bigrams = set(zip(c_terms, c_terms[1:]))
    bigram_score = (len(q_bigrams & c_bigrams) / len(q_bigrams)) if q_bigrams else 0.0

    # Exact numeric / formula / acronym match bonus
    q_special = set(re.findall(r"\b[A-Z]{2,}\b|[a-z]+=\d+|\d+(?:\.\d+)?%?", query))
    special_bonus = 0.0
    if q_special:
        hits = sum(1 for tok in q_special if tok.lower() in content.lower())
        special_bonus = hits / len(q_special)

    # Compactness / proximity span of matched query terms inside passage
    positions = [idx for idx, t in enumerate(c_terms) if t in q_set]
    proximity_bonus = 0.0
    if len(positions) >= 2:
        span = positions[-1] - positions[0] + 1
        proximity_bonus = min(1.0, len(positions) / max(span, 1))
    elif len(positions) == 1:
        proximity_bonus = 0.25

    heading_bonus = 0.0
    if section_heading:
        h_terms = set(tokenize(section_heading))
        if h_terms:
            heading_bonus = len(q_set & h_terms) / len(q_set)

    score = (
        0.42 * term_coverage
        + 0.23 * bigram_score
        + 0.15 * proximity_bonus
        + 0.12 * special_bonus
        + 0.08 * heading_bonus
    )
    return round(min(1.0, score), 6)


def _text_cosine_similarity(text_a: str, text_b: str) -> float:
    """Fast bag-of-tokens cosine similarity between two passages for MMR diversity."""
    ca = Counter(tokenize(text_a))
    cb = Counter(tokenize(text_b))
    if not ca or not cb:
        return 0.0
    dot = sum(ca[t] * cb[t] for t in ca if t in cb)
    na = math.sqrt(sum(v * v for v in ca.values()))
    nb = math.sqrt(sum(v * v for v in cb.values()))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


def lexical_cross_rerank(query: str, sources: list[SourceCitation]) -> list[SourceCitation]:
    """Re-score and re-sort candidate sources using pairwise cross-matching + RRF/semantic signal."""
    if not sources:
        return []
    max_hybrid = max((s.hybrid_score for s in sources), default=1.0) or 1.0
    scored: list[SourceCitation] = []
    for src in sources:
        text = src.full_text or src.snippet
        cross = lexical_cross_score(query, text, section_heading=src.section_heading)
        norm_hybrid = src.hybrid_score / max_hybrid
        fused = round(0.65 * cross + 0.35 * norm_hybrid, 6)
        scored.append(src.model_copy(update={"rerank_score": fused}))
    scored.sort(key=lambda s: s.rerank_score, reverse=True)
    return scored


async def rerank_sources(
    query: str,
    sources: list[SourceCitation],
    mode: Literal["none", "lexical_cross", "llm"] = "lexical_cross",
    ai_client: Any = None,
) -> list[SourceCitation]:
    """Optionally rerank top candidates using pairwise lexical cross-scoring or Gemini Flash."""
    if not sources or mode == "none":
        return sources

    # Compute fast lexical cross-scores as baseline / fallback
    base_reranked = lexical_cross_rerank(query, sources)
    if mode != "llm" or ai_client is None or not getattr(ai_client, "is_configured", False):
        return base_reranked

    pool = base_reranked[:20]
    passages = "\n".join(
        f"[{i}] (Page {s.page_number}): {(s.full_text or s.snippet)[:350]}"
        for i, s in enumerate(pool)
    )
    prompt = (
        f"Query: {query}\n\n"
        "Rate each passage's relevance to the query from 0.0 to 1.0. "
        'Return ONLY a JSON array of objects: [{"index": 0, "score": 0.92}, ...].\n\n'
        f"Passages:\n{passages}"
    )
    try:
        raw, _ = await ai_client.generate_text(
            prompt=prompt,
            system_instruction="You are a strict relevance reranker. Output only valid JSON.",
            model=getattr(ai_client.settings, "gemini_fast_model", None),
            temperature=0.0,
        )
        m = re.search(r"\[[\s\S]*\]", raw)
        if not m:
            raise ValueError("No JSON array returned by LLM reranker")
        items = json.loads(m.group(0))
        llm_scores = {
            int(it["index"]): max(0.0, min(1.0, float(it["score"])))
            for it in items
            if isinstance(it, dict) and "index" in it and "score" in it
        }
        updated: list[SourceCitation] = []
        for i, src in enumerate(pool):
            lscore = llm_scores.get(i, src.rerank_score)
            blended = round(0.75 * lscore + 0.25 * src.rerank_score, 6)
            updated.append(src.model_copy(update={"rerank_score": blended}))
        updated.sort(key=lambda s: s.rerank_score, reverse=True)
        return updated + base_reranked[len(pool) :]
    except Exception as exc:
        logger.warning("LLM reranking failed (%s); falling back to lexical_cross: %s", type(exc).__name__, exc)
        return base_reranked


def apply_mmr_diversity(
    sources: list[SourceCitation],
    top_k: int,
    lambda_mult: float = 0.72,
) -> list[SourceCitation]:
    """Select top_k diverse passages via Maximal Marginal Relevance (MMR)."""
    if len(sources) <= top_k or top_k <= 0:
        return sources[: max(top_k, 0)]

    # Normalize relevance signal cleanly across rerank_score or hybrid_score
    use_rerank = any(s.rerank_score > 0.0 for s in sources)
    raw_rels = [s.rerank_score if use_rerank else s.hybrid_score for s in sources]
    max_rel = max(raw_rels) or 1.0
    norm_rels = [r / max_rel for r in raw_rels]

    selected_idxs: list[int] = []
    remaining = list(range(len(sources)))

    while remaining and len(selected_idxs) < top_k:
        best_i = remaining[0]
        best_mmr = -1e9
        for cand_i in remaining:
            rel = norm_rels[cand_i]
            if not selected_idxs:
                mmr_val = rel
            else:
                cand_txt = sources[cand_i].full_text or sources[cand_i].snippet
                max_sim = max(
                    _text_cosine_similarity(cand_txt, sources[s_i].full_text or sources[s_i].snippet)
                    for s_i in selected_idxs
                )
                mmr_val = lambda_mult * rel - (1.0 - lambda_mult) * max_sim
            if mmr_val > best_mmr:
                best_mmr = mmr_val
                best_i = cand_i
        selected_idxs.append(best_i)
        remaining.remove(best_i)

    return [sources[i] for i in selected_idxs]


def hybrid_rank_chunks(
    query: str,
    query_embedding: list[float],
    candidates: list[dict],
    top_k: int = 5,
    rrf_k: int = 60,
    rerank_mode: Literal["none", "lexical_cross"] = "none",
    rerank_pool_k: int = 20,
    mmr_enabled: bool = False,
    mmr_lambda: float = 0.72,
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

    pool_limit = max(top_k, rerank_pool_k if (rerank_mode != "none" or mmr_enabled) else top_k)
    pool: list[SourceCitation] = []
    for rrf_score, idx in scored[:pool_limit]:
        item = candidates[idx]
        content = item["content"]
        snippet = content if len(content) <= 320 else f"{content[:317].rstrip()}..."
        pool.append(
            SourceCitation(
                chunk_id=str(item["id"]),
                document_id=str(item["document_id"]),
                filename=str(item.get("filename", "document.pdf")),
                page_number=int(item["page_number"]),
                chunk_index=int(item["chunk_index"]),
                snippet=snippet,
                full_text=content,
                section_heading=str(item.get("section_heading", "")),
                semantic_score=round(float(semantic_scores[idx]), 4),
                keyword_score=round(float(bm25_scores[idx]), 4),
                hybrid_score=round(float(rrf_score), 6),
            )
        )

    if rerank_mode == "lexical_cross":
        pool = lexical_cross_rerank(query, pool)
    if mmr_enabled:
        return apply_mmr_diversity(pool, top_k=top_k, lambda_mult=mmr_lambda)
    return pool[:top_k]
