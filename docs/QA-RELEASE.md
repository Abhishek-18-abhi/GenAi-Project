# DocuMind AI · QA release notes

This local update starts from `157b41a` on `codex/qa-fixes`. It keeps the Streamlit course client, static web demo and FastAPI backend. Database revision `011` remains current. No new migrations, trained weights or production configuration changes are included.

## Before and after

| Area | Before | Current behavior | Verification |
| --- | --- | --- | --- |
| Navigation | A delayed library request could replace Admin. | Discard stale responses when the view changes. | Chrome regression with delayed responses |
| Chat history | Removing one chat required deleting the source PDF. | Confirm deletion of an owned conversation. Its messages cascade and the PDF remains. | Owner and second-user API tests, both clients |
| Follow-ups | Pronouns lost the subject. Suggested prompts were generic. | Use recent user context during retrieval and suggest questions based on screened subjects or fields. Only retrieved passages supply citations. | Context, field-label and live local chat checks |
| Language | A Hindi place question missed an English name. The language picker controlled output only. | Add Hindi location matching and separate optional English search translation. Preserve the original question and meter model translation. | Hindi location cases, French to English, Spanish answer and Spanish missing evidence |
| Summary refresh | A refresh could reuse the cached value. | Explicit regeneration bypasses the read cache. Failed attempts leave the previous result available. | API, Streamlit and Chrome regression |
| Accuracy | Executive output reversed a renewal condition. Beginner output dropped a loan period. | Local guide modes select screened, page-linked excerpts. | Handbook conditions and values checked |
| Long PDFs | Local decoding repeated for every chunk and could drop headings. | Local extractive map-reduce preserves page numbers, recognizes numbered headings and limits output. Other providers retain recursive generation. | All 100 test headings retained. Four modes covered the first and last pages. |
| Display and export | Detailed summaries exposed raw Markdown. The QA runner used screen CSS for its second PDF. | Render headings and emphasis with safe DOM text. Preserve raw Markdown and set print media separately for every PDF. | Separate Chrome replay confirmed both fixes after the recording. |
| Maintenance | Duplicate dependencies, legacy writes and repeated styles and notices. | Consolidate requirements, remove unused writes and merge repeated UI behavior. | [Removal rationale](QA-FIXES.md#cleanup-and-compatibility), tests and Compose configuration |
| Reproducibility | Checks and recordings were split across runs. | A launcher provisions a disposable branch and records one continuous browser journey with a report and downloads. | [Run instructions](../qa/README.md) |

## Commit-style change summary

These entries describe the working tree by purpose. They are not published commits.

- `fix(chat)` — update the chat endpoint, request schema, retrieval pipeline and Hindi helper for owner-scoped deletion, context, suggestions and translated search. The budget wrapper carries provider capabilities. The local adapter preserves complete excerpts across soft line breaks.
- `feat(summaries)` — update the summary endpoint, request schema, summarizer and new `digest.py` for regeneration, cache versions, screened guides and bounded long-document excerpts. Existing cached data stays in place. For dense PDFs of 20 pages or fewer, regenerate if an older result is shown.
- `fix(clients)` — update `public/app.js`, `public/style.css` and Streamlit chat and summary pages for view changes, conversation removal, language preferences, regeneration, formatting, printing and quota feedback.
- `refactor(runtime)` — remove unused disk writes while retaining legacy reads and deletion. Share dependency constraints between root and backend requirements. Update the Docker build context, Dockerfile and Git and Vercel exclusions for dependencies and QA artifacts.
- `test(qa)` — extend backend integration and Streamlit tests. Add `test_qa.py`, `test_features.py`, a Chrome regression script, disposable branch launcher, Playwright journey and portable HTML report generator.
- `docs(release)` — update the README, architecture, real chat screenshot, API guide and environment template. Add the cleanup record, QA setup and this handoff.

## What the tests establish

| Evidence | Outcome | Boundary |
| --- | --- | --- |
| Original audit | 433 entries, 245 passed, 10 failed, 178 partial | Includes overlapping checks and an inventory of individual controls. Partial entries were not all repeated. |
| Isolated backend | 84 passed | Disposable Neon, synthetic accounts and simulated provider exchanges where applicable |
| Final offline checks | 79 backend passed, 5 integration checks skipped, 2 Streamlit passed, 1 Node passed | Same backend test set as the isolated run. Counts are not additive. |
| Browser journey | 41 passed, 1 partial, 0 failed across 42 screens | Public Vercel pages and a signed-in local web app. The partial print capture has a separate successful replay. Streamlit browser coverage was sign-in only. |
| Build checks | Python import and undefined-name checks, JavaScript syntax and Compose configuration passed | Docker services were not started. |

The sample handbook took 18.45 seconds to reach ready. The first visible answer took 38.05 seconds and the saved response took 44.51 seconds. Chrome opened the highlighted passage on page 2. The unrelated question produced no citations. All 12 exported JSON rows matched CSV.

The separate 100-page synthetic PDF took 132.86 seconds with manual resumes. Local summary requests took 2.81 to 3.69 seconds for the four tested modes. These are individual observations with local CPU inference and explicit worker steps. They do not measure production queue latency, cold starts or throughput. Spanish phrasing was awkward. Check the original passage before relying on a translation.

## Actions by deployment goal

| Goal | What remains |
| --- | --- |
| Present the course project | Start [Streamlit](../README.md#python-course-demo) with a verified account for the hosted API. The launcher uses real account quota. Local CPU inference needs no paid model key. |
| Repeat browser QA | Install Playwright, sign in to the Neon CLI and set `QA_NEON_PROJECT` in the shell. Use a project with the required role and database. The launcher creates a temporary branch that expires after three hours. [QA setup](../qa/README.md) |
| Publish this revision | Review and publish the local changes when ready. Check staging with separate credentials, restricted pooled access, revision `011`, managed Auth on the same branch, trusted origins, queue and recovery configuration. Verify email, Google return and an actual queued upload before promoting. [Release guide](../DEPLOYMENT.md#vercel-release) |
| Use a hosted model | Set `LLM_PROVIDER`, a positive price ceiling and provider budget. Gateway uses Vercel OIDC. Direct providers need only their matching server-side key. No paid model was exercised in this cycle. |
| Enable billing | Leave production checkout disabled until staging has Razorpay test credentials, matching plan, price, currency and separate webhook signing secret. Verify captured charge, duplicate handling, cancellation and receipt. Live payment delivery remains unverified. [Billing steps](../DEPLOYMENT.md#models-and-billing) |

Keep passwords, tokens and connection URLs outside screenshots and source control. The [environment template](../.env.example) lists names and defaults. Never run database mutation tests on production.
