"""Pure-Python trained ML rhetorical classifier + TextRank/MMR NLP engine.

Loads compact trained softmax weights (trained by ml_finetuning/train_paperlens_model.py)
to classify sentence rhetorical roles (overview, finding, method, definition, noise) and
combines learned salience with graph TextRank + Maximal Marginal Relevance (MMR) to generate:
  - Distinct, structured summaries across Executive / Bullets / Detailed / Study Notes modes
  - Question-intent-aware grounded Q&A answers with [Page X] citations
  - Concept-driven active recall study flashcards
"""

from collections import Counter
from functools import lru_cache
import json
import math
from pathlib import Path
import re
from typing import Iterable
import uuid

from app.models import QuizCard, SourceCitation, SummaryMode

ROLE_CLASSES: tuple[str, ...] = ("overview", "finding", "method", "definition", "noise")

_WEIGHTS_PATH = Path(__file__).resolve().with_name("trained_weights.json")

_STOPWORDS = frozenset(
    {
        "a", "an", "and", "are", "as", "at", "be", "been", "being", "by", "can", "could",
        "did", "do", "does", "for", "from", "had", "has", "have", "he", "her", "here", "his",
        "how", "in", "into", "is", "it", "its", "may", "might", "more", "most", "much", "must",
        "no", "not", "of", "on", "or", "other", "our", "out", "over", "same", "shall", "she",
        "should", "so", "some", "such", "than", "that", "the", "their", "them", "then", "there",
        "these", "they", "this", "those", "through", "to", "too", "under", "up", "use", "used",
        "using", "very", "was", "we", "were", "what", "when", "where", "which", "while", "who",
        "why", "will", "with", "would", "you", "your",
    }
)

_THESIS_CUES = re.compile(
    r"\b(this\s+(?:paper|report|study|document|project|work|system|chapter|guide|whitepaper)|"
    r"we\s+(?:propose|present|introduce|design|develop|evaluate|study)|"
    r"overview|objective|purpose|designed\s+to|built\s+to|aims\s+to|focuses\s+on|introduces)\b",
    re.I,
)
_FINDING_CUES = re.compile(
    r"\b(results?|conclu(?:de|sion|sions)|demonstrate|shows?\s+that|achiev(?:e|es|ed)|"
    r"improv(?:e|es|ed|ement)|reduc(?:e|es|ed|ing)|increas(?:e|es|ed)|dramatically|"
    r"significantly|outperforms?|finding|accuracy|precision|recall|rouge|mrr|latency|"
    r"limitation|challenge|risk|future\s+work|preserve|isolates?|benefit)\b",
    re.I,
)
_METHOD_CUES = re.compile(
    r"\b(pipeline|algorithm|method(?:ology)?|approach|architecture|workflow|process|"
    r"splits?|combines?|extracts?|indexes?|retrieves?|computes?|embeds?|trains?|"
    r"merges?|normaliz(?:e|es|ation)|chunks?|applies?|uses?|via|by\s+[a-z]+ing)\b",
    re.I,
)
_DEF_COPULA = re.compile(
    r"\b(is\s+a|is\s+an|is\s+the|are\s+(?:a|an|the)?|refers?\s+to|defined\s+as|"
    r"stands\s+for|means|denotes|represents|enables|allows|provides)\b",
    re.I,
)
_PAREN_ABBREV = re.compile(r"(?:[A-Z][a-z]+\s+\([A-Z0-9]{2,10}\)|\b[A-Z]{2,10}\s*\([^)]{4,45}\))")
_METRIC_CUES = re.compile(
    r"(\d+(?:\.\d+)?\s*(?:%|ms|kb|mb|gb|sec|seconds|dims?|dimensions|pages|tokens|epochs|x)\b|"
    r"\b(?:k|r|alpha|top_k)\s*=\s*\d+)",
    re.I,
)
_NOISE_CUES = re.compile(
    r"(https?://|www\.|[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}|copyright|all\s+rights\s+reserved|"
    r"\bpage\s+\d+\s+of\s+\d+\b|\bdoi:\s*|\barxiv:\s*|\bisbn\b|\bet\s+al\.\b|\.{4,}|"
    r"table\s+of\s+contents|figure\s+\d+\s*:?\s*$)",
    re.I,
)
_PAGE_PREFIX_RE = re.compile(
    r"^(?:page\s+\d+\s*[:\-–|]\s*|.*?\bwhitepaper\s*[-–:]\s*page\s+\d+\s*[:\-–]\s*)",
    re.I,
)


def tokenize_terms(text: str) -> list[str]:
    """Extract informative lowercase alphanumeric tokens."""
    tokens = re.findall(r"[a-z0-9]+", text.lower())
    filtered = [tok for tok in tokens if tok not in _STOPWORDS and len(tok) > 1]
    return filtered or tokens


