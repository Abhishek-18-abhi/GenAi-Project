# DocuMind evaluation

## Expanded comparison

[Read the 104-question report](expanded/report.md), [inspect the answer traces](expanded/cases.json) or download the [offline viewer](expanded/comparison.html). Choose **Holdout** for examples written after both implementations were frozen. Use **Regression** to see cases that lost citation support or stopped declining a missing answer.

Both snapshots already use hybrid search, RRF, BGE reranking, table parsing and English OCR. This run compares [7efe3c3](https://github.com/Abhishek-18-abhi/GenAi-Project/commit/7efe3c3d3ad32bee555ce32ef649c8bfc8bb35a9) with [03caea4](https://github.com/Abhishek-18-abhi/GenAi-Project/commit/03caea4c176375e7ee85166b476617fdf6c8e082). Changes include evidence windows, attribute checks, OCR handling and validation of streamed citation labels.

The original 48 development questions share a library with [56 new questions](holdout.py) on seven fictional PDFs about a planetarium, orchard, ferry, print shop, museum, artist residency and choir. The holdout includes 22 prose questions, 10 table lookups, 10 scans and 14 missing facts. Each set is evenly divided between document and library scope. Searching all 13 documents introduces new distractors, so even development results can differ from a six-document run. The examples share the original page templates and English language, which limits generalization.

Use the environment and database instructions below, then run from `backend` with a full checkout containing both revisions.

    python -m pytest tests/test_benchmark.py -q
    python -m benchmark.run --expanded

The CLI runs both archived applications in separate interpreters, prints overall and split metrics, and writes the Markdown, JSON and offline HTML under `expanded/`. It leaves `results/` unchanged. The recorded expanded run used two concurrent workers with independent temporary tables on a test branch and local model weights. No customer documents or production credentials are needed.

### Findings to investigate

- On the holdout, correct first pages rose from 36 to 38 out of 42, while correct abstentions fell from 10 to 9 out of 14. The small sample makes a single extra mistake worth 7.1 percentage points.
- For `handbook-1-1` the cited text contains the 21-day period, but the newer response ends at “The standard loan”. The hosted extract fallback can put a citation at the start of a multiline passage. The newer line filter discards continuation lines without a citation. Test complete quote boundaries before changing relevance thresholds.
- For `planetarium-negative-0` both releases return the show start time when asked about duration. A shared topic alone does not establish the requested fact. Add independent questions about closely related attributes when assessing a fix.
- Holdout results now serve as regression examples. Use new unseen documents for any future generalization claim.

## Original comparison

[Read the comparison](results/report.md) or download [the self-contained HTML viewer](results/comparison.html) and open it in your browser. Expand a question to compare the ranked pages, answer, and citations. [The raw results](results/cases.json) include the answer key and scores.

## Reading the recorded run

- Phase B found all six scanned pages, up from zero. It found 21 of 22 prose answers, down from 22. Both versions found all eight table answers. The table set is too small to demonstrate a retrieval improvement.
- All five Phase B failures were library searches. A robotics question about collecting kits lost its correct match. The heron question found the right page but selected the tally sentence instead of the adjoining observer name. Three unsupported questions asked about the testing laboratory, repair cost or ticket price. Each received a related excerpt that omitted the requested fact.
- Phase A returned multiple citations on 28 questions. Phase B returned at most one on this set. The gain in precision partly reflects fewer extra references. Supporting coverage also increased from 30 to 34 of 36 questions.
- The hosted provider can return raw evidence as a fallback. A synthetic instruction embedded in the service records appeared inside a quoted extract on one Phase B question. This is a reminder to treat even well-cited text as untrusted. The benchmark does not certify prompt-injection resistance.

The most useful follow-up checks are adjacent-sentence evidence, paraphrases with weak word overlap, and missing attributes for known entities. Use fresh holdout examples when tuning.

## What the run measures

The generator creates six fictional three-page PDFs covering a library handbook, shipment records, field notes, finances, equipment and a conference. Of 48 questions, 22 target prose, eight target ruled tables, six target image-only pages, and 12 have no supporting answer. Half are scoped to one document and half search the entire library. The absent facts include close distractors such as a different tracking code. All labels are in [corpus.py](corpus.py).

Both versions receive the same bytes and independent questions with no conversation history. The runner exports the backend from each pinned Git commit into a temporary directory and starts it in a fresh interpreter. The same local CPU runs the hosted adapters for quantized BGE and SmolLM2-360M-Instruct. The hosted exact-quote checks and extract fallback remain enabled. The runner preloads the decoder and rejects runs with evidence but no token usage.

The first run uses the [Phase A snapshot](https://github.com/Abhishek-18-abhi/GenAi-Project/commit/64ffb459f1e0f23c558a2fe3f406638da1389013). It searches by cosine similarity, returns up to five chunks and filters at 0.48. The second run uses the [Phase B snapshot](https://github.com/Abhishek-18-abhi/GenAi-Project/commit/30136f9f86cf7327acbbeff514001b90b1389d31) with hybrid retrieval, reranking, 0.53 minimum relevance, OCR, table extraction and updated citations. The comparison includes all those changes together.

Only the database connection factory is replaced to keep each run inside a single temporary Postgres session. Real pgvector and Postgres full-text queries execute on session-local tables. The tiny corpus uses exact scans without production indexes. The worker calls the archived parser, chunker, embedder, retrieval, answer streaming, and citation functions. It bypasses the HTTP layer, job orchestration, usage accounting and billing. It does not contact a paid model provider.

## Scoring

- **Retrieval hit@1 and hit@5** count answerable questions where the expected document and page appear within the first one or five returned results after filtering. Empty results are misses.
- **Citation accuracy** is precision over all returned citations. Each must match the document and page and contain every required evidence fragment, ignoring case and whitespace and respecting word boundaries. For example, the identifier and value are both required for a table lookup. Extra citations to unrelated pages count against precision. Citations on unanswerable questions also count against it.
- **Citation coverage** counts answerable questions with at least one correct citation. This guards against increasing precision by returning fewer references.
- **Answer evidence match** in the expanded report checks for every required evidence fragment in the answer text after removing numeric citation labels. A truncated answer can fail despite a correct citation. This diagnostic can also miss valid paraphrases, alternative number formats and answers that omit an identifier already in the question. A literal match alone cannot rule out a contradiction.
- **Not-found accuracy** counts the negative controls that return the application's exact missing-evidence response without citations.
- **False abstentions** count answerable questions receiving that same missing-evidence response without citations.
- The interactive viewer labels an answerable case as passing if it has at least one correct citation and no incorrect citations. Missing-answer cases pass only for a correct abstention. This stricter per-question check differs from citation precision.

These checks measure evidence and refusal behavior. They cannot establish that every sentence is correct, validate visual highlight placement or detect all misleading answers. A snippet can contain the expected text by chance. The corpus is small, English and synthetic. Do not treat these results as production accuracy or latency.

## Repeat the comparison

Use Python 3.12, a full Git checkout including both revisions, and the backend requirements. Set BENCHMARK_DATABASE_URL in your private environment to a disposable Postgres database named documind with the vector extension and permission to create temporary tables. The commands below run from backend. They never need production credentials. The first execution downloads the pinned ONNX weights if absent.

    python -m pytest tests/test_benchmark.py -q
    python -m benchmark.run

The runner prints the before/after table and writes results/report.md, results/cases.json and results/comparison.html after both sets finish. The HTML viewer works offline. To rebuild the viewer from the results alone, run python -m benchmark.viewer. To inspect the generated PDFs and answer key without a database, run the following from backend.

    python -c "from pathlib import Path; from benchmark.corpus import generate; generate(Path('benchmark-samples'))"

The recorded comparison used Python 3.12.16, ONNX Runtime 1.32.0, tokenizers 0.23.3, PyMuPDF 1.28.2, NumPy 2.5.5, psycopg 3.3.10 and SQLAlchemy 2.0.59. The BGE model revision is ea104dacec62c0de699686887e3f920caeb4f3e3 and the SmolLM2 revision is a10cc1512eabd3dde888204e902eca88bddb4951.

PDF extraction, model libraries, CPU rounding and tie ordering can vary across machines. The benchmark is pinned to the two commits. Updating it to measure a later revision requires an explicit change to REVISIONS and the report labels.
