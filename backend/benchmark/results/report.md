# DocuMind retrieval evaluation

48 questions across 6 synthetic PDFs. Phase A (64ffb45) compared with Phase B (30136f9).

| Metric | Before | After | Change (percentage points) |
|---|---:|---:|---:|
| Retrieval hit@1 | 30/36 (83.3%) | 35/36 (97.2%) | +13.9 |
| Retrieval hit@5 | 30/36 (83.3%) | 35/36 (97.2%) | +13.9 |
| Citation accuracy | 30/93 (32.3%) | 34/38 (89.5%) | +57.2 |
| Citation coverage | 30/36 (83.3%) | 34/36 (94.4%) | +11.1 |
| Not-found accuracy | 2/12 (16.7%) | 9/12 (75.0%) | +58.3 |
| False abstentions (lower is better) | 1/36 (2.8%) | 1/36 (2.8%) | +0.0 |

## Results by question type

| Group | Questions | Hit@1 before | Hit@1 after | Citation coverage before | Citation coverage after |
|---|---:|---:|---:|---:|---:|
| prose | 22 | 22/22 (100.0%) | 21/22 (95.5%) | 22/22 (100.0%) | 21/22 (95.5%) |
| table | 8 | 8/8 (100.0%) | 8/8 (100.0%) | 8/8 (100.0%) | 8/8 (100.0%) |
| scan | 6 | 0/6 (0.0%) | 6/6 (100.0%) | 0/6 (0.0%) | 5/6 (83.3%) |
| document | 18 | 15/18 (83.3%) | 18/18 (100.0%) | 15/18 (83.3%) | 18/18 (100.0%) |
| library | 18 | 15/18 (83.3%) | 17/18 (94.4%) | 15/18 (83.3%) | 16/18 (88.9%) |

## Phase B misses and extra citations

- field-notes-2-1 — Who was the lead observer for the heron count? (no supporting citation, unsupported citation)
- field-notes-negative-1 — Which laboratory tested sample WS-204? (answered without evidence, unsupported citation)
- equipment-negative-1 — What is the repair price for RX-501? (answered without evidence, unsupported citation)
- conference-1-1 — Where do robotics groups collect their kits? (expected page absent, no supporting citation, false abstention)
- conference-negative-1 — What is the ticket price for the robotics workshop? (answered without evidence, unsupported citation)

See [scoring rules](../README.md) and [question-level results](cases.json).