def clean_pdf_excerpt(raw_text: str) -> str:
    """Repair PDF wrap hyphenation, bullets, and whitespace without losing paragraph breaks."""
    if not raw_text:
        return ""
    text = raw_text.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\uf0b7", "• ").replace("●", "• ").replace("▪", "• ")
    text = re.sub(r"([A-Za-z])-\n([a-z])", r"\1\2", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def trim_complete(text: str, max_chars: int = 260) -> str:
    """Trim text cleanly at a sentence or word boundary without cutting words in half."""
    cleaned = " ".join(text.split()).strip()
    if len(cleaned) <= max_chars:
        return cleaned
    window = cleaned[: max_chars - 1]
    for end_ch in (". ", "! ", "? "):
        idx = window.rfind(end_ch)
        if idx >= int(max_chars * 0.45):
            return window[: idx + 1].strip()
    sp = window.rfind(" ")
    if sp > int(max_chars * 0.4):
        return f"{window[:sp].rstrip(' ,;:-')}..."
    return f"{window.rstrip()}..."


def _normalize_line_sig(line: str) -> str:
    return re.sub(r"\d+", "#", line.strip().lower())


def strip_repeated_headers_footers(pages_chunks: list[dict]) -> dict[int, list[str]]:
    """Strip headers/footers repeated across pages while grouping lines by page_number."""
    page_raw: dict[int, list[str]] = {}
    for ch in pages_chunks:
        pg = int(ch["page_number"])
        cleaned = clean_pdf_excerpt(ch.get("content", ""))
        page_raw.setdefault(pg, []).extend(cleaned.splitlines())

    if len(page_raw) >= 3:
        line_page_counts: Counter[str] = Counter()
        for pg, lines in page_raw.items():
            seen_on_pg = {
                _normalize_line_sig(ln)
                for ln in lines
                if 3 <= len(ln.strip()) <= 95
            }
            for sig in seen_on_pg:
                line_page_counts[sig] += 1
        threshold = max(2, math.ceil(len(page_raw) * 0.55))
        repeated = {sig for sig, cnt in line_page_counts.items() if cnt >= threshold}
    else:
        repeated = set()

    cleaned_pages: dict[int, list[str]] = {}
    for pg, lines in sorted(page_raw.items()):
        kept: list[str] = []
        for ln in lines:
            s = ln.strip()
            if not s or re.fullmatch(r"[\divxIVX\-–—|/]+", s):
                continue
            if _normalize_line_sig(s) in repeated and len(s) < 95:
                continue
            # Also unwrap/keep clean headings instead of dropping whole lines with a "Page N:" prefix
            s_unprefixed = _PAGE_PREFIX_RE.sub("", s).strip()
            if not s_unprefixed:
                continue
            kept.append(s_unprefixed)
        cleaned_pages[pg] = kept
    return cleaned_pages


def _is_probable_heading(line: str, next_line: str = "") -> bool:
    """Detect whether a standalone short PDF line is a heading rather than a wrapped line fragment."""
    s = line.strip()
    if not s or len(s) > 85 or s.endswith((".", "!", "?", ",", ";")):
        return False
    words = s.split()
    if not (1 <= len(words) <= 9):
        return False
    if re.match(r"^(?:[-*•]|\d+[.)])\s+", s):
        return False
    if next_line and next_line[0].islower():
        return False
    # Numbered heading (e.g., "1. Introduction", "2.1 Architecture") or Title/Upper heading
    if re.match(r"^(?:\d+(?:\.\d+)*|[IVX]+)\s+[A-Z]", s):
        return True
    cap_ratio = sum(1 for w in words if w[0].isupper() or not w[0].isalpha()) / len(words)
    return cap_ratio >= 0.65


def _rejoin_pdf_paragraphs(lines: list[str]) -> tuple[str, str]:
    """Unwrap wrapped PDF lines into complete paragraphs while detecting the page heading."""
    if not lines:
        return "", ""
    page_heading = ""
    blocks: list[str] = []
    cur: list[str] = []

    for idx, ln in enumerate(lines):
        nxt = lines[idx + 1] if idx + 1 < len(lines) else ""
        is_bullet = bool(re.match(r"^(?:[-*•]|\d+[.)])\s+", ln))
        is_heading = idx <= 2 and _is_probable_heading(ln, nxt) and len(ln.split()) >= 2

        if is_heading and not page_heading:
            page_heading = ln.strip(" :-")
            if cur:
                blocks.append(" ".join(cur))
                cur = []
            continue

        if is_bullet:
            if cur:
                blocks.append(" ".join(cur))
                cur = []
            cur.append(ln)
            continue

        if not cur:
            cur.append(ln)
        else:
            prev = cur[-1]
            # Keep break if previous bullet ends with punctuation and next starts bullet/capital list
            if prev.endswith((".", "!", "?")) and len(prev) > 80 and _is_probable_heading(ln, nxt):
                blocks.append(" ".join(cur))
                cur = [ln]
            else:
                cur.append(ln)

        if cur and ln.endswith((".", "!", "?")) and nxt and _is_probable_heading(nxt):
            blocks.append(" ".join(cur))
            cur = []

    if cur:
        blocks.append(" ".join(cur))
    return page_heading, "\n\n".join(blocks)


def split_sentences(text: str) -> list[str]:
    """Split cleaned text into complete sentences while protecting common abbreviations."""
    if not text:
        return []
    protected = text
    for abbr in ("e.g.", "i.e.", "Fig.", "fig.", "Eq.", "eq.", "Dr.", "Prof.", "et al.", "vs.", "No."):
        protected = protected.replace(abbr, abbr.replace(".", "<DOT>"))
    protected = re.sub(r"(\d)\.(\d)", r"\1<DOT>\2", protected)
    raw_parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"\(\[])|\n{2,}", protected)
    out: list[str] = []
    for part in raw_parts:
        s = part.replace("<DOT>", ".").strip(" •\t\r\n")
        s = _PAGE_PREFIX_RE.sub("", s).strip()
        if len(s) >= 14:
            out.append(" ".join(s.split()))
    return out


