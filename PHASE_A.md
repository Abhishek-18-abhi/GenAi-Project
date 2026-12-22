# Phase A deployment and recovery

> Historical rollout notes. For a new installation or an upgrade to the current release, follow the [deployment guide](DEPLOYMENT.md).

## Release

1. Back up the database and check for old pending or processing documents. Finish old work before switching. From backend run "python -m alembic upgrade 006" with the direct migration connection. Use Python 3.12. The owner needs read access to managed user and credential metadata for dm_session_ok.
2. Deploy with the limited documind_web role, the pooled connection and the existing Neon Auth URL and signing key. Confirm the api/index, api/identity and api/ingest functions. When moving domains, change the canonical origin in api/index.py, api/identity.mjs and api/ingest.mjs together. Keep the callback in the same trusted project.
3. Once the new API is serving, run "python -m alembic upgrade 007". Revision 007 activates transaction-local tenant checks. Confirm /health reports 007 and test with two accounts. Database owners bypass row policies. Keep owner credentials off the web service.
4. For rollback to the old API, drain work and downgrade only to 006 before rolling back the application. Retain the accounting and job tables. Archive pending work before any destructive rollback.

## Ingestion

The upload transaction commits a PDF, checksum, usage reservation and job. Above 4 MiB, the web client signs in and requests a private upload ticket expiring in 20 minutes. Postgres appends ordered 3 MiB parts and the API checks the final digest. Abandoned staging records are cleaned on subsequent upload requests. No public object URLs are used.

A Vercel Queues message contains IDs and a signature. Its Node consumer authenticates the job and signs a short-lived request to FastAPI. The worker checkpoints up to eight pages per delivery, bounded by extracted text. The parser runs in a subprocess with a 24-second deadline and Linux CPU and address-space limits. A 270-second lease and atomic writes fence stale results. Transient errors back off for 10 and 20 seconds, with three attempts per batch. Permanent input errors fail immediately. Cancel or failure returns the document allowance once. Retry reserves it again and continues at the checkpoint. Delete removes original bytes, job, pages and vectors by cascade.

The library reissues missed notifications and can resume overdue work. If publishing fails before queue acceptance and nobody opens the library, the job stays pending. For self-hosting, run the lifespan worker with a local owner connection or run "python -m app.workers.ingestion" from backend. A separate worker must be able to see all job rows.

## Limits

| Monthly plan | Tokens | Model budget | Summaries per UTC day | Parallel generations | Concurrent uploads | Stored PDF bytes |
|---|---:|---:|---:|---:|---:|---:|
| Free | 100,000 | $1 | 5 | 1 | 1 | 100 MiB |
| Pro | 2,000,000 | $10 | 50 | 2 | 3 | 2,048 MiB |

The default site ceiling is 10 million tokens and $25 per UTC month. Local inference has zero provider cost. For paid models, configure USD_PER_MILLION_TOKENS at or above the most expensive token class and a provider-side spending cap. Per-call reservations include prompt bytes, framing and an output allowance. Interrupted or unreported calls retain the reserved amount. Check ai_charges for uncertain calls and expired reservations before reconciling against provider records. Cached summaries skip generation.

Shared per-minute limits cover IP, account, credential and OTP attempts. Configure trusted client IP forwarding at a self-hosted proxy. Never accept arbitrary forwarded values. The browser rotates its HttpOnly refresh cookie and carries a short-lived access token in session storage.

Paid checkout defaults off. Verify the signed webhook, configured amount, currency, subscription, duplicate events and cancellation in Razorpay test mode first. If checkout loses the provider response, reconcile the pending reservation against the provider dashboard before retrying.

## Verification

From backend run "python -m pytest -q". For integration tests set TEST_NEON=1 and TEST_PHASE_A=1 only on an isolated database with seeded plans, a temporary JWT secret, ONNX embeddings, local generation and permission to create a transaction-local test role. Run the same command. The tests create temporary users, simulate a lease expiry, exercise quota rejection and retry, check owner isolation, then remove test records.
