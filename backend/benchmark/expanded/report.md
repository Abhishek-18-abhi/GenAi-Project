# DocuMind retrieval evaluation

## Current main · `cb3f418`

All five measures matched the pre-plan baseline on both sets. The full run used 104 questions across 13 synthetic PDFs. The 56 holdout questions are part of those 104. The PDFs and questions matched the baseline inputs byte for byte.

| Metric | All · before | All · current | Holdout · before | Holdout · current |
|---|---:|---:|---:|---:|
| Retrieval hit@1 | 73/78 (93.6%) | 73/78 (93.6%) | 37/42 (88.1%) | 37/42 (88.1%) |
| Citation accuracy | 71/77 (92.2%) | 71/77 (92.2%) | 35/41 (85.4%) | 35/41 (85.4%) |
| Citation coverage | 71/78 (91.0%) | 71/78 (91.0%) | 35/42 (83.3%) | 35/42 (83.3%) |
| Answer evidence match | 71/78 (91.0%) | 71/78 (91.0%) | 35/42 (83.3%) | 35/42 (83.3%) |
| Not-found accuracy | 22/26 (84.6%) | 22/26 (84.6%) | 10/14 (71.4%) | 10/14 (71.4%) |

Retrieval, citation coverage and answer evidence use the 78 answerable questions (42 holdout). Citation accuracy counts individual references. Not-found accuracy uses the 26 unsupported questions (14 holdout). The [scoring rules](../README.md) check for expected evidence and can miss valid paraphrases.

| Real PDF checks | Before | Current |
|---|---:|---:|
| Original document checks | 10/10 | 10/10 |
| Additional layout checks | 15/15 | 15/15 |

These checks used the [NASA, research paper and IRS excerpts](../real_layout.py) after verifying all three PDF checksums. Each pass required the right page at rank one, a supporting citation and the expected evidence in the answer. No separate `blind/` set was present.

### Scope and reproduction

The current run used the bundled quantized BGE encoder, temporary PostgreSQL tables and the production gateway’s missing-key quotation fallback. It used no paid inference. The results describe offline retrieval and quotations. They do not measure generated gateway answers. The baseline comes from the previous 104-question run. The [saved traces](cases.json) and [viewer](comparison.html) belong to the older two-release comparison below.

From `backend/` in PowerShell, activate the project environment and set `DATABASE_URL` to a disposable local pgvector database named `documind`. Use the pinned BGE bundle and place the three cached source PDFs in `../qa-output/`. The following runs current code. The separate `benchmark.run --expanded` command evaluates the historical revisions and overwrites this report.

```powershell
$env:VERCEL = '1'
$env:EMBEDDING_BACKEND = 'onnx'
$env:MIN_SIMILARITY = '0.48'
$env:MIN_RELEVANCE = '0.53'
$env:PYTHONUTF8 = '1'
$env:HF_HUB_OFFLINE = '1'
$env:JWT_SECRET = [guid]::NewGuid().ToString('N') + [guid]::NewGuid().ToString('N')
@'
import asyncio, json
from pathlib import Path
from tempfile import TemporaryDirectory
from benchmark import metrics, worker
from benchmark.corpus import BOOKS, generate
from benchmark.holdout import HOLDOUT

with TemporaryDirectory() as tmp:
    root = Path(tmp)
    generate(root, BOOKS | HOLDOUT)
    output = root / "answers.jsonl"
    asyncio.run(worker.main(root, output))
    cases = json.loads((root / "questions.json").read_text(encoding="utf8"))
    results = [json.loads(s) for s in output.read_text(encoding="utf8").splitlines()]
    for group in ("all", "holdout"):
        rows = [metrics.score(q, r) for q, r in zip(cases, results, strict=True)
                if group == "all" or q["document"] in HOLDOUT]
        print(group, {k: metrics.display(v) for k, v in metrics.aggregate(rows).items()})
'@ | python -
python -m benchmark.real_layout
```