def extract_sentence_features(
    sentence: str,
    rel_pos: float = 0.5,
    page_number: int = 1,
) -> list[float]:
    """Extract 20 domain-general features shared between training and inference."""
    words = re.findall(r"[A-Za-z0-9\-]+", sentence)
    word_count = len(words)
    total_chars = max(len(sentence), 1)
    alpha_chars = sum(1 for c in sentence if c.isalpha())
    digit_chars = sum(1 for c in sentence if c.isdigit())
    upper_chars = sum(1 for c in sentence if c.isupper())
    punct_chars = sum(1 for c in sentence if not c.isalnum() and not c.isspace())
    acronyms = sum(1 for w in words if 2 <= len(w) <= 8 and w.isupper() and any(c.isalpha() for c in w))
    avg_wlen = (sum(len(w) for w in words) / max(word_count, 1)) / 12.0

    stripped = sentence.strip()
    has_colon = 1.0 if re.match(r"^[A-Z][A-Za-z0-9\s\-/]{2,45}:\s+\S", stripped) else 0.0
    ends_punct = 1.0 if stripped.endswith((".", "!", "?")) else 0.0
    starts_heading_num = 1.0 if re.match(r"^(?:\d+(?:\.\d+)*|[IVX]+)\.\s+[A-Z]", stripped) else 0.0
    upper_title = 1.0 if (upper_chars / max(alpha_chars, 1)) > 0.45 else 0.0

    return [
        1.0 if rel_pos <= 0.22 else 0.0,
        1.0 if rel_pos >= 0.78 else 0.0,
        1.0 if page_number == 1 else 0.0,
        min(word_count, 45) / 45.0,
        1.0 if word_count < 6 else 0.0,
        min(avg_wlen, 1.0),
        alpha_chars / total_chars,
        digit_chars / total_chars,
        upper_chars / max(alpha_chars, 1),
        min(acronyms / 4.0, 1.0),
        1.0 if _DEF_COPULA.search(sentence) else 0.0,
        1.0 if _PAREN_ABBREV.search(sentence) else 0.0,
        1.0 if _THESIS_CUES.search(sentence) else 0.0,
        1.0 if _FINDING_CUES.search(sentence) else 0.0,
        1.0 if _METHOD_CUES.search(sentence) else 0.0,
        1.0 if _METRIC_CUES.search(sentence) else 0.0,
        1.0 if _NOISE_CUES.search(sentence) else 0.0,
        has_colon,
        ends_punct,
        min(punct_chars / total_chars * 4.0, 1.0) + 0.25 * starts_heading_num + 0.25 * upper_title,
    ]


@lru_cache(maxsize=1)
def _load_model_artifact() -> dict | None:
    if not _WEIGHTS_PATH.exists():
        return None
    try:
        return json.loads(_WEIGHTS_PATH.read_text(encoding="utf-8"))
    except Exception:
        return None


def predict_role_probs(sentence: str, rel_pos: float = 0.5, page_number: int = 1) -> dict[str, float]:
    """Predict calibrated probabilities over (overview, finding, method, definition, noise)."""
    feats = extract_sentence_features(sentence, rel_pos=rel_pos, page_number=page_number)
    artifact = _load_model_artifact()
    if artifact:
        classes = artifact["classes"]
        means = artifact["means"]
        stds = artifact["stds"]
        weights = artifact["weights"]
        biases = artifact["biases"]
        norm_x = [(x - m) / (s if s > 1e-6 else 1.0) for x, m, s in zip(feats, means, stds)]
        logits = [
            sum(w * x for w, x in zip(w_row, norm_x)) + b
            for w_row, b in zip(weights, biases)
        ]
        max_l = max(logits)
        exps = [math.exp(l - max_l) for l in logits]
        denom = sum(exps) or 1.0
        return {cls: round(e / denom, 4) for cls, e in zip(classes, exps)}

    # Lightweight heuristic fallback if weights file isn't generated yet
    scores = {
        "overview": 0.25 + 0.5 * feats[12] + 0.25 * feats[0],
        "finding": 0.25 + 0.55 * feats[13] + 0.25 * feats[15],
        "method": 0.25 + 0.5 * feats[14],
        "definition": 0.25 + 0.45 * feats[10] + 0.4 * feats[11],
        "noise": 0.1 + 0.7 * feats[16] + 0.4 * feats[4],
    }
    tot = sum(scores.values()) or 1.0
    return {k: v / tot for k, v in scores.items()}


