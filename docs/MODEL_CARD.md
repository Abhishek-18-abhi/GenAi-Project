# Model Card: PaperLens Sentence Rhetorical Classifier (`paperlens-rhetorical-softmax-v2`)

## 1. Model Overview
- **Architecture:** 5-class L2-regularized multinomial logistic regression (Softmax) over 20 handcrafted structural, positional, and lexical features (`backend/app/services/nlp_engine.py`, weights stored in `backend/app/services/trained_weights.json`).
- **Classes:** `overview`, `finding`, `method`, `definition`, `noise`.
- **Intended Role:** Lightweight fallback structural signal used alongside TextRank and Maximal Marginal Relevance (MMR) when Gemini LLM summarization/Q&A is unavailable or disabled. **Not** intended as a standalone academic discourse tagger without domain adaptation.

## 2. Dataset & Honest Split Protocol
- **Dataset (`backend/eval/data/rhetorical_sentences.jsonl`):** 1,250 real sentences (250 per class):
  - 1,000 author-labeled scientific sentences sampled from **PubMed 20k RCT** (`OBJECTIVE -> overview`, `METHODS -> method`, `RESULTS`/`CONCLUSIONS -> finding`, `BACKGROUND -> definition`).
  - 250 real non-prose lines (`noise`) extracted directly from 4 public PDFs (`Attention Is All You Need`, `RAG`, `LoRA`, `NIST AI RMF 1.0`) covering page headers/footers, bibliography entries, table fragments, figure labels, and URLs.
- **Leak-Free Split:** Group-aware stratified split grouped by source abstract / PDF page (`train = 871`, `validation = 190`, `held_out_test = 189`), ensuring no abstract sentences appear in multiple splits.

## 3. Evaluation Results (Held-Out Test Set, `n = 189`)
- **5-Fold Group-Stratified Cross-Validation (`n = 1,061` train+val):**
  - Accuracy: `0.5960 +/- 0.0557`
  - Macro-F1: `0.5686 +/- 0.0327`

| Model (evaluated on identical Held-Out Test split, `n=189`) | Accuracy | Macro-F1 |
| --- | ---: | ---: |
| Majority Class Baseline (`definition`) | 0.1958 | 0.0655 |
| **PaperLens 20-Feature Softmax (`trained_weights.json`)** | **0.5767** | **0.5380** |
| Pure-Python Unigram+Bigram TF-IDF + L2 Logistic Regression Baseline | **0.7090** | **0.7060** |

### Per-Class Held-Out Test Performance (PaperLens 20-Feature Softmax)
- `overview`: Precision `0.5224`, Recall `0.9211`, F1 `0.6667` (`n=38`)
- `finding`: Precision `0.5833`, Recall `0.1892`, F1 `0.2857` (`n=37`)
- `method`: Precision `0.5676`, Recall `0.5676`, F1 `0.5676` (`n=37`)
- `definition`: Precision `0.2500`, Recall `0.2162`, F1 `0.2319` (`n=37`)
- `noise`: Precision `0.9268`, Recall `0.9500`, F1 `0.9383` (`n=40`)

### 5x5 Held-Out Test Confusion Matrix (`PaperLens 20-Feature Softmax`)
Rows = true label, Columns = predicted label `[overview, finding, method, definition, noise]`:

| True \ Pred | overview | finding | method | definition | noise |
| --- | ---: | ---: | ---: | ---: | ---: |
| **overview** | 35 | 1 | 0 | 2 | 0 |
| **finding** | 0 | 7 | 14 | 16 | 0 |
| **method** | 9 | 0 | 21 | 5 | 2 |
| **definition** | 23 | 3 | 2 | 8 | 1 |
| **noise** | 0 | 1 | 0 | 1 | 38 |

## 4. Key Limitations & Failure Modes
1. **Handcrafted Feature Bottleneck:** The 20 handcrafted structural cues (`overview`/`finding`/`method`/`definition` regex lists) were designed for computer science whitepapers and still depend heavily on relative position inside a section (`rel_pos`). Across biomedical abstract sentences, the compact 20-feature model improves markedly over majority voting (`0.5767` vs `0.1958`), yet struggles to separate `finding` (`F1=0.2857`) and `definition` (`F1=0.2319`) without richer lexical n-grams, trailing the TF-IDF + Logistic Regression baseline (`0.7090` accuracy, `0.7060` Macro-F1).
2. **Domain & Label Mapping Shift:** Mapping PubMed `BACKGROUND` sentences to `definition` and `RESULTS`/`CONCLUSIONS` to `finding` introduces label mismatch relative to explicit textbook definitions ("X is defined as...").
3. **Why Noise Separates Cleanly:** `noise` achieves `0.9383` F1 mainly because bibliographic citations, short captions, URLs, and table numbers differ clearly in length, numeric density, and capitalization from abstract prose sentences.
4. **Future Improvement:** Upgrading the fallback runtime classifier from 20 handcrafted features to quantized sparse TF-IDF n-grams (matching the `0.7090` baseline evaluated here) or a distilled cross-encoder trained across multi-domain PDFs would meaningfully improve non-positional classification.
