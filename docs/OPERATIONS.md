# Operating DocuMind

## Availability and alerts

Use the public [service status page](../public/status.html) for a point-in-time check. The API at `GET /api/v1/status` reuses the successful database-backed rate-limit check on that same request. HTTP 503 means the service is unavailable. HTTP 429 means the caller is being throttled. The minimal `GET /health` response alone does not establish database availability.

Use the existing Vercel deployment logs to review errors and latency. Filter structured `http_response` events by route template and status. Divide the count of 5xx responses by the total in the same time window to estimate the server error rate. Match the returned `X-Request-ID` with the logged identifier. The application records time to response headers in milliseconds, excluding the remaining stream. Do not save raw requests, credentials, redirect URLs, or PDF content in tickets.

Inspect the scheduled recovery request daily along with real API traffic. A missed scheduler invocation, sustained 5xx responses, or rising indexing failures warrants [incident triage](INCIDENT-RUNBOOK.md). Alerts are local warning events in the service logs. There is no external pager, paid service, independent uptime probe, or guaranteed historical uptime percentage.

| Log event | Meaning and response |
| --- | --- |
| `queue_publish_failed` | A dispatch or recovery notification failed. Check queue configuration. The database job remains eligible for recovery. |
| `index_retry` | A recoverable failure scheduled another attempt. Check for repeated failures across jobs. |
| `index_failed` | A terminal failure was detected. Check extraction and model availability. Explicit cancellation is excluded. |
| `account_storage_pressure` | An upload would use at least 80% of its account allowance. Check the storage trend and upload limits. |
| `ai_budget_pressure` | A reservation would reach 80% of the monthly token or cost allowance. Review spending before increasing any limit. |

Warnings count events, including attempts that might subsequently roll back. They do not contain account IDs. They do not change limits or enable billing.

## Reading the private report

Use `GET /api/v1/admin/monitoring` only with a current platform administrator session. Keep it out of the business dashboard. A successful report is a point-in-time query of the database. It returns aggregate counts and storage through the existing restricted reporting function. Queue numbers are non-deleted document states, including in-progress and failed documents. Monthly AI totals include reservations and retained usage for erased accounts. The latency distribution covers recorded assistant replies for the last 30 days.

The active sessions, security events and 24-hour failed job details refer only to the calling administrator. The instance counters and uptime reset on process restart and differ between serverless instances. The latency sample holds the last 256 responses on one instance. Use deployment logs for cross-instance trends. Limit manual report refreshes because the database computes platform aggregates on demand.

## Capacity and recovery checks

The application pool allows five persistent connections and three overflow connections per instance. Checkout waits up to three seconds for a pool slot. A new physical connection has its own timeout. A slow failed checkout ends retries, and only initial checkout and tenant setup are retried. Requests that already executed business writes are never replayed automatically. Investigate sustained connection pressure before increasing concurrency.

Library recovery selects up to four due jobs using row locks and parallel notifications. The partial due-job index covers pending and processing jobs. The existing scheduler also recovers due jobs. Each worker validates its lease before saving progress. Check backlog and model memory before raising the queue's concurrency of two. The existing embedding provider loads lazily and serializes inference to limit cold-start memory peaks. No tenant responses or authorization decisions are cached by the telemetry layer.

Run the following from `backend` for a bounded local smoke test.

```sh
python -m pytest tests/test_operations.py -q -s
```

The test sends 64 in-process status requests across eight workers, with mocked database and rate-limit dependencies. It checks response isolation, measures p50 and p95 and verifies that query text stays out of application telemetry. It does not measure real PDF processing, internet latency or production capacity.