def _build_sentence_candidates(chunks: list[dict]) -> tuple[list[dict], list[str]]:
    """Extract cleaned, deduplicated sentence records with TextRank + ML role scores."""
    pages_lines = strip_repeated_headers_footers(chunks)
    candidates: list[dict] = []
    headings: list[str] = []
    seen_texts: set[str] = set()

    # Track per-page headings and unwrap multi-line PDF paragraphs before sentence splitting
    for pg, lines in pages_lines.items():
        page_heading, unwrapped_body = _rejoin_pdf_paragraphs(lines)
        if page_heading and page_heading not in headings:
            headings.append(page_heading)

        for sent in split_sentences(unwrapped_body):
            norm_key = re.sub(r"\W+", " ", sent.lower()).strip()
            if norm_key in seen_texts or len(norm_key) < 10:
                continue
            seen_texts.add(norm_key)
            candidates.append(
                {
                    "text": sent,
                    "page": pg,
                    "heading": page_heading or f"Page {pg}",
                    "tokens": tokenize_terms(sent),
                }
            )

    if not candidates:
        # Emergency fallback for ultra-short docs without sentence punctuation
        for ch in chunks:
            raw = " ".join(clean_pdf_excerpt(ch.get("content", "")).split())
            if raw:
                candidates.append(
                    {
                        "text": trim_complete(raw, 280),
                        "page": int(ch["page_number"]),
                        "heading": f"Page {ch['page_number']}",
                        "tokens": tokenize_terms(raw),
                    }
                )

    total = len(candidates)
    if total == 0:
        return [], headings

    # Compute TF-IDF vectors and Graph TextRank scores
    doc_freq: Counter[str] = Counter()
    for c in candidates:
        for t in set(c["tokens"]):
            doc_freq[t] += 1

    tfidf_vecs: list[dict[str, float]] = []
    norms: list[float] = []
    for c in candidates:
        tf = Counter(c["tokens"])
        vec = {
            t: (1.0 + math.log(cnt)) * math.log((total + 1.0) / (doc_freq[t] + 0.5))
            for t, cnt in tf.items()
        }
        norm = math.sqrt(sum(v * v for v in vec.values())) or 1.0
        tfidf_vecs.append(vec)
        norms.append(norm)

    sim_matrix: list[list[float]] = [[0.0] * total for _ in range(total)]
    row_sums: list[float] = [0.0] * total
    for i in range(total):
        vi, ni = tfidf_vecs[i], norms[i]
        for j in range(i + 1, total):
            vj, nj = tfidf_vecs[j], norms[j]
            common = set(vi) & set(vj)
            if not common:
                continue
            sim = sum(vi[k] * vj[k] for k in common) / (ni * nj)
            if sim > 0.04:
                sim_matrix[i][j] = sim
                sim_matrix[j][i] = sim
                row_sums[i] += sim
                row_sums[j] += sim

    ranks = [1.0 / total] * total
    damping = 0.85
    for _ in range(16):
        new_ranks = [(1.0 - damping) / total] * total
        for i in range(total):
            if row_sums[i] == 0.0:
                continue
            share = ranks[i] / row_sums[i]
            for j in range(total):
                if sim_matrix[i][j] > 0.0:
                    new_ranks[j] += damping * sim_matrix[i][j] * share
        ranks = new_ranks

    max_rank = max(ranks) or 1.0
    for idx, c in enumerate(candidates):
        rel_pos = idx / max(total - 1, 1)
        probs = predict_role_probs(c["text"], rel_pos=rel_pos, page_number=c["page"])
        textrank_norm = ranks[idx] / max_rank
        salience = (1.0 - probs.get("noise", 0.0)) * (
            0.45 * textrank_norm + 0.55 * (1.0 - probs.get("noise", 0.0))
        )
        c["probs"] = probs
        c["textrank"] = round(textrank_norm, 4)
        c["salience"] = round(salience, 4)
        c["vec"] = tfidf_vecs[idx]
        c["norm"] = norms[idx]
        c["index"] = idx

    # Keep non-noise sentences unless the document only has <= 5 sentences total
    if total > 5:
        filtered = [c for c in candidates if c["probs"].get("noise", 0.0) < 0.62 and len(c["tokens"]) >= 3]
        if len(filtered) >= 3:
            return filtered, headings
    return candidates, headings


def _cosine_dict(a: dict[str, float], na: float, b: dict[str, float], nb: float) -> float:
    common = set(a) & set(b)
    if not common:
        return 0.0
    return sum(a[k] * b[k] for k in common) / (na * nb)


def _select_mmr(
    candidates: list[dict],
    role_weights: dict[str, float],
    k: int,
    lambda_div: float = 0.72,
    exclude_indices: set[int] | None = None,
) -> list[dict]:
    """Select top k diverse high-scoring sentences via Maximal Marginal Relevance."""
    pool = [c for c in candidates if not exclude_indices or c["index"] not in exclude_indices]
    if not pool:
        return []

    def base_score(c: dict) -> float:
        role_score = sum(c["probs"].get(r, 0.0) * w for r, w in role_weights.items())
        return 0.55 * role_score + 0.45 * c["salience"]

    selected: list[dict] = []
    remaining = pool[:]
    while remaining and len(selected) < k:
        best_item = None
        best_mmr = -1e9
        for item in remaining:
            rel = base_score(item)
            max_sim = max(
                (_cosine_dict(item["vec"], item["norm"], s["vec"], s["norm"]) for s in selected),
                default=0.0,
            )
            mmr = lambda_div * rel - (1.0 - lambda_div) * max_sim
            if mmr > best_mmr:
                best_mmr = mmr
                best_item = item
        if best_item is None:
            break
        selected.append(best_item)
        remaining.remove(best_item)

    return selected


_ACRONYM_MAP: dict[str, str] = {
    "pdf": "PDF", "pdfs": "PDFs", "ai": "AI", "ml": "ML", "nlp": "NLP", "llm": "LLM",
    "llms": "LLMs", "rag": "RAG", "rrf": "RRF", "api": "API", "apis": "APIs",
    "sql": "SQL", "postgresql": "PostgreSQL", "sqlite": "SQLite", "pgvector": "pgvector",
    "paperlens": "PaperLens", "documind": "DocuMind", "jwt": "JWT",
    "otp": "OTP", "sms": "SMS", "ui": "UI", "ux": "UX", "gpu": "GPU", "cpu": "CPU",
    "http": "HTTP", "https": "HTTPS", "json": "JSON", "sse": "SSE", "lora": "LoRA",
    "mrl": "MRL", "bm25": "BM25", "mrr": "MRR", "rouge": "ROUGE", "hnsw": "HNSW",
}


