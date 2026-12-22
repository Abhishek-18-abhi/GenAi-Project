# Phase B retrieval and citations

> Historical rollout notes. For a new installation or an upgrade to the current release, follow the [deployment guide](DEPLOYMENT.md).

## Release

Apply Alembic revision 008 using the direct migration connection. The migration builds a concurrent GIN index over English lexemes in existing chunks. Check that the index is valid in pg_index before marking the rollout complete. The query also works during index creation. Downgrading to 007 removes only that index.

Deploy the web client, API, worker and the English trained data in backend/app/tessdata together. Existing documents immediately participate in hybrid retrieval. OCR and table layout extraction happen at ingestion. Upload a new copy to apply these improvements to an older PDF. Older conversations retain their original text-only citations.

## Search behavior

1. Filter to the authenticated owner, ready documents and the optional selected PDF. Retrieve up to 24 results each from cosine and Postgres English full-text search. If the approximate vector index underfills the owner-filtered result, rerun an exact search within that scope.
2. Merge by chunk ID using reciprocal rank fusion. Each ranking contributes 1 / (60 + rank). Keep 12 candidates.
3. Select a contiguous passage of up to three adjacent sentences (820 characters maximum) using query terms and their rarity among candidates. The selector accounts for simple English plurals and OCR line breaks. Table rows stay separate. Run BGE on those passages. Combine the new similarity with chunk similarity, coverage, phrase and rank evidence. Require numeric and code matches. Keep up to five distinct pages.
4. Apply MIN_SIMILARITY and MIN_RELEVANCE together with stricter checks on partial matches. Weak queries return “I could not find that in the document.” without calling the answer model. Additional English wording checks reject some missing price and laboratory attributes. These are heuristics. Related text can still fail to answer a question, and relevant paraphrases can be missed.
5. Chat streams complete lines after checking that each line cites at least one supplied source and contains no unknown citation numbers. If no line qualifies, chat returns the missing-evidence response in the requested language. This can delay the first visible text, especially for single-paragraph answers. Valid labels alone do not establish factual support. Each citation stores the document, chunk, page and exact substring offset. Page rendering rechecks ownership and fetches annotation text from the indexed chunk.

## PDF processing

The isolated parser uses PyMuPDF for ruled tables and repeats the column names on each row. Borderless layouts and image-only tables can lose their structure. On image-heavy pages with little native text, the bundled [Tesseract English data](https://github.com/tesseract-ocr/tessdata_fast/tree/4.1.0) enables local OCR. It does not send page images to a third-party OCR API. The parser also checks for a large image-only body under a digital header on pages with up to 480 native characters. Scans are capped at four million OCR pixels and checkpointed after each OCR page. Handwriting and mixed languages are less reliable.

The web viewer renders the original page on demand, supports adjacent pages, zoom and return to the citation. Streamlit offers the cited page in the source expander. Matched text or table rows are highlighted. When a quote occurs more than once, matches only part of a word or alignment fails, the snippet remains available with a warning. The saved page is a fresh flattened PDF without embedded actions or scripts.

## Checks

Run the backend pytest suite as described in [Phase A](PHASE_A.md), with TEST_PHASE_A and TEST_NEON enabled only on an isolated database. Run with local embeddings and the default mock answer model to exercise the real database, ranking, scan, table, owner and rendering paths. Keep TEST_MODEL unset for deterministic citation numbers. The existing evaluate.py remains a vector-only smoke test.

For a manual check, upload a ruled table and an English scan. Ask for a number from each in library chat and verify that the citation opens the right document and page. Then ask about an unrelated reference number. Expect the missing-evidence response without citations.
