# HTTP API

All routes below use the `/api/v1` prefix. Signup, email verification, login, refresh and signed service callbacks omit the bearer access token. `GET /health` checks database access and returns the migration number.

| Method | Path | Purpose |
|---|---|---|
| POST | /auth/signup, /auth/send-code, /auth/verify-email, /auth/login, /auth/refresh, /auth/logout | Session lifecycle |
| GET | /auth/me | Protected profile |
| GET, POST | /documents | Search via q or upload multipart file |
| PATCH, DELETE | /documents/{id} | Rename or remove and cascade |
| GET, POST | /chat | List conversations or stream an answer |
| GET | /chat/{id} | Ordered history and citations |
| GET | /documents/{id}/pages/{number} | Owner-only rendered PDF page. Optional chunk_id, offset, length and format=image or pdf |
| POST | /documents/uploads | Reserve a multipart upload and receive its ticket |
| POST | /documents/uploads/{id}/{offset}, /documents/uploads/{id} | Append an ordered part or finalize the upload |
| DELETE | /documents/uploads/{id} | Abandon a staged upload |
| POST | /documents/{id}/resume, /documents/{id}/cancel, /documents/{id}/retry | Recover, stop or restart indexing |
| POST | /tools | Extract fields, make study cards or compare two ready PDFs |
| POST | /summaries/{id} | short, detailed, bullets, sections, executive or beginner |
| GET | /usage | Current limits, reservations and up to six months of usage |
| GET | /admin, /admin/costs | Admin totals and current UTC month estimates by account |
| GET | /billing/receipts | Personal receipts for captured payments |
| POST | /auth/delete-account | Confirm password and type DELETE to erase the signed-in account |
| POST | /billing/checkout, /billing/cancel, /billing/webhook | Subscription lifecycle |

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

## Developer keys

Use Profile in the web client or `POST /keys` with a normal user session and JSON such as `{"name":"Reports","scope":"metadata","days":30}`. Valid lifetimes are 7, 30 or 90 days. Up to ten keys are retained per account including expired keys. Save the secret once in a private server environment. `GET /keys` returns usage metadata. Revoke with `DELETE /keys/{id}`.

Pass the secret only in `X-API-Key` to the following GET endpoints. These routes share 30 calls per minute per account. No key authorizes interactive sessions, AI calls, file writes, shared documents or account changes.

- `/api/v1/developer/documents?offset=0` lists the owner's ready PDFs, 50 per page. Both scopes can list metadata.
- `/api/v1/developer/documents/{id}/pages/{number}` returns extracted text for one page with `pages` scope.

## Tool requests

Send `action` and `document_id` to `POST /api/v1/tools`. Use `extract` for rows and spreadsheet-safe CSV, `study` for cards and quiz choices, or `compare` with a distinct `other_id`. Set `fields_only` to `true` to skip free-text passages before the row limit for any of the three actions. The default is `false`. Check `partial` before treating results as complete.

Study cards return `evidence` and `page` for review. Changed fields include `removed` and `added` rows alongside the original `left` and `right` lists. Each repeated occurrence cancels one identical value on the other side. Comparison is directional, with `document_id` on the left.

Receipts and account costs use offset pagination with `more` indicating another page. Increase `offset` by 20 for receipts and 50 for costs.

[Backend routes](../backend/app/api/v1/) · [Request schemas](../backend/app/schemas/requests.py) · [Deployment](../DEPLOYMENT.md)