def _smart_title_case(phrase: str) -> str:
    words = []
    for w in phrase.split():
        low = w.lower()
        if low in _ACRONYM_MAP:
            words.append(_ACRONYM_MAP[low])
        elif any(c.isupper() for c in w[1:]) or w.isupper():
            words.append(w)
        else:
            words.append(w.capitalize())
    return " ".join(words)


def _topic_label(sentence: str, fallback: str = "Key Point") -> str:
    """Extract a clean grammatical 2-5 word subject/topic prefix for bullet highlights."""
    if ":" in sentence:
        head, tail = sentence.split(":", 1)
        words = head.strip().split()
        if 1 <= len(words) <= 5 and len(tail.strip()) > 12:
            cleaned_head = re.sub(
                r"^(?:For|In|With|By|When|While|After|Before|However,?|Additionally,?)\s+",
                "",
                head.strip(" -•"),
                flags=re.I,
            )
            # If clause is "For X, it switches to Y", use Y!
            m_to = re.search(r",\s*(?:it|we|they|this|the\s+system)\s+[a-z]+\s+to\s+([A-Za-z0-9\-]+)", cleaned_head, re.I)
            if m_to:
                return _smart_title_case(m_to.group(1))
            if cleaned_head and len(cleaned_head.split()) <= 4:
                return _smart_title_case(cleaned_head)

    # Focus on main clause after introductory prepositional phrase ("For docs up to 28,000 chars, PaperLens uses ...")
    main_clause = sentence.strip()
    m_intro = re.match(
        r"^(?:For|In|With|By|When|While|After|Before|However|Additionally|Moreover|First|Next|Finally)\b(?:(?!,\s).){2,85},\s+(.+)$",
        main_clause,
        re.I,
    )
    if m_intro:
        main_clause = m_intro.group(1).strip()

    # Prefer explicit Term (ACRONYM)
    m_abbr = re.search(r"([A-Z][A-Za-z0-9\-]+(?:\s+[A-Z][A-Za-z0-9\-]+){0,3})\s+\(([A-Z0-9\-]{2,10})\)", main_clause)
    if m_abbr:
        return f"{m_abbr.group(1).strip()} ({m_abbr.group(2).strip()})"

    # Prefer explicit multi-word named technique object (e.g. "PaperLens uses Direct Structured Synthesis")
    m_named_obj = re.search(
        r"\b(?:uses|combines|applies|provides|supports|runs)\s+([A-Z][A-Za-z0-9\-]+(?:\s+[A-Z][A-Za-z0-9\-]+){1,3})\b",
        main_clause,
    )
    if m_named_obj:
        return m_named_obj.group(1).strip()

    # Match crisp subject noun phrase before verb, or clean object noun phrase if pronoun subject
    m_subj = re.match(
        r"^(?:(?:The|A|An|Every|Each|All|Our|This|These|Long|Larger|Many|Most)\s+)*"
        r"([A-Za-z0-9\-()]+(?:\s+(?!in\b|on\b|of\b|for\b|with\b|up\b|at\b)[A-Za-z0-9\-()]+){0,2}?)\s+"
        r"(?:is|are|was|were|refers\s+to|combines|reduces|improves|uses|splits|freezes|grounds|stores|switches|enables|runs|computes|often|exceed)\b"
        r"(?:\s+(?:to|with|for|in|as|a|an|the)\s+([A-Za-z0-9\-]+(?:\s+[A-Za-z0-9\-]+){0,2}))?",
        main_clause,
    )
    if m_subj:
        subj = m_subj.group(1).strip(" ,;:-")
        obj = (m_subj.group(2) or "").strip(" ,;:-.")
        if subj.lower() in {"it", "they", "this", "that", "we"} and obj:
            return _smart_title_case(obj)
        if len(subj) >= 4 and subj.lower() not in _STOPWORDS and not subj.isdigit() and subj.lower() not in {"chunk", "chunks", "system", "method"}:
            return _smart_title_case(subj)

    terms = [t for t in tokenize_terms(main_clause) if not t.isdigit() and len(t) > 2]
    if not terms:
        return fallback
    return _smart_title_case(" ".join(list(dict.fromkeys(terms))[:3]))


def _clean_doc_title(filename: str) -> str:
    stem = re.sub(r"\.pdf$", "", filename or "Document", flags=re.I)
    cleaned = stem.replace("_", " ").replace("-", " ").strip()
    if not cleaned:
        return "Document"
    return _smart_title_case(cleaned)


def _strip_heading_echo(text: str, label: str) -> str:
    """Avoid repeating '**Topic:** Topic ...' at the start of a bullet."""
    cleaned = text.strip()
    if ":" in cleaned:
        left, right = cleaned.split(":", 1)
        if left.strip().lower() == label.strip().lower() and len(right.strip()) > 12:
            return right.strip()
    return cleaned


def _format_cited_sentence(item: dict) -> str:
    txt = trim_complete(item["text"], 300)
    return f"{txt} [Page {item['page']}]"


