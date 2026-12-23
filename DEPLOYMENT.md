# Deploy DocuMind AI

[Course demo](#course-demo) · [Local development](#local-development) · [Production database](#production-database) · [Vercel release](#vercel-release) · [Docker Compose](#docker-compose) · [Release checks](#release-checks) · [Recovery](#recovery)

The hosted web client lives in `public/`. The Vercel functions live in `api/` and import the backend. Streamlit is a separate client for local or self-hosted use. Both clients call FastAPI under `/api/v1`. The current database revision is **012**.

## Course demo

Use this setup to present Python on both sides with the existing hosted backend. Start with the [three PowerShell commands](README.md#python-course-demo). On macOS or Linux use `python3.12 -m venv .venv` and `.venv/bin/python` for both subsequent commands. Only the frontend dependencies are needed on the presentation machine.

[course.py](course.py) starts [Streamlit](frontend/app.py) on loopback. It prints the API origin before sign-in. The default is `https://genai-demo-documind.vercel.app`. A process-level `API_URL` overrides this default and `--api` takes precedence over both. Use only your own trusted API origin because it receives credentials and files. Never copy production database, model or signing secrets to the client.

| Scenario | Command with the virtual environment active |
| --- | --- |
| Hosted backend, explicitly selected | `python course.py --api https://genai-demo-documind.vercel.app` |
| Separate development backend running as described below | `python course.py --api http://127.0.0.1:8012` |
| Port 8502 already in use | `python course.py --port 8503` |

### Presentation checklist

1. Confirm the printed API origin. Open the printed Streamlit address and sign in by email. For a new account, verify the latest code and then sign in. Google-only users can use the web demo or create a separate email account for class.
2. Follow the [sample walkthrough](README.md#try-it-with-two-sample-pdfs). Use **Refresh status** while indexing. The hosted service needs internet access and the first model request may take longer. Reuse indexed samples to conserve uploads.
3. Open **Workspaces**, create a workspace, expand **Manage readers and shared PDFs** and share the handbook. Select page 2. No invitation is needed to preview it yourself. To verify access with a second account, invite a registered test reader and accept from that account in a separate browser session. Stop sharing and refresh the reader view.
4. In Plan, show the checkout simulator. It runs in the browser and never contacts Razorpay, changes a plan or charges money.
5. Sign out and press Ctrl+C in the terminal. Closing the local server leaves hosted files intact. Delete unwanted test documents individually in **Library → More**.

The launcher runs independently of the static web deployment. Directly starting Streamlit from `frontend/` still defaults to a local backend. Updating the course UI does not require changing Google callbacks, rebuilding the search index or running migrations on a database already at revision 012.

## Local development

Use Python 3.12, Node.js 24, npm and a separate Neon development branch with a database named `documind`. The migration owner needs permission to install `vector`. Keep development, preview and production credentials separate.

```powershell
git clone https://github.com/Abhishek-18-abhi/GenAi-Project.git
Set-Location GenAi-Project
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements.txt -r frontend/requirements.txt pytest
npm ci --ignore-scripts
Copy-Item .env.example .env -NoClobber
```

On macOS or Linux use `python3.12 -m venv .venv`, activate with `source .venv/bin/activate` and use `python` for subsequent commands. Copy `.env.example` to `.env` only on a fresh checkout.

Edit the ignored `.env` locally. Settings in the process environment override `.env`, then `.env.local`, then Windows `%LOCALAPPDATA%\DocuMindAI\.env`. Empty values can mask working settings in another file. Alembic reads the direct URL separately, so keep a single authoritative definition for it.

| Setting | Value and scope |
| --- | --- |
| `DATABASE_URL` | Pooled Postgres URL for `documind`. A private development owner can run the local queue poller. Production requests use the restricted login below. |
| `DATABASE_URL_UNPOOLED` | Direct owner connection for Alembic only. Keep this outside Vercel runtime settings. |
| `JWT_SECRET` | Generate 48 random bytes using a password manager and store the encoded value privately. The API requires at least 32 characters. Use a different value per environment. |
| `NEON_AUTH_BASE_URL` | Managed Auth URL from the same Neon branch. Required on Vercel. Leaving it empty locally selects Argon2 accounts, which are separate identities. |
| `AUTH_ORIGIN` and `ORIGINS` | For local Streamlit, trust `http://localhost:8502` in Neon and use that origin. CORS origins are comma-separated. See the hosted origin settings below. |
| `LLM_PROVIDER` | Set `local` for CPU inference. Local Python uses Qwen and Vercel uses SmolLM2. Allow disk space and time for first-use model downloads. |
| `EMBEDDING_BACKEND` | Use `onnx` for the local ONNX adapter or `sentence-transformers`. The Vercel entry point selects quantized ONNX. |
| `API_URL` | Streamlit process only. Direct Streamlit startup defaults to `http://127.0.0.1:8012`. Omit the `/api/v1` suffix. |

Apply migrations from the repository root. The Windows launcher starts two background processes, reports their PIDs and skips occupied ports.

```powershell
.\.venv\Scripts\python.exe -m alembic -c backend/alembic.ini upgrade head
.\run.ps1
Invoke-RestMethod http://127.0.0.1:8012/health
```

Alternatively, in two activated terminals run `python serve.py` inside `backend` and `python -m streamlit run app.py --server.port 8502` inside `frontend`. Open [Streamlit](http://localhost:8502) and [FastAPI docs](http://127.0.0.1:8012/docs). The local lifespan poller needs to see pending jobs across owners. A restricted web connection without a privileged worker cannot do that. For a separate worker, run `python -m app.workers.ingestion` inside `backend` with its own private connection.

### Identity and session checks

For managed authentication, the Node SDK helper signs up or signs in with email, reads the session, checks identity and signs out of the temporary session. FastAPI issues 15-minute access tokens and rotating 14-day refresh tokens. The web client uses a secure HttpOnly refresh cookie. Existing local password accounts need an explicit migration to managed identity. Back up data before changing auth modes.

## Production database

1. Create a dedicated Neon project or isolated branch and database `documind`. Enable managed Better Auth for that branch, email verification and delivery. Register the exact public HTTPS origin. Verify that a disposable user can receive mail. Use an auth branch dedicated to DocuMind because account deletion removes the managed identity.
2. For an existing database, take a restorable backup, check the current migration and drain in-flight uploads before changing the schema. Test on an isolated branch first. Keep the existing role and passwords when upgrading.
3. For a fresh database, provision a login named `documind_web` with a private password, no ownership, no elevated role memberships and no row-security bypass. Create it **before** migrations so conditional grants apply. The migration owner needs access to managed user and credential metadata for `dm_session_ok` and permission to remove the matching managed user and verification rows for `dm_erase`.
4. Run `python -m alembic -c backend/alembic.ini upgrade head` with the direct migration connection. An empty database receives Free, Pro and inactive Team plans. Upgrade through revision 010 before activating scheduled recovery.
5. Review the following runtime grants as the owner for a fresh deployment. Migrations 005, 006, 009, 010 and 011 add the job, accounting and function grants if the role already exists. The explicit grants below also cover provisioning the role later. Use the pooled restricted URL for the web app.

```sql
GRANT CONNECT ON DATABASE documind TO documind_web;
GRANT USAGE ON SCHEMA public TO documind_web;
GRANT SELECT ON public.alembic_version, public.plans, public.erased_usage TO documind_web;
GRANT SELECT (id, neon_id, email, name, role, verified_at),
      INSERT (neon_id, email, name, verified_at),
      UPDATE (email, name, verified_at) ON public.users TO documind_web;
GRANT SELECT, INSERT, UPDATE, DELETE ON
  public.sessions, public.documents, public.document_pages, public.document_blobs,
  public.chunks, public.conversations, public.messages, public.ingestion_jobs,
  public.upload_intents, public.limit_windows, public.ai_charges,
  public.payment_events TO documind_web;
GRANT SELECT, INSERT, UPDATE ON public.usage_records, public.subscriptions, public.payments TO documind_web;
GRANT SELECT, INSERT, DELETE ON public.workspaces, public.workspace_members,
  public.workspace_docs TO documind_web;
GRANT UPDATE (accepted) ON public.workspace_members TO documind_web;
GRANT EXECUTE ON FUNCTION public.dm_shared(uuid,uuid,int) TO documind_web;
GRANT EXECUTE ON FUNCTION public.dm_session_ok(uuid,timestamptz),
  public.dm_metrics(uuid), public.dm_cleanup(), public.dm_erase(uuid,uuid,text), public.dm_claim_notifications()
  TO documind_web;
```

Keep direct writes to `neon_auth`, password hashes, user deletion and role changes outside the web login. The API handles password confirmation. The deletion function checks the current tenant, session and identity before removing records in a transaction. Keep database credentials private. Test the restricted role with two accounts because table owners bypass normal row policies.

Apply revisions 011 and 012 before deploying this release. Revision 012 removes developer keys and their access functions; those keys cannot be recovered. Keep both revisions installed when rolling back the app. The checkout simulator is enabled by default and runs entirely in the browser. It does not call Razorpay or alter subscriptions. Real checkout is available only when explicitly configured on the backend.

For browser Google sign-in, enable Google under Neon Auth providers, register the exact HTTPS app origin, and configure the callback requested by Neon in the provider console if using custom credentials. The application callback is the root of `DOCUMIND_ORIGIN`. Keep verifier, OAuth initialization URL, cookies and state out of logs. Use an isolated account to check the handoff, return to the library, sign out and sign back in. Email login remains available.

## Vercel release

1. Import the repository root. Keep [vercel.json](vercel.json) in control of the static output directory, Node installation, Python bundle, queue subscription and rewrites. Root [requirements.txt](requirements.txt) is the hosted Python dependency list. The larger development requirements stay in `backend/`.
2. Set `DOCUMIND_ORIGIN` to your canonical production HTTPS origin with no path. The Python and Node functions use this setting, falling back to Vercel's project production URL or deployment URL. Previews use only their own `VERCEL_URL`. Register that origin with Neon before testing auth. Use separate preview credentials and signing keys. Protected previews may block server callbacks, so use a dedicated staging project and domain for an end-to-end check.
3. Set the pooled `DATABASE_URL`, `NEON_AUTH_BASE_URL`, `JWT_SECRET` and `LLM_PROVIDER=local` in the target environment. Verify that all three functions use the same signing secret. Keep `BILLING_ENABLED=false` until checkout and webhook tests pass. Do not publish `.env` files or copy credentials into `public/`.
4. Generate a separate random `CRON_SECRET` of at least 32 characters and store it as a sensitive production variable. The daily recovery job rejects unauthenticated calls. Confirm the `documind-ingest` queue trigger in [vercel.json](vercel.json) matches the [Python producer](backend/app/workers/ingestion.py). A signed Node callback forwards work to `/api/v1/internal/index`. The static UI, `api/index.py`, `api/identity.mjs` and `api/ingest.mjs` must all be present.
5. For the linked GitHub repository, pushing `main` triggers a production build. To check a build first, use the linked Vercel CLI from the repository root. The following creates an unpromoted production build with **production settings**. Limit this check to public pages, health and signed-out requests.

```sh
vercel link
vercel deploy --prod --skip-domain --yes
```

Use the returned URL with `vercel inspect` and `vercel curl /health --deployment` followed by the URL. After checks, publish through the configured Git integration or promote the checked build. Confirm the public domain serves the intended commit. Never run the integration test suite against production.

### Files and job recovery

The browser uploads files over 4 MiB as ordered 3 MiB parts using a short-lived upload ticket. Postgres stores the original PDF and job. The worker processes up to eight pages per checkpoint. Each delivery reuses the PDF across up to four independent checkpoints. A daily Vercel Cron request to `/api/v1/internal/recover` during the 03:00 UTC hour republishes up to 48 overdue jobs. Opening the library also retries missed notifications. Check scheduler logs for failures and backlog. Larger deployments should schedule more frequent sweeps on a suitable plan. [Worker recovery and quotas](PHASE_A.md#ingestion) explains retry limits, leases and reservation refunds.

### Models and billing

The [provider factory](backend/app/llm/factory.py) accepts `local`, `gateway`, `openai`, `anthropic` and `gemini`. Use the Vercel OIDC token for Gateway or the matching backend API key for direct providers. Set `LLM_MODEL` only to override the default. Cloud prompts may include PDF text, recent messages and questions. Set `USD_PER_MILLION_TOKENS` to cover the most expensive token class and configure a provider-side spending limit. Cloud requests fail closed with a zero price ceiling. `GLOBAL_MONTHLY_TOKENS` and `GLOBAL_MONTHLY_CENTS` cap the service. [Plan limits and reservations](PHASE_A.md#limits)

For Razorpay, configure the plan ID, key ID, key secret, separate webhook secret, exact amount in minor units and currency from [.env.example](.env.example). Register `/api/v1/billing/webhook` on the public HTTPS domain for `subscription.charged`, `subscription.cancelled`, `subscription.completed` and `subscription.expired`. Test a matching captured payment, duplicate delivery, rejected signature and cancellation in test mode before enabling paid checkout. Only a verified matching charge activates Pro. Failed checkout attempts release local placeholders. An unlinked placeholder older than two minutes expires on the next plan check, checkout or account erasure. If the payment provider accepted a request but the response was lost, reconcile the external subscription in Razorpay before retrying. Real provider IDs are never timed out locally. Downloads are payment receipts, not tax invoices.

## Docker Compose

Use Docker Compose with the repository root as the build context for both images. The UI image copies the shared privacy page. The API image runs Alembic at startup and therefore needs the migration URL. Use this setup for a trusted local installation. Keep `.env` private or set `DOCUMIND_ENV_FILE` to an absolute private file path. Stop any native service using ports 8012 and 8502 before starting.

```sh
docker compose config --quiet
docker compose up --build
```

Open [the local UI](http://localhost:8502). The UI receives `API_URL=http://api:8000`. New PDFs are stored in Neon. Keep the documents volume for legacy files. For separate container hosting, build from the root using `docker build -f frontend/Dockerfile .` or `docker build -f backend/Dockerfile .`. Before scaling, move migrations to a single release step, separate runtime credentials, provide a worker and check that the proxy preserves NDJSON streaming.

## Release checks

- Public `GET /health` should return only `{"status":"ok"}`. With an admin session, `GET /api/v1/admin/health` should return database and migration details and warn when the runtime database role is unsafe. The home page and `/privacy.html` should return 200. Signed-out requests to `/api/v1/admin/health`, `/api/v1/admin/costs` and `/api/v1/billing/receipts` should return 401.
- On an isolated environment, verify signup, email confirmation, login, token refresh and logout. Upload the [handbook](docs/handbook.pdf) through the Streamlit dashboard, watch indexing reach Ready and check the page 2 citation. Try an English scan and a multipart upload larger than 4 MiB.
- Confirm a second account cannot access the first account's PDF, citations, tools or receipts. Download a test receipt. Delete a disposable account and check that its sessions, messages, originals, chunks and vectors disappear while the other account still works.
- Run the [offline checks](README.md#run-and-test). For the database tests, use a disposable migrated Neon branch with managed auth tables, a direct owner connection, a fresh JWT secret, `LLM_PROVIDER=local` and `EMBEDDING_BACKEND=onnx`. Set `TEST_NEON=1` and `TEST_PHASE_A=1` only in that test process. Run `python -m pytest -q` from `backend`. These tests create and delete temporary identities. They simulate the managed SDK exchange and do not exercise real email or card payments.

## Recovery

| Symptom | Check |
| --- | --- |
| Authentication unavailable | Confirm the same Auth branch, trusted origin and signing secret in the Python and Node functions. Check the verification email flow. |
| Upload stays pending | Reopen Library to recover a missed queue notification. Inspect the queue subscription and callback domain. For local deployments check the poller's database access. |
| New AI calls fail | Check migrations 009 and 010, model availability, reservations, the configured price ceiling and plan limits. Never log raw prompts or tokens. |
| Unexpected access errors | Verify `documind_web` grants and tenant context. Keep row policies enabled. |
| Release regression | Restore the last known working application deployment first. Revision 010 adds a function that older releases can ignore. Leave its tables in place while investigating. Downgrading 009 drops anonymous spend totals and cannot restore deleted accounts. |

The [Phase A notes](PHASE_A.md) describe an earlier migration sequence. Use the current release checks above for this revision.
