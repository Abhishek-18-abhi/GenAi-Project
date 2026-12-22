# QA fixes after 157b41a

## What changed

| Before | Change | How to check |
| --- | --- | --- |
| The local executive summary contradicted a renewal condition. The beginner version omitted the loan period. | Qwen and the hosted local model use screened page excerpts for these two modes. The cache key advances to v3 so stale guides are ignored. | In [handbook.pdf](handbook.pdf), verify eight books, 21 days and the condition about holds against page 1. |
| Retrieval ran before loading prior turns. | Follow-ups with pronouns can use the recent user question from the same account, conversation and source. Only newly retrieved excerpts can be cited. | Ask for the location of a place in a PDF, then ask which state it is in. Check the cited passage. |
| A Hindi location question missed a named English institution. | For Hindi location phrasing, translate common category words, match consonants in candidate names and rerank. For explicit English place statements the local Qwen adapter can suggest a phonetic Hindi label alongside the original place. | Use the [regression cases](../backend/tests/test_qa.py). Try both a matching name and a name absent from the PDF. |
| Deleting a chat required deleting its PDF. | Web and Streamlit offer per-conversation deletion. The owner-scoped API deletes the parent and the existing foreign key cascades to messages. | Cancel once, confirm once, reopen the library and verify other conversations and the PDF remain. |
| Sending `regenerate` returned cached text. | Explicit refresh bypasses the read cache while retaining normal daily limits and duplicate-request checks. Only successful output replaces the cached value. | Generate, reopen, then regenerate. The first and third actions consume an allowance each. Excerpt guides may produce identical text. |
| A late response could replace Admin with Library. | The static client versions page loads and discards stale responses, including the library poll. | The browser script below delays the library response until after Admin opens. |

All PDF text remains untrusted. A location match is a heuristic. Consonant collisions, unsupported Hindi phrases and ambiguous names can yield a miss or an incorrect result. This change covers a narrow location-query case. For questions beyond this heuristic, see the later [cross-language search option](API.md#cross-language-search). The hosted quote model still returns source-language quotations and uses browser translation where supported. Other generation providers retain their own summarization behavior.

## Cleanup and compatibility

| File | Removed or merged | Why this is safe |
| --- | --- | --- |
| `backend/requirements.txt` | Replaced 15 duplicated package constraints with `-r ../requirements.txt`. | The root constraints matched line for line. The local list retains Uvicorn, Alembic and sentence-transformers. NumPy, Hugging Face Hub and tokenizers now come directly from the shared list. Docker copies both files in the same relative layout. |
| `backend/app/services/storage.py` | Removed `Storage.put` and `Disk.put`. | No writer called them. Upload and multipart completion write to `document_blobs`. Older installations still need disk reads and deletion. |
| `public/style.css` | Combined duplicate 760 px and print blocks. | Kept the responsive account and navigation rules. Exempted inline citation labels from the general print button rule. |
| `public/app.js` | Removed a duplicate notice update on quota errors. | The upgrade prompt already calls `notify`. Other errors still call it once. |
| `backend/app/services/summarizer.py` | Both local model variants share one guide formatter. | Reuses the existing screened excerpt path. The later [long-summary implementation](API.md#long-summaries) extends the local excerpt path. Other providers keep recursive generation. |

The old summary cache entries are left intact. There are no destructive schema changes. No database objects were proven unused. Protocol methods, adapters, serverless entry points and the two clients have separate callers or deployment roles.

## Repeat the checks

Use the [development environment](../DEPLOYMENT.md#local-development) with Python 3.12 and Node 24. Run the [offline suite](../README.md#run-and-test) with all live test flags unset. For the database suite follow the [isolated database instructions](../DEPLOYMENT.md#release-checks). Only use a disposable branch. Database tests insert synthetic accounts, exercise deletion, and simulate provider exchanges. Keep credentials outside the repository.

Run the browser regression from the repository root with the virtual environment active.

```powershell
python -m pip install playwright pymupdf
python -m playwright install chromium
python qa/browser_regression.py
```

The browser test uses repository assets and a simulated API on `documind.test`. It checks response ordering, deletion confirmation, cross-language search fields, the citation viewer, chat and summary exports and recovery from a regeneration quota error. Chrome renders the print stylesheet to PDF and the test reads back the exported text. Set `PLAYWRIGHT_CHANNEL=chrome` to run with an installed Chrome browser instead.