def _extract_definitions(candidates: list[dict], limit: int = 5) -> list[tuple[str, str, int]]:
    """Extract clean term -> definition pairs grounded in page numbers."""
    defs: list[tuple[str, str, int]] = []
    seen_terms: set[str] = set()
    ordered = sorted(
        candidates,
        key=lambda c: c["probs"].get("definition", 0.0) + (0.25 if _PAREN_ABBREV.search(c["text"]) else 0.0),
        reverse=True,
    )
    for c in ordered:
        txt = c["text"]
        m_abbr = re.search(r"([A-Z][A-Za-z0-9\-\s]{2,42})\s+\(([A-Z][A-Za-z0-9\-]{1,10})\)", txt)
        m_def = re.match(
            r"^([A-Z][A-Za-z0-9\-\s()]{2,48}?)\s+(?:is\s+(?:a|an|the)|are|refers\s+to|enables|combines|freezes|splits|grounds|uses)\s+(.+)$",
            txt,
        )
        if m_abbr:
            term = f"{m_abbr.group(1).strip()} ({m_abbr.group(2).strip()})"
        elif m_def:
            term = m_def.group(1).strip(" :-")
        else:
            term = _topic_label(txt)
        key = term.lower()
        if key in seen_terms or len(term) < 3:
            continue
        seen_terms.add(key)
        defs.append((term, trim_complete(txt, 260), int(c["page"])))
        if len(defs) >= limit:
            break
    return defs


def synthesize_summary(
    chunks: list[dict],
    mode: SummaryMode,
    filename: str = "document.pdf",
) -> str:
    """Generate distinct, coherent, cited summaries using trained weights + TextRank + MMR."""
    candidates, _headings = _build_sentence_candidates(chunks)
    if not candidates:
        return "### Summary Unavailable\n\nNo readable text passages were found in this document."

    doc_title = _clean_doc_title(filename)
    used: set[int] = set()

    if mode == "executive":
        overview_picks = _select_mmr(
            candidates,
            role_weights={"overview": 1.0, "finding": 0.45, "definition": 0.25},
            k=min(2, len(candidates)),
            exclude_indices=used,
        )
        overview_picks.sort(key=lambda c: c["index"])
        used.update(c["index"] for c in overview_picks)

        remaining_after_overview = [c for c in candidates if c["index"] not in used]
        purpose_picks = (
            _select_mmr(
                candidates,
                role_weights={"method": 0.85, "overview": 0.55, "definition": 0.35},
                k=1,
                exclude_indices=used,
            )
            if len(remaining_after_overview) >= 3
            else []
        )
        used.update(c["index"] for c in purpose_picks)

        finding_k = min(5, max(2, len(candidates) - len(used)))
        finding_picks = _select_mmr(
            candidates,
            role_weights={"finding": 1.0, "definition": 0.45, "method": 0.4},
            k=finding_k,
            exclude_indices=used if len(candidates) > 3 else None,
        )
        finding_picks.sort(key=lambda c: c["index"])

        overview_para = " ".join(_format_cited_sentence(c) for c in overview_picks)
        lines = [
            f"### Executive Summary — {doc_title}",
            "",
            overview_para,
        ]
        if purpose_picks:
            lines.extend(
                [
                    "",
                    "#### Core Approach & Scope",
                    " ".join(_format_cited_sentence(c) for c in purpose_picks),
                ]
            )
        if finding_picks:
            lines.extend(["", "#### Key Findings & Takeaways", ""])
            for item in finding_picks:
                label = _topic_label(item["text"])
                body = _strip_heading_echo(trim_complete(item["text"], 260), label)
                lines.append(f"- **{label}:** {body} [Page {item['page']}]")
        return "\n".join(lines)

    if mode == "bullets":
        total_bullets = min(max(4, len(chunks) + 3), 12, len(candidates))
        picked = _select_mmr(
            candidates,
            role_weights={"finding": 0.75, "overview": 0.65, "method": 0.6, "definition": 0.55},
            k=total_bullets,
        )
        picked.sort(key=lambda c: c["index"])
        groups: dict[str, list[dict]] = {}
        for item in picked:
            theme = item["heading"]
            if theme.lower() == f"page {item['page']}":
                theme = f"Page {item['page']} Highlights"
            groups.setdefault(theme, []).append(item)

        lines = [f"### Structured Key Takeaways — {doc_title}"]
        for theme, items in groups.items():
            lines.extend(["", f"#### {theme}", ""])
            for item in items:
                label = _topic_label(item["text"])
                body = _strip_heading_echo(trim_complete(item["text"], 250), label)
                lines.append(f"- **{label}:** {body} [Page {item['page']}]")
        return "\n".join(lines)

    if mode == "detailed":
        pages = sorted({int(c["page"]) for c in candidates})
        if len(pages) <= 4:
            buckets = [[p] for p in pages]
        else:
            step = max(2, math.ceil(len(pages) / 5))
            buckets = [pages[i : i + step] for i in range(0, len(pages), step)]

        lines = [f"### Detailed Section-by-Section Analysis — {doc_title}"]
        for sec_idx, page_span in enumerate(buckets, start=1):
            span_cands = [c for c in candidates if int(c["page"]) in page_span]
            if not span_cands:
                continue
            span_label = (
                f"Page {page_span[0]}"
                if len(page_span) == 1
                else f"Pages {page_span[0]}–{page_span[-1]}"
            )
            topic = span_cands[0]["heading"]
            heading_suffix = f": {topic}" if topic and not topic.startswith("Page ") else ""
            chosen = _select_mmr(
                span_cands,
                role_weights={"overview": 0.65, "method": 0.75, "finding": 0.85, "definition": 0.55},
                k=min(4, len(span_cands)),
            )
            chosen.sort(key=lambda c: c["index"])
            lines.extend(["", f"#### Section {sec_idx} ({span_label}{heading_suffix})", ""])
            lines.append(_format_cited_sentence(chosen[0]))
            if len(chosen) > 1:
                lines.append("")
                for item in chosen[1:]:
                    lines.append(f"- {_format_cited_sentence(item)}")
        return "\n".join(lines)

    # study_notes mode
    defs = _extract_definitions(candidates, limit=5)
    def_texts = {d[1] for d in defs}
    fact_pool = [c for c in candidates if trim_complete(c["text"], 260) not in def_texts] or candidates
    facts = _select_mmr(
        fact_pool,
        role_weights={"finding": 0.85, "method": 0.75, "definition": 0.4},
        k=min(5, len(fact_pool)),
    )
    facts.sort(key=lambda c: c["index"])
    qa_cards = synthesize_flashcards(chunks, filename=filename, num_cards=min(4, max(2, len(candidates))))

    lines = [f"### Study Notes & Active Recall Guide — {doc_title}"]
    if defs:
        lines.extend(["", "#### Core Concepts & Terminology", ""])
        for term, explanation, pg in defs:
            lines.append(f"- **{term}:** {explanation} [Page {pg}]")
    if facts:
        lines.extend(["", "#### Key Mechanisms, Metrics & Revision Points", ""])
        for item in facts:
            lines.append(f"- {_format_cited_sentence(item)}")
    if qa_cards:
        lines.extend(["", "#### Quick Self-Test Q&A", ""])
        for idx, card in enumerate(qa_cards, start=1):
            lines.append(f"{idx}. **{card.question}**  \n   *Answer:* {card.answer} [Page {card.page_number}]")
    return "\n".join(lines)