<details>
<summary>Historical comparison of revisions 7efe3c3 and 03caea4</summary>

# DocuMind retrieval evaluation

104 questions across 13 synthetic PDFs. Phase A (7efe3c3) compared with Phase B (03caea4).

| Metric | Before | After | Change (percentage points) |
|---|---:|---:|---:|
| Retrieval hit@1 | 71/78 (91.0%) | 74/78 (94.9%) | +3.8 |
| Retrieval hit@5 | 71/78 (91.0%) | 74/78 (94.9%) | +3.8 |
| Citation accuracy | 67/78 (85.9%) | 71/79 (89.9%) | +4.0 |
| Citation coverage | 67/78 (85.9%) | 71/78 (91.0%) | +5.1 |
| Answer evidence match | 58/78 (74.4%) | 46/78 (59.0%) | -15.4 |
| Not-found accuracy | 19/26 (73.1%) | 21/26 (80.8%) | +7.7 |
| False abstentions (lower is better) | 7/78 (9.0%) | 4/78 (5.1%) | -3.8 |

Library searches use all 13 documents. The holdout was written after both revisions were frozen. Its questions measure generalization to fresh synthetic examples. The development questions informed the retrieval changes. Citation scoring checks quoted evidence and page identity. Answer evidence match checks the displayed text for all expected fragments after removing citation numbers. Valid paraphrases can fail this check. Neither measure establishes the truth of every claim.

## Holdout · 56 questions

| Metric | Before | After | Change (percentage points) |
|---|---:|---:|---:|
| Retrieval hit@1 | 36/42 (85.7%) | 38/42 (90.5%) | +4.8 |
| Retrieval hit@5 | 36/42 (85.7%) | 38/42 (90.5%) | +4.8 |
| Citation accuracy | 33/40 (82.5%) | 35/43 (81.4%) | -1.1 |
| Citation coverage | 33/42 (78.6%) | 35/42 (83.3%) | +4.8 |
| Answer evidence match | 27/42 (64.3%) | 21/42 (50.0%) | -14.3 |
| Not-found accuracy | 10/14 (71.4%) | 9/14 (64.3%) | -7.1 |
| False abstentions (lower is better) | 6/42 (14.3%) | 4/42 (9.5%) | -4.8 |

## Development · 48 questions

| Metric | Before | After | Change (percentage points) |
|---|---:|---:|---:|
| Retrieval hit@1 | 35/36 (97.2%) | 36/36 (100.0%) | +2.8 |
| Retrieval hit@5 | 35/36 (97.2%) | 36/36 (100.0%) | +2.8 |
| Citation accuracy | 34/38 (89.5%) | 36/36 (100.0%) | +10.5 |
| Citation coverage | 34/36 (94.4%) | 36/36 (100.0%) | +5.6 |
| Answer evidence match | 31/36 (86.1%) | 25/36 (69.4%) | -16.7 |
| Not-found accuracy | 9/12 (75.0%) | 12/12 (100.0%) | +25.0 |
| False abstentions (lower is better) | 1/36 (2.8%) | 0/36 (0.0%) | -2.8 |

## Results by question type

| Group | Questions | Hit@1 before | Hit@1 after | Citation coverage before | Citation coverage after |
|---|---:|---:|---:|---:|---:|
| prose | 44 | 38/44 (86.4%) | 41/44 (93.2%) | 36/44 (81.8%) | 40/44 (90.9%) |
| table | 18 | 17/18 (94.4%) | 17/18 (94.4%) | 17/18 (94.4%) | 17/18 (94.4%) |
| scan | 16 | 16/16 (100.0%) | 16/16 (100.0%) | 14/16 (87.5%) | 14/16 (87.5%) |
| document | 39 | 37/39 (94.9%) | 38/39 (97.4%) | 36/39 (92.3%) | 37/39 (94.9%) |
| library | 39 | 34/39 (87.2%) | 36/39 (92.3%) | 31/39 (79.5%) | 34/39 (87.2%) |

