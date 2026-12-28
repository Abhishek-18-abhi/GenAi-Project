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
| GET, PATCH, POST | /notifications, /notifications/{id}/read, /notifications/read-all | List the latest 50 notices, mark one as read or mark all as read for the signed-in user. Indexing success or failure, pending workspace invitations and plan activation, scheduled cancellation or termination generate notices without filenames or workspace names. |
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
| GET, POST | /intelligence/formats, /intelligence/import-format, /intelligence/import-url | Multi-format ingestion (DOCX, PPTX, TXT, MD, CSV, XLSX, PNG/JPG OCR with multipart `ocr_language` from `ocr_languages`, default `eng`) and public HTTPS webpage import on port 443. Identical active imports return the existing ID with `duplicate=true`. Audio transcription is disabled |
| GET | /intelligence/pages/{did}/{page} | Owner-only page text (`content`, `page_number`, `source_format`, `page_count`) for a ready document outside Trash |
| POST | /intelligence/reindex/{did} | Repair a ready non-PDF import with no chunks when the Library reports `needs_index`. Does not count as a new upload |
| POST | /intelligence/entities, /intelligence/compare-matrix, /intelligence/version-diff, /intelligence/conflicts, /intelligence/cross-summary | Entities/equations, 2–5 doc comparison matrix, line diff, contradictions/agreements, and cross-document summary |
| GET | /intelligence/prompts/{document_id}, /intelligence/evaluation | Document-specific suggested prompts and Evaluation Dashboard (historical baselines, 48-question pipeline comparison, personal seven-day feedback by message date in UTC, per-model feedback and latency, p50/p95, library resources and admin-only process cache totals) |
| PATCH, POST, GET, DELETE | /workspaces/{id}/settings, /members/{mid}/role, /documents/{did}/approval, /transfer, /comments, /activity | Workspace branding/department, roles (`admin`/`editor`/`viewer`), approval workflow, ownership transfer (`TRANSFER`), comments/mentions & activity |
| GET, PATCH | /admin/analytics, /admin/users/{id}/status, /admin/users/{id}/pro-temp | Platform analytics (simulated/complimentary/paid separated), suspend/reactivate, temporary Pro grant (`days` 1–365) |
| GET, POST, PATCH | /tickets, /admin/tickets, /admin/tickets/{id}, /platform/banner, /admin/platform/settings, /admin/subscription-matrix | Support tickets, announcements, maintenance mode, feature flags, upload limit override (`1–100 MB`), and proposed Free/Pro/Business matrix (`proposal_only`) |
| POST | /tools | Extract fields, make study cards or compare two ready PDFs |
| POST | /summaries/{id} | Send `mode` as short, detailed, bullets, sections, executive or beginner. Optional `regenerate: true` bypasses cache and uses the normal daily allowance. A failed attempt preserves the previous result. |
| GET | /usage | Current limits, reservations and up to six months of usage |
| GET | /admin/overview | Administrator only. Current account, plan and open request totals. Growth, recent registrations and last-seen activity use inclusive UTC dates. Pass `days` (default 30) or both `start` and `end` (YYYY-MM-DD), spanning 1–366 days |
| GET | /admin, /admin/costs, /admin/health | Admin totals, current UTC month estimates by account, global monthly budget caps, and protected database/runtime health details |
| GET | /admin/audit | Admin-only paginated append-only audit log of complimentary Pro grants and revocations (`public.audit_logs`, migration `017`) |
| GET | /admin/users | Admin-only searchable, paginated profile directory. Use `details=true` for plan, verification, suspension, current UTC month usage and stored bytes. Filters include `plan`, `status`, `verified`, `registered_from` and `registered_to` |
| POST | /admin/users/{id}/revoke-sessions, /admin/users/{id}/password-reset | Revoke sessions or request a password reset for another non-admin user. No request body |
| PATCH | /admin/users/{id}/pro | Admin-only grant or revoke complimentary Pro access without payment; accepts optional `reason` (max 240 chars) written atomically to `public.audit_logs` |
| POST | /contact | Submit a private Team inquiry with optional `organization`, required `team_size` and `message`. Uses the signed-in account reply address. |
| GET | /admin/inquiries | Admin-only private inquiry inbox (supports `status=open\|handled\|all`, returns `open_count`) |
| PATCH | /admin/inquiries/{id} | Admin-only update of `handled` |
| GET | /billing/receipts | Personal receipts for captured payments |
| GET, DELETE, POST | /auth/sessions, /auth/sessions/{id}, /auth/sessions/revoke-all | List active devices, revoke one session (404 foreign/missing), or sign out all devices (`keep_current`) |
| GET | /auth/security-events, /auth/security-status | Recent security activity log (limit 1–100) and honest managed-provider MFA status/guidance |
| GET, PATCH | /account/export, /account/privacy | Personal JSON export (excludes hashes/tokens) and settings. PATCH accepts `privacy_prefs` (nested booleans) and `retention_days` (null/0 off or 7–3650 days before inactive files move to Trash on library load) |
| GET | /status, /admin/monitoring | Public privacy-safe service status and admin-only operational metrics (no emails/doc text) |
| POST | /auth/delete-account | Confirm password and type DELETE to erase the signed-in account |
| POST | /billing/checkout, /billing/cancel, /billing/webhook | Subscription lifecycle |