def _score_sentence_against_question(
    sentence_item: dict,
    q_terms: list[str],
    q_bigrams: set[tuple[str, str]],
    intent: str,
) -> float:
    """Rank an individual sentence for grounded question answering."""
    s_tokens = sentence_item["tokens"]
    if not s_tokens:
        return 0.0
    s_set = set(s_tokens)
    overlap = sum(1 for t in q_terms if t in s_set)
    q_cov = overlap / max(len(set(q_terms)), 1)

    s_bigrams = set(zip(s_tokens, s_tokens[1:]))
    bigram_hits = len(q_bigrams & s_bigrams)

    probs = sentence_item["probs"]
    intent_bonus = 0.0
    if intent == "definition":
        intent_bonus = 0.45 * probs.get("definition", 0.0) + (0.2 if _DEF_COPULA.search(sentence_item["text"]) else 0.0)
    elif intent == "why":
        intent_bonus = 0.45 * probs.get("finding", 0.0) + (0.2 if re.search(r"\b(because|reduces|improves|prevents|enables|to\s+[a-z]+)\b", sentence_item["text"], re.I) else 0.0)
    elif intent == "how":
        intent_bonus = 0.45 * probs.get("method", 0.0)
    elif intent == "findings":
        intent_bonus = 0.55 * probs.get("finding", 0.0) + 0.25 * probs.get("overview", 0.0)
    elif intent == "limitations":
        if re.search(r"\b(limit(?:ation|ed)?|risk|challenge|drawback|weakness|fail|cannot|exceed|without|future|caveat)\b", sentence_item["text"], re.I):
            intent_bonus = 0.85
    else:
        intent_bonus = 0.25 * (1.0 - probs.get("noise", 0.0))

    metric_hit = 0.15 if (re.search(r"\d|how\s+many|what\s+(?:value|constant|rate|percent)", " ".join(q_terms)) and _METRIC_CUES.search(sentence_item["text"])) else 0.0
    return (1.6 * q_cov) + (0.55 * bigram_hits) + intent_bonus + metric_hit + 0.25 * sentence_item["salience"]


def _detect_question_intent(question: str) -> str:
    q = question.strip().lower()
    if re.search(r"\b(exam|viva|quiz|flashcard|test\s+questions|practice\s+questions)\b", q):
        return "exam_quiz"
    if re.search(r"\b(limitation|risk|challenge|future\s+work|drawback|weakness|shortcoming)\b", q):
        return "limitations"
    if re.search(r"\b(main\s+finding|key\s+finding|conclusion|summary|takeaway|outcome|result)\b", q):
        return "findings"
    if re.search(r"\b(method(?:ology)?|step\s+by\s+step|workflow|architecture|how\s+does|how\s+do|process|pipeline)\b", q):
        return "how"
    if re.search(r"\b(why|benefit|advantage|purpose|reduce|prevent|improve)\b", q):
        return "why"
    if re.search(r"\b(what\s+is|what\s+are|what\s+does|define|meaning|stand\s+for)\b", q):
        return "definition"
    return "general"