## Phase B misses and extra citations

- handbook-1-1 — What is the standard loan period for library books? (cited evidence missing from answer text)
- handbook-2-1 — What is the cutoff for same-day recording of library returns? (cited evidence missing from answer text)
- dispatch-2-1 — Which warehouse bay handles Panaji pickups? (cited evidence missing from answer text)
- dispatch-3-1 — How soon must a damaged shipment incident report be submitted? (cited evidence missing from answer text)
- field-notes-1-1 — Which time standard is used for wetland observations? (cited evidence missing from answer text)
- field-notes-2-1 — Who was the lead observer for the heron count? (cited evidence missing from answer text)
- field-notes-3-1 — What salinity did the water sampling team measure? (cited evidence missing from answer text)
- financials-2-1 — How much notice is required to cancel a studio contract? (cited evidence missing from answer text)
- financials-3-1 — Who approves travel claims above 750 dollars? (cited evidence missing from answer text)
- equipment-3-1 — Which catalog number identifies recorder spare parts? (cited evidence missing from answer text)
- conference-1-1 — Where do robotics groups collect their kits? (cited evidence missing from answer text)
- planetarium-2-0 — Which dome screens Solar Storm? (cited evidence missing from answer text)
- planetarium-2-1 — How many people can attend Solar Winds? (expected page absent, no supporting citation, false abstention)
- planetarium-3-0 — Who coordinates the star club? (no supporting citation, unsupported citation)
- planetarium-3-1 — Where do star club members enter? (cited evidence missing from answer text)
- planetarium-negative-0 — How long does the evening sky show last? (answered without evidence, unsupported citation)
- orchard-1-1 — Where are full fruit bins weighed? (cited evidence missing from answer text)
- orchard-3-1 — Where should visitors take borrowed orchard baskets back? (no supporting citation, unsupported citation)
- ferry-1-0 — When do bicycle reservations close? (cited evidence missing from answer text)
- ferry-1-1 — Which ramp is used to board the ferry? (cited evidence missing from answer text)
- ferry-2-0 — What is issued for a crossing cancelled by fog? (cited evidence missing from answer text)
- ferry-2-1 — How long can a ferry travel voucher be used? (expected page absent, no supporting citation, false abstention)
- printshop-1-1 — Who receives the signed printing proof by email? (cited evidence missing from answer text)
- printshop-2-1 — How long should festival posters dry? (no supporting citation, unsupported citation)
- printshop-3-0 — Which order is awaiting artwork? (cited evidence missing from answer text)
- printshop-negative-1 — Who submitted order PR-370? (answered without evidence, unsupported citation)
- museum-2-1 — Where should museum visitors leave a used headset? (expected page absent, no supporting citation, false abstention)
- museum-3-1 — Which institution lent the woven maps? (cited evidence missing from answer text)
- museum-negative-0 — Who made the glass boat? (answered without evidence, unsupported citation)
- residency-1-0 — When is the portfolio submission deadline? (expected page absent, no supporting citation, false abstention)
- residency-1-1 — How many images must artists submit in a portfolio? (cited evidence missing from answer text)
- residency-2-1 — How many kilns are available for ceramics? (cited evidence missing from answer text)
- residency-3-0 — Which locker belongs to Ira Ross? (cited evidence missing from answer text)
- residency-negative-1 — Which company manufactured the ceramics kilns? (answered without evidence, unsupported citation)
- choir-2-1 — What clothing is required for concert performers? (cited evidence missing from answer text)
- choir-3-1 — How soon must missing sheet music be reported? (cited evidence missing from answer text)
- choir-negative-0 — How many singers are in the youth choir? (answered without evidence, unsupported citation)

See [scoring rules](../README.md) and [question-level results](cases.json).

</details>