Navigation and theme controls are client-side. The web menu drawer and separate chat history drawer use the same API routes as desktop navigation. Streamlit uses its native expanded sidebar for Read, Organize and Account. Profile is available to signed-in users. Administrators switch between reader and business views. The API checks administrator permissions independently of the selected view.

The admin interface labels the inquiry inbox **Team Plan Inquiries** with a live open-inquiry badge count and **Open / Handled / All** status filters. Customer-facing checkout uses **Business** (`₹20,000 / month`, internal DB key `Team`), **Contact our team**, and **Request Business plan access**. Both clients offer a **Mask emails** toggle for display and spreadsheet-safe CSV exports only (not full anonymization; original database records are preserved). Complimentary Pro controls do not modify paid subscriptions. Team inquiries remain until account deletion. Submission sends no automatic email and starts no payment. Avoid sensitive information in messages.

## Admin Roles Matrix & Phase 1–4 Endpoints

Platform administrators carry an `admin_role` in `public.users` (`role='admin'`). Roles are strictly ranked: `viewer` (1) < `support` (2) < `admin` (3) < `owner` (4). Every admin request enforces a 30-minute idle timeout (`sessions.last_used_at`). Actions marked **step-up** require recent re-authentication via `POST /admin/step-up` within the last 10 minutes.

| Capability | `viewer` | `support` | `admin` | `owner` |
| --- | :---: | :---: | :---: | :---: |
| Dashboard KPIs, metadata search, user detail, masked bulk CSV export, published plans, plan history, subscriptions overview | ✓ | ✓ | ✓ | ✓ |
| Confirm own password for sensitive actions | ✓ | ✓ | ✓ | ✓ |
| Admin notification counts, user internal notes, inquiry templates, inquiry/ticket workflows, list canned responses | — | ✓ | ✓ | ✓ |
| Audited email reveal and unmasked bulk CSV export (step-up), bulk temp-Pro (step-up), inquiry approve-grant Business (step-up) | — | — | ✓ | ✓ |
| Plan draft & impact preview, subscription extend/revoke (step-up), canned responses CRUD, announcements v2 CRUD/archive | — | — | ✓ | ✓ |
| Plan publish (step-up + typed `PUBLISH <PLAN>`), plan rollback (step-up), list admin team, update admin role (step-up), list & revoke active admin sessions (step-up for revoke) | — | — | — | ✓ |

### Phase 1–4 Admin Routes