def synthesize_qa_answer(question: str, sources: list[SourceCitation]) -> str:
    """Compose a question-aware, complete, cited answer from retrieved passages."""
    if not sources:
        return "I could not find relevant passages in your uploaded PDF(s) to answer that question."

    # Build sentence candidates from full chunk content (not truncated snippets)
    source_chunks = [
        {
            "page_number": src.page_number,
            "content": src.full_text or src.snippet,
            "filename": src.filename,
        }
        for src in sources
    ]
    candidates, _ = _build_sentence_candidates(source_chunks)
    if not candidates:
        return "\n".join(f"- **[Page {s.page_number}]** {trim_complete(s.snippet, 260)}" for s in sources[:3])

    # Attach retrieval priority prior from hybrid source rank
    page_prior: dict[int, float] = {}
    for rank, src in enumerate(sources):
        page_prior.setdefault(src.page_number, 1.0 / (rank + 1.0))

    intent = _detect_question_intent(question)
    q_terms = tokenize_terms(question)
    q_bigrams = set(zip(q_terms, q_terms[1:]))

    if intent == "exam_quiz":
        cards = synthesize_flashcards(source_chunks, filename=sources[0].filename, num_cards=5)
        lines = ["Here are grounded practice & viva questions based on your document:", ""]
        for i, card in enumerate(cards, start=1):
            lines.append(f"{i}. **{card.question}**  \n   *Answer:* {card.answer} [Page {card.page_number}]")
        return "\n".join(lines)

    for c in candidates:
        q_score = _score_sentence_against_question(c, q_terms, q_bigrams, intent)
        c["qa_score"] = q_score + 0.35 * page_prior.get(c["page"], 0.2)

    ranked = sorted(candidates, key=lambda c: c["qa_score"], reverse=True)

    # Deduplicate selected answer sentences via cosine similarity
    picked: list[dict] = []
    for item in ranked:
        if len(picked) >= 4:
            break
        if any(_cosine_dict(item["vec"], item["norm"], p["vec"], p["norm"]) > 0.68 for p in picked):
            continue
        picked.append(item)

    if not picked:
        return f"From the closest passage in your PDF: {trim_complete(sources[0].snippet, 260)} [Page {sources[0].page_number}]"

    if intent == "limitations":
        has_explicit_lim = any(
            re.search(r"\b(limit(?:ation|ed)?|risk|challenge|drawback|weakness|exceed|cannot|without|future\s+work)\b", p["text"], re.I)
            for p in picked
        )
        if not has_explicit_lim:
            lead = (
                "The retrieved sections do not explicitly list formal limitations or future work, "
                "though the following scope notes are relevant:"
            )
            bullets = "\n".join(f"- {_format_cited_sentence(p)}" for p in picked[:3])
            return f"{lead}\n\n{bullets}"

    if intent == "how":
        # Preserve reading order for step-by-step explanations
        ordered = sorted(picked[:4], key=lambda c: (c["page"], c["index"]))
        lines = ["Here is how the process works based on your PDF:", ""]
        for i, item in enumerate(ordered, start=1):
            lines.append(f"{i}. {_format_cited_sentence(item)}")
        return "\n".join(lines)

    if intent == "findings":
        lead = _format_cited_sentence(picked[0])
        if len(picked) == 1:
            return lead
        bullets = "\n".join(f"- {_format_cited_sentence(p)}" for p in picked[1:4])
        return f"**Key Finding:** {lead}\n\n**Supporting Details:**\n{bullets}"

    # Direct factual / why / definition / general answer
    lead = _format_cited_sentence(picked[0])
    if len(picked) == 1:
        return lead
    support = "\n".join(f"- {_format_cited_sentence(p)}" for p in picked[1:3])
    return f"{lead}\n\n**Additional Context:**\n{support}"


def synthesize_flashcards(
    chunks: list[dict],
    filename: str = "document.pdf",
    num_cards: int = 6,
) -> list[QuizCard]:
    """Generate clean, non-truncated study flashcards with specific questions and topics."""
    if not chunks:
        return []
    candidates, _ = _build_sentence_candidates(chunks)
    if not candidates:
        return []

    picked = _select_mmr(
        candidates,
        role_weights={"definition": 0.9, "finding": 0.75, "method": 0.7, "overview": 0.45},
        k=min(max(num_cards, 1), len(candidates)),
    )
    picked.sort(key=lambda c: (c["page"], c["index"]))

    cards: list[QuizCard] = []
    for item in picked[:num_cards]:
        sent = trim_complete(item["text"], 280)
        pg = int(item["page"])
        topic = _topic_label(sent, fallback=f"Page {pg}")[:42]
        probs = item["probs"]
        dom_role = max(("definition", "finding", "method", "overview"), key=lambda r: probs.get(r, 0.0))

        m_abbr = re.search(r"([A-Z][A-Za-z0-9\-]+(?:\s+[A-Z][A-Za-z0-9\-]+){0,3})\s+\(([A-Z][A-Za-z0-9\-]{2,10})\)", sent)
        m_subj = re.match(
            r"^(?:(?:The|A|An|Every|Each|Our|This)\s+)?([A-Za-z0-9\-()]+(?:\s+[A-Za-z0-9\-()]+){0,3}?)\s+"
            r"(?:is|are|refers\s+to|uses|combines|splits|freezes|grounds|lets|stores|reduces|improves|enables)\b",
            sent,
        )

        if m_abbr:
            question = f"What is {m_abbr.group(1).strip()} ({m_abbr.group(2).strip()}), and how does it work?"
        elif dom_role == "definition" and m_subj:
            subj = m_subj.group(1).strip()
            question = f"What is {subj}?"
        elif dom_role == "method":
            subj = m_subj.group(1).strip() if (m_subj and len(m_subj.group(1).strip().split()) <= 3 and "," not in m_subj.group(1)) else topic
            if subj.lower() in {"paperlens", "system", "model", "it", "they"}:
                subj = topic
            question = f"How does {subj} work according to the document?"
        elif dom_role == "finding":
            question = f"What key outcome or advantage is reported for {topic}?"
        else:
            question = f"What core concept is described regarding {topic}?"

        cards.append(
            QuizCard(
                id=str(uuid.uuid4()),
                question=question,
                answer=sent,
                page_number=pg,
                topic=topic,
            )
        )

    return cards or [
        QuizCard(
            id="card-1-0",
            question=f"What is the primary subject of {_clean_doc_title(filename)}?",
            answer=trim_complete(chunks[0]["content"], 260),
            page_number=int(chunks[0]["page_number"]),
            topic="Overview",
        )
    ]
