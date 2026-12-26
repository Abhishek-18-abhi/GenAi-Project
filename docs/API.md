# HTTP API

All routes below use the `/api/v1` prefix. Signup, email verification, login, refresh and signed service callbacks omit the bearer access token. Public `GET /health` returns only `{"status":"ok"}`. Authenticated administrators can read database and migration details at `GET /api/v1/admin/health`; it also warns when the runtime database role is unsafe.

| Method | Path | Purpose |
|---|---|---|
| POST | /auth/signup, /auth/send-code, /auth/verify-email, /auth/login, /auth/refresh, /auth/logout | Session lifecycle |
| POST | /auth/forgot-password, /auth/reset-password | Request a managed email reset code or reset the password. Successful reset revokes existing app sessions. |
| GET | /auth/me | Protected profile |
| GET | /auth/google | Google sign-in availability |
| POST | /auth/google/start, /auth/google/finish | Start and complete browser sign-in |
| GET | /dashboard | Personalized greeting, stats, usage bars, continue reading, favorites, recent docs & conversations |
| GET | /search?q= | Global search across documents, conversations, folders and notes/bookmarks |
| GET, POST, PATCH, DELETE | /folders, /folders/{id} | Document and chat folders/subfolders (owner-scoped, `FORCE RLS`) |
| GET, POST, DELETE | /annotations, /annotations/{id} | Personal PDF page notes, bookmarks and saved passages |
| GET, PATCH, POST | /notifications, /notifications/{id}/read, /notifications/read-all | Indexing, invitation, plan and system notifications |
| GET, PATCH, POST | /documents, /documents/{id}, /documents/bulk | Search/filter/sort (`q`, `folder_id`, `tag`, `category`, `favorites`, `recent`, `trashed`, `sort`), upload (with `duplicate_of` check), tags/folder/favorite/page updates, and bulk actions |
| POST | /documents/{id}/open, /documents/{id}/trash, /documents/{id}/restore | Record reading position, move to 30-day Trash, or restore |
| GET | /documents/{id}/search?q= | In-document page search over indexed page text |
| PATCH, DELETE | /documents/{id} | Update metadata/rename or permanently remove and cascade (including vectors, blobs & annotations) |
| GET, POST | /chat | List conversations (pinned first) or stream an answer (emits `message_id`, `latency_ms`) |
| GET, PATCH, DELETE | /chat/{id} | Read history (incl. `is_saved`, `feedback`, `latency_ms`), update `title`/`folder_id`/`is_pinned`, or delete |
| GET, PATCH | /messages/saved, /messages/{id} | List saved assistant answers or toggle `is_saved` / `feedback` (`up` \| `down` \| `null`) |
| PATCH, POST, DELETE | /profile, /profile/avatar | Update display name & preferences JSONB, upload/remove validated PNG/JPEG/WEBP avatar (≤100 KB) |
| GET | /documents/{id}/pages/{number} | Owner-only rendered PDF page. Optional chunk_id, offset, length and format=image or pdf |
| POST | /documents/uploads | Reserve a multipart upload and receive its ticket |
| POST | /documents/uploads/{id}/{offset}, /documents/uploads/{id} | Append an ordered part or finalize the upload |
| DELETE | /documents/uploads/{id} | Abandon a staged upload |
| POST | /documents/{id}/resume, /documents/{id}/cancel, /documents/{id}/retry | Recover, stop or restart indexing |
| GET | /study/overview | Study Center summary: due flashcards, avg exam score, weak topics, streak, achievements and saved materials |
| POST, GET, DELETE | /study/generate, /study/materials, /study/materials/{id} | Extractive notes, concepts, definitions, formulas, mind map, revision, beginner/advanced guides and 2/5/8/10-mark outlines |
| POST | /study/syllabus-map, /study/pyq-analyze | Syllabus coverage (`covered`/`partial`/`missing`) and past-paper topic frequency (with non-guarantee disclaimer) |
| POST, GET | /study/exams/generate, /study/exams/submit, /study/exams/attempts | Mock exams, MCQs, short/descriptive/viva prompts, objective + keyword rubric scoring and history |
| POST, GET | /study/flashcards/generate, /study/flashcards, /study/flashcards/{id}/review | SM-2 spaced-repetition flashcards (`?due_only=true`, rating `1–5`) |
| GET, POST, PATCH, DELETE | /study/plans, /study/plans/{id} | Exam-date study planner, daily goals, `completed_topics` and streak tracking |
| GET, POST | /intelligence/formats, /intelligence/import-format, /intelligence/import-url | Multi-format ingestion (DOCX, PPTX, TXT, MD, CSV, XLSX, PNG/JPG OCR) and SSRF-safe HTTPS webpage import (audio transcription disabled) |
| POST | /intelligence/entities, /intelligence/compare-matrix, /intelligence/version-diff, /intelligence/conflicts, /intelligence/cross-summary | Entities/equations, 2–5 doc comparison matrix, line diff, contradictions/agreements, and cross-document summary |
| GET | /intelligence/prompts/{document_id}, /intelligence/evaluation | Document-specific suggested prompts and Evaluation Dashboard (historical baselines, feedback trends, latency p50/p95, cache stats) |
| PATCH, POST, GET, DELETE | /workspaces/{id}/settings, /members/{mid}/role, /documents/{did}/approval, /transfer, /comments, /activity | Workspace branding/department, roles (`admin`/`editor`/`viewer`), approval workflow, ownership transfer (`TRANSFER`), comments/mentions & activity |
| GET, PATCH | /admin/analytics, /admin/users/{id}/status, /admin/users/{id}/pro-temp | Platform analytics (simulated/complimentary/paid separated), suspend/reactivate, temporary Pro grant (`days` 1–365) |
| GET, POST, PATCH | /tickets, /admin/tickets, /admin/tickets/{id}, /platform/banner, /admin/platform/settings, /admin/subscription-matrix | Support tickets, announcements, maintenance mode, feature flags, upload limit override (`1–100 MB`), and proposed Free/Pro/Business matrix (`proposal_only`) |
| POST | /tools | Extract fields, make study cards or compare two ready PDFs |
| POST | /summaries/{id} | Send `mode` as short, detailed, bullets, sections, executive or beginner. Optional `regenerate: true` bypasses cache and uses the normal daily allowance. A failed attempt preserves the previous result. |
| GET | /usage | Current limits, reservations and up to six months of usage |
| GET | /admin, /admin/costs, /admin/health | Admin totals, current UTC month estimates by account, global monthly budget caps, and protected database/runtime health details |
| GET | /admin/audit | Admin-only paginated append-only audit log of complimentary Pro grants and revocations (`public.audit_logs`, migration `017`) |
| GET | /admin/users | Admin-only searchable, paginated profile directory |
| PATCH | /admin/users/{id}/pro | Admin-only grant or revoke complimentary Pro access without payment; accepts optional `reason` (max 240 chars) written atomically to `public.audit_logs` |
| POST | /contact | Submit a private Team inquiry with optional `organization`, required `team_size` and `message`. Uses the signed-in account reply address. |
| GET | /admin/inquiries | Admin-only private inquiry inbox (supports `status=open\|handled\|all`, returns `open_count`) |
| PATCH | /admin/inquiries/{id} | Admin-only update of `handled` |
| GET | /billing/receipts | Personal receipts for captured payments |
| GET, DELETE, POST | /auth/sessions, /auth/sessions/{id}, /auth/sessions/revoke-all | List active devices, revoke one session (404 foreign/missing), or sign out all devices (`keep_current`) |
| GET | /auth/security-events, /auth/security-status | Recent security activity log (limit 1–100) and honest managed-provider MFA status/guidance |
| GET, PATCH | /account/export, /account/privacy | GDPR-style JSON personal data export (excludes hashes/tokens) and retention (`null`/`0`/`7–3650` days) & privacy preferences |
| GET | /status, /admin/monitoring | Public privacy-safe service status and admin-only operational metrics (no emails/doc text) |
| POST | /auth/delete-account | Confirm password and type DELETE to erase the signed-in account |
| POST | /billing/checkout, /billing/cancel, /billing/webhook | Subscription lifecycle |

