# PaperLens Evaluation & Ablation Report (56 Real Public PDF Questions)

- **Corpus:** arxiv_1706_03762_attention.pdf, arxiv_2005_11401_rag.pdf, arxiv_2106_09685_lora.pdf, nist_ai_rmf_100_1.pdf
- **Mode:** `offline_deterministic_eval` (LLM Judge: `skipped_no_api_key`, Cost/query: `$0.0000`)
- **Citation Precision (ground-truth page match):** `0.4828`

## Retrieval & Chunking Ablations

| Configuration | Hit@1 | Hit@3 | Hit@5 | MRR | Latency (ms/q) |
| --- | ---: | ---: | ---: | ---: | ---: |
| BM25 Only (900/160, k=5) | 0.6964 | 0.9107 | 0.9464 | 0.8036 | 33.59 |
| Dense Only (900/160, k=5) | 0.5357 | 0.8214 | 0.9464 | 0.6902 | 50.40 |
| Hybrid RRF (900/160, k=5) | 0.6429 | 0.9107 | 0.9464 | 0.7729 | 109.11 |
| Hybrid RRF + CrossRerank + MMR | 0.6964 | 0.8750 | 0.9464 | 0.7976 | 298.00 |
| Chunk=500, Overlap=100 (Hybrid) | 0.6429 | 0.8929 | 0.9464 | 0.7714 | 123.39 |
| Chunk=1500, Overlap=250 (Hybrid) | 0.6071 | 0.9286 | 0.9464 | 0.7634 | 101.37 |
| Chunk=900, Overlap=0 (Hybrid) | 0.6607 | 0.9286 | 0.9643 | 0.7946 | 101.14 |

## Top-K Ablation (Hybrid RRF, Chunk=900, Overlap=160)

| Cutoff | Recall@K | MRR | Latency (ms/q) |
| --- | ---: | ---: | ---: |
| top_k=3 | 0.8929 | 0.7589 | 81.82 |
| top_k=5 | 0.9286 | 0.7693 | 83.62 |
| top_k=8 | 0.9464 | 0.7729 | 86.40 |

## Conversational Query Rewriting Ablation (4 follow-up queries)

- Without rewrite: Hit@1=0.7500, Hit@3=1.0000, MRR=0.8750
- With rewrite: Hit@1=0.7500, Hit@3=1.0000, MRR=0.8333

## Category Breakdown (Where Hybrid Helps vs Does Not)

| Category | N | BM25 MRR | Dense MRR | Hybrid MRR |
| --- | ---: | ---: | ---: | ---: |
| architecture | 8 | 0.8542 | 0.5729 | 0.6875 |
| conceptual | 10 | 0.9250 | 0.7917 | 0.8833 |
| definition | 6 | 0.7500 | 0.6389 | 0.7500 |
| exact_metric | 16 | 0.7708 | 0.7156 | 0.7625 |
| followup | 4 | 0.8750 | 0.8750 | 0.8750 |
| governance | 9 | 0.6204 | 0.5407 | 0.6389 |
| overview | 3 | 1.0000 | 0.8333 | 1.0000 |