| Router | Method | Path | Min Role / Auth | Purpose |
| --- | --- | --- | --- | --- |
| `admin_rbac` | GET | `/admin/team` | `owner` | List platform admins (masked emails) |
| `admin_rbac` | GET | `/admin/team/sessions` | `owner` | List active sessions across platform admin accounts (masked emails, no tokens/hashes) |
| `admin_rbac` | DELETE | `/admin/team/sessions/{sid}` | `owner` + step-up | Revoke an active platform admin session (404 if missing or non-admin) |
| `admin_rbac` | PATCH | `/admin/team/{uid}/role` | `owner` + step-up | Update admin role; revokes target sessions on change; blocks self/last-owner demotion |
| `admin_rbac` | POST | `/admin/step-up` | `viewer` | Re-authenticate session (10-min TTL) with the administrator password |
| `admin_rbac` | GET | `/admin/search?q=` | `viewer` | Metadata-only search across users, tickets, and inquiries (zero doc/chat text) |
| `admin_rbac` | GET | `/admin/notifications` | `support` | Open/new ticket and open inquiry counts for the admin bell |
| `admin_phase2` | GET | `/admin/dashboard/kpis` | `viewer` | Aggregate KPIs, period deltas, `needs_attention` summary (tickets >24h, grants expiring in 7d, suspended accounts, unassigned inquiries), time-series, and honest `billing_enabled` status |
| `admin_phase2` | GET | `/admin/users/{uid}/detail` | `viewer` | Metadata-only user detail (masked email, usage, grants, tickets, inquiries, audit, notes) |
| `admin_phase2` | POST | `/admin/users/{uid}/notes` | `support` | Add internal admin-only note (`public.admin_user_notes`) |
| `admin_phase2` | POST | `/admin/users/{uid}/reveal-email` | `admin` + step-up | Audited reveal of unmasked user email |
| `admin_phase2` | POST | `/admin/users/bulk/export` | `viewer` | Formula-safe CSV export of up to 200 selected users |
| `admin_phase2` | POST | `/admin/users/bulk/temp-pro` | `admin` + step-up | Grant temporary Pro (`days` 1–365) to up to 50 non-admin users |
| `admin_plans_v2` | GET | `/admin/plans/published` | `viewer` | Published plan configs (`enforced: true`), drafts, and versions |
| `admin_plans_v2` | PUT | `/admin/plans/{plan}/draft` | `admin` | Validate and save a plan draft (`public.plan_drafts`) |
| `admin_plans_v2` | POST | `/admin/plans/{plan}/preview` | `admin` | Compute user-impact preview for a draft or proposed config |
| `admin_plans_v2` | POST | `/admin/plans/{plan}/publish` | `owner` + step-up | Publish draft as a new immutable version (`confirm: "PUBLISH <PLAN>"`) |
| `admin_plans_v2` | GET | `/admin/plans/{plan}/history` | `viewer` | List versioned publication history for a plan |
| `admin_plans_v2` | POST | `/admin/plans/{plan}/rollback/{version}` | `owner` + step-up | Restore an earlier version as a new published version |
| `admin_plans_v2` | GET | `/admin/subscriptions/overview` | `viewer` | Plan counts, active complimentary grants, 14-day expirations, history, and `"Billing not enabled"` / `"Billing enabled"` status |
| `admin_plans_v2` | POST | `/admin/subscriptions/{uid}/extend`, `/admin/subscriptions/{uid}/revoke` | `admin` + step-up | Extend or revoke a non-admin complimentary grant |
| `admin_phase4` | GET | `/admin/inquiries/templates` | `support` | Built-in inquiry reply templates |
| `admin_phase4` | PATCH | `/admin/inquiries/{iid}/workflow` | `support` | Transition workflow status, assign, add internal note, apply template, or set SLA |
| `admin_phase4` | POST | `/admin/inquiries/{iid}/approve-grant` | `admin` + step-up | Convert inquiry and grant Business access (`seats`, `days`) |
| `admin_phase4` | PATCH | `/admin/tickets/{tid}/workflow` | `support` | Transition ticket status (incl. reopen), assign, priority, internal note, public reply, SLA |
| `admin_phase4` | GET | `/admin/canned-responses` | `support` | List canned responses (optional `category` filter) |
| `admin_phase4` | POST, PATCH, DELETE | `/admin/canned-responses`, `/{cid}` | `admin` | Create, update, or delete canned responses |
| `admin_phase4` | GET, POST, PATCH | `/admin/announcements/v2`, `/{aid}` | `admin` | List, create, or update scheduled/targeted announcements |
| `admin_phase4` | POST | `/admin/announcements/v2/{aid}/archive` | `admin` | Archive an announcement |
| `admin_phase4` | GET, POST | `/announcements/active`, `/announcements/{aid}/dismiss` | Any authenticated user | List matching active announcements or dismiss one for the signed-in user |