Navigation and theme controls are client-side. The web menu drawer and separate chat history drawer use the same API routes as desktop navigation. Streamlit uses its native expanded sidebar for Read, Organize and Account. Profile is available to signed-in users and Admin is shown to administrators.

The admin interface labels the inquiry inbox **Team Plan Inquiries** with a live open-inquiry badge count and **Open / Handled / All** status filters. Customer-facing checkout uses **Business** (`₹20,000 / month`, internal DB key `Team`), **Contact our team**, and **Request Business plan access**. Both clients offer a **Mask emails** toggle for display and spreadsheet-safe CSV exports only (not full anonymization; original database records are preserved). Complimentary Pro controls do not modify paid subscriptions. Team inquiries remain until account deletion. Submission sends no automatic email and starts no payment. Avoid sensitive information in messages.

## Read a streamed answer

Send `POST /api/v1/chat` with a bearer access token and a JSON body. Omitting `document_id` searches the signed-in user's ready documents. Supply a document UUID to narrow the search. Reuse the returned `conversation_id` only with the same source.

```json
{
  "question": "Where is the after-hours return box?",
  "language": "English",
  "beginner": false
}
```

Read one JSON object per line. Keep the conversation ID, append each `delta` and render `citations` and `followups` when they arrive. Handle an `error` event even after HTTP 200. Treat passages and generated text as untrusted plain text. Match a bracketed number only to a citation returned by the server.