## Study Center

Use ready documents owned by the signed-in learner. For `POST /study/generate`, `kind: "revision"` includes page-linked `important_questions` and a `priority_basis`. The syllabus mapper accepts 1–10 reference IDs and rejects the syllabus itself. Best-page keyword overlap of at least 75% counts as covered, 20% to under 75% as partial and less than 20% as missing. Past-paper analysis accepts 1–10 IDs, ignores duplicates and checks up to 150 detected questions per paper. Check `truncated` before interpreting frequency. Past results cannot predict future questions.

### Take an exam

1. Send `document_id` to `POST /study/exams/generate`. Choose `mode` (`mcq`, `short`, `descriptive`, `viva` or `mock`), `difficulty` (`easy`, `medium` or `hard`) and `count` (1–30). Defaults are 10 medium MCQs. Limited evidence can yield fewer questions or HTTP 422 if none are available.
2. Keep the returned `exam_id`. The server stores the answer key and starts the clock at generation. Set `time_limit_minutes` to 1–240 or omit it for a 24-hour session. A 30-second submission grace period applies. Generating another exam clears expired sessions and keeps at most ten per learner, including the newest.
3. Send `exam_id` and `answers` to `POST /study/exams/submit` once. Map question IDs to strings of up to 5,000 characters each. For MCQs send the selected choice text. Omitted answers earn zero. Unknown question IDs return 422, expired sessions return 410, and unavailable, cleared or already submitted sessions return 404. The server measures duration and caps it at the time limit.

Each question is worth one point. MCQs ignore case and surrounding whitespace. Written responses earn proportional credit up to full credit at 55% of distinct reference keywords. Scores of at least 0.60 count as correct. References without keywords require exact text. This self-check cannot evaluate reasoning or detect contradictions. Review each result’s `rubric`, `explanation`, `evidence` and `page_number`. `GET /study/exams/attempts` lists the latest 50 summaries.

### Plan and review

Set `daily_goal_minutes` (10–600, default 45) and an optional `exam_date` on a plan. The schedule excludes completed topics and ends after the exam date. Goals and reminders appear in the app. Card reviews, exam submissions and newly completed topics advance the account streak at most once per UTC day, even without a plan for card or exam activity. `GET /study/overview` summarizes weak topics from the latest ten attempts. Only mock exams qualify for Mock Master.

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

### Administrator promotion

`POST /api/v1/admin/team/promote` accepts only `{"email":"new-admin@example.org"}`. The authenticated caller must have the explicit owner role and recent password confirmation. A verified, active ordinary account becomes an administrator. Existing sessions are revoked and the promotion is audited. Ineligible targets return 409. This endpoint never creates credentials or grants ownership.

### Removing administrator access

`POST /api/v1/admin/team/{uid}/revoke-admin` takes no body. Only an explicit owner with recent password confirmation may return an admin, support or viewer account to the user role. Self, owners, regular accounts and missing targets are ineligible. The role change, session revocation and audit entry commit together.