When a cited hosted answer includes `translate_from: "en"`, keep the original text and translate only the prose on supported devices. Preserve source numbers as clickable links. Missing-evidence messages are already localized. The language menu supports English, Hindi, Gujarati, Marathi, Tamil, Bengali, Telugu, Kannada, Spanish, French, German and Portuguese. Provider and device capabilities vary.

## Shared workspaces

Use the normal user session for these routes under `/api/v1`. Create a workspace with `POST /workspaces` and a JSON `name`. List owned spaces and invitations with `GET /workspaces`. The owner can invite up to 20 existing users with `POST /workspaces/{id}/members` and an `email`. Invitations are in-app only. A reader accepts with `POST /workspaces/{id}/accept`. The reader or owner can remove membership with `DELETE /workspaces/{id}/members/{user_id}`.

Owners share or unshare ready files using POST or DELETE on `/workspaces/{id}/documents/{document_id}`. Read the list via `GET /workspaces/{id}` and extracted text via `GET /workspaces/{id}/documents/{document_id}/pages/{number}`. Page numbering starts at one. Owners can delete a workspace without deleting source files. Limits are ten owned workspaces and 100 shared documents per workspace.

## Cross-language search

In Chat, open **Search English PDFs in another language**. In Streamlit, open **Answer preferences**. Choose the question language separately from the desired answer language. Leave question language at its default for same-language search. Retrieval still uses the English BGE index.

For example, send this request to `POST /api/v1/chat` with [the sample handbook](handbook.pdf) in the library.

```json
{
  "question": "¿Dónde está el buzón de devoluciones fuera de horario?",
  "question_language": "Spanish",
  "language": "Spanish"
}
```

- `question_language` defaults to `Original`. To search English documents, use one of the non-English languages listed above. Chat history retains the original question.
- An optional `search_translation` supplies the English search phrase. Preserve numbers and codes like LM-470. The browser first uses an existing device language pack if available and no manual translation was supplied.
- With no supplied translation, a generative provider translates just the question. This consumes the normal token budget. The hosted quote-only model needs a browser or manual translation. HTTP 422 means the translation was unavailable or invalid.
- The local CPU model can show a translation of the highest-ranked excerpt with its original wording. Check the source for precise meaning. A translation with altered numbers or unexpected citation labels falls back to the original. Unsupported questions still use the relevance threshold. Translations can miss a synonym or name, and questions that depend on a previous turn can lose context across languages.

## Long summaries

The local CPU providers group screened facts by page and section, then choose representative passages across the document. This applies to `sections` at any length and to `short`, `detailed` and `bullets` above 20 pages or 12,000 extracted characters. The limits are four, 24 and ten passages respectively. These are extractive summaries. Other providers retain recursive generated summaries.

Use explicit headings such as `Chapter IV`, `Section 2` or `3.1 Findings`. With no recognized headings, section summaries group by page for short PDFs and by five-page ranges for longer ones. Very large results show a partial-summary notice at the 60,000-character output boundary. Dense documents of 20 pages or fewer may still show an older cached result until you select Regenerate. Regeneration counts against the daily allowance.

## Tool requests

Send `action` and `document_id` to `POST /api/v1/tools`. Use `extract` for rows and spreadsheet-safe CSV, `study` for cards and quiz choices, or `compare` with a distinct `other_id`. Set `fields_only` to `true` to skip free-text passages before the row limit for any of the three actions. The default is `false`. Check `partial` before treating results as complete.

Study cards return `evidence` and `page` for review. Changed fields include `removed` and `added` rows alongside the original `left` and `right` lists. Each repeated occurrence cancels one identical value on the other side. Comparison is directional, with `document_id` on the left.

Receipts and account costs use offset pagination with `more` indicating another page. Increase `offset` by 20 for receipts and 50 for costs.

[Backend routes](../backend/app/api/v1/) · [Request schemas](../backend/app/schemas/requests.py) · [Deployment](../DEPLOYMENT.md)
