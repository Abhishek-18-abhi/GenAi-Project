# Deploy DocuMind AI

[Course demo](#course-demo) · [Local development](#local-development) · [Production database](#production-database) · [Vercel release](#vercel-release) · [Docker Compose](#docker-compose) · [Release checks](#release-checks) · [Recovery](#recovery)

The hosted web client lives in `public/`. The Vercel functions live in `api/` and import the backend. Streamlit is a separate client for local or self-hosted use. Both clients call FastAPI under `/api/v1`. The current database revision is **036** (Phase 1–4 dedicated Admin Panel adds `030` admin RBAC roles, MFA fields, session step-up timestamp & immutable audit log trigger; `031` `admin_user_notes`; `032` `plan_versions`; and `033` inquiry/ticket workflow columns, `admin_canned_responses`, `admin_announcements`, and `announcement_dismissals`; Phase 10 added session metadata columns, `users.privacy_prefs`/`retention_days`, and `FORCE RLS` table `user_security_events`; Phase 9 added `workspaces` department/branding, `workspace_members` role/expiry, `workspace_docs` approval status, `users` suspend/temp-Pro/last-active, plus `FORCE RLS` tables `workspace_comments`, `workspace_activity`, `support_tickets`, and `platform_settings`). Free includes 10 PDFs per UTC month, up to 100 pages and 10 MiB per file. Pro is ₹2,499/month (100 PDFs, 300 pages, 50 MiB). Business (internal DB key `Team`) is ₹20,000/month (1,000 PDFs, unlimited pages).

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

The launcher runs independently of the static web deployment. Directly starting Streamlit from `frontend/` still defaults to a local backend. Updating the course UI does not require changing Google callbacks or rebuilding the search index. Check the database revision before deploying a new backend.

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
| `DATABASE_URL` | Pooled Postgres URL for `documind`, authenticated as the restricted `documind_web` login. Used by application runtime only. |
| `MIGRATION_DATABASE_URL` | Direct connection as the existing database owner, used by the isolated migration runner only. Never set this in Vercel application runtime. The Alembic fallback `DATABASE_URL_UNPOOLED` is for local setups. |
| `JWT_SECRET` | Generate 48 random bytes using a password manager and store the encoded value privately. The API requires at least 32 characters. Use a different value per environment. |
| `NEON_AUTH_BASE_URL` | Managed Auth URL from the same Neon branch. Required on Vercel. Leaving it empty locally selects Argon2 accounts, which are separate identities. |
| `AUTH_ORIGIN` and `ORIGINS` | For local Streamlit, trust `http://localhost:8502` in Neon and use that origin. CORS origins are comma-separated. See the hosted origin settings below. |
| `LLM_PROVIDER` | Local Python defaults to `local` for Qwen2.5-1.5B-Instruct on CPU. Vercel always uses the configured Vercel AI Gateway (`google/gemini-3.1-flash-lite`) with OIDC, regardless of this local setting. |
| `EMBEDDING_BACKEND` | Local Python defaults to `sentence-transformers`; use `onnx` for the local ONNX adapter. Vercel selects quantized ONNX from the model bundled during build. |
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
3. For a fresh database, create login `documind_web` with a private password, `NOSUPERUSER NOBYPASSRLS`, no ownership and no elevated role memberships. Create it **before** migrations so conditional grants apply. Do not grant it ownership or membership in the migration owner role. On an upgrade, use the existing runtime login and preserve its credentials. The migration owner needs access to managed user and credential metadata for `dm_session_ok` and permission to remove the matching managed user and verification rows for `dm_erase`.
4. Prepare and inspect the release build (including the bundled BGE model) on staging before applying the irreversible key deletion. Drain uploads and stop any old deployment or worker that can issue database requests during the migration. Run revisions 012 through 036 with `MIGRATION_DATABASE_URL` as the **same existing owner that owns the current `dm_*` functions**. Never run migrations with the app login or the Neon Auth role. A fresh database also receives Free, Pro and inactive Team plans.
5. Review the runtime grants below as the owner. Migrations 005, 006, 009, 010, 011, 013, 015, 016 and 017 add job, accounting, tenant, helper, inquiry and append-only audit grants when the role exists. These explicit grants document the least-privilege target; re-run them after creating the role late. Use the pooled `DATABASE_URL` for application runtime, and keep the direct owner URL only in the isolated migration runner.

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
GRANT SELECT, INSERT (user_id, organization, team_size, message), UPDATE (handled)
  ON public.team_inquiries TO documind_web;
GRANT SELECT, INSERT (user_id, action, request_id, details)
  ON public.audit_logs TO documind_web;
GRANT SELECT, INSERT, UPDATE, DELETE
  ON public.folders, public.annotations, public.notifications TO documind_web;
GRANT SELECT (preferences, avatar_data), UPDATE (preferences, avatar_data)
  ON public.users TO documind_web;
GRANT SELECT, INSERT, UPDATE, DELETE
  ON public.study_materials, public.flashcards, public.exam_attempts, public.study_plans TO documind_web;
GRANT SELECT, INSERT, DELETE ON public.study_exams TO documind_web;
GRANT SELECT, INSERT, UPDATE ON public.study_streaks TO documind_web;
GRANT SELECT, INSERT, UPDATE, DELETE
  ON public.intelligence_cache TO documind_web;
GRANT SELECT, INSERT, UPDATE, DELETE
  ON public.workspace_comments, public.workspace_activity, public.support_tickets, public.platform_settings TO documind_web;
GRANT SELECT (suspended, pro_expires_at, last_active_at), UPDATE (suspended, pro_expires_at, last_active_at)
  ON public.users TO documind_web;
GRANT EXECUTE ON FUNCTION public.dm_shared(uuid,uuid,int) TO documind_web;
GRANT EXECUTE ON FUNCTION public.dm_session_ok(uuid,timestamptz),
  public.dm_uid(), public.dm_budget(), public.dm_admin_stats(), public.dm_admin_costs(integer),
  public.dm_metrics(uuid), public.dm_cleanup(), public.dm_erase(uuid,uuid,text), public.dm_claim_notifications(),
  public.dm_admin_users(integer,text), public.dm_admin_pro(uuid,boolean),
  public.dm_business_accounts(), public.dm_business_usage(uuid)
  TO documind_web;
```

The table privileges on `users` and `sessions` are needed for signup, login, token refresh and logout before a tenant context exists. Do not grant runtime access to `neon_auth` or managed-auth credential tables. `password_hash` is intentionally excluded from the column grants; app authentication uses managed Neon Auth. Keep password hashes, direct managed-auth writes, user deletion and role changes outside the web login. The deletion function checks the current tenant, session and identity before removing records in a transaction. Keep credentials private. As the runtime connection, check `SELECT rolname, rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user;` and verify `documind_web` is not a table owner and does not inherit an owner role. Test two accounts because table owners can bypass normal row policies.

As the runtime login, the following ownership check should return no rows. Review role memberships separately and remove any elevated memberships before serving traffic.

```sql
SELECT c.relname, pg_get_userbyid(c.relowner) AS owner
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public' AND c.relrowsecurity
  AND pg_has_role(current_user, c.relowner, 'MEMBER');
```

Revision 012 irreversibly drops `developer_keys` and `dm_key`; stored developer keys cannot be recovered. Revision 013 forces row security on document, workspace and billing tables and adds tenant scoped helper functions. Revision 014 sets the Free PDF allowance to 10 per month and 100 pages per file. Revision 015 adds private Team inquiries with administrator inbox access. Revision 016 adds restricted administrator profile search and complimentary Pro grants and revocations. Revision 017 forces append-only row security on `public.audit_logs` for administrator audit entries. Revision 018 (Phase 6) adds forced-RLS `public.folders`, `public.annotations`, and `public.notifications` tables plus additive columns for favorites, tags, categories, 30-day Trash (`deleted_at`), reading position (`last_page`), pinned conversations, saved/rated answers, latency tracking, preferences, and validated avatar data. Revision 019 (Phase 7) adds forced-RLS `public.study_materials`, `public.flashcards` (SM-2 spaced repetition), `public.exam_attempts`, and `public.study_plans`. Revision 020 (Phase 8) adds `source_format` & `content_version` to `public.documents` and forced-RLS `public.intelligence_cache`. Revision 021 (Phase 9) adds advanced workspace roles/approvals/branding, `workspace_comments`, `workspace_activity`, `support_tickets`, `platform_settings`, and suspend/temp-Pro columns on `users` (`password_hash` untouched). Revision 022 adds security events, session metadata and privacy preferences. Revision 023 adds administrator-only account and aggregate usage functions. For a migration owner subject to row security it adds scoped read policies. Revision 024 adds in-app notifications for document indexing results, pending invitations and subscription changes. The triggers create notices within the same transaction as the event. No additional application grants are needed for 024.

Revision 025 adds two tables with forced row-level security. `public.study_exams` holds active exam keys and server timing. `public.study_streaks` records the last active UTC day and streak length per learner, independently of study plans. Revisions 030 through 033 add the dedicated Admin Panel schema: `030` adds `admin_role`, `admin_mfa_enabled`, `admin_mfa_secret_enc`, `admin_mfa_recovery_hashes`, `sessions.admin_step_up_at`, extended `audit_logs` columns, and the append-only `dm_audit_immutable` trigger; `031` adds admin-only `public.admin_user_notes`; `032` adds `public.plan_versions` for real versioned plan enforcement; and `033` adds workflow columns to `team_inquiries` and `support_tickets` plus `admin_canned_responses`, `admin_announcements`, and `announcement_dismissals` (all with `FORCE ROW LEVEL SECURITY`). Deploy the API and both clients together. Exams generated before revision 025 lack a session ID and must be restarted. Keep revisions 012 through 036 installed during application rollback.

Revision 036 adds owner-only removal of administrator access. It does not modify any accounts during deployment. Downgrading removes the function and does not restore revoked roles or sessions.

Revision 035 adds an owner-only promotion function. Apply it before deploying the new admin panel. Downgrading removes the function but does not change existing roles.

Revision 034 adds `dm_period_totals` for date-filtered platform counts. Apply it using the same migration owner as 029. A restricted runtime can read the summary as a platform administrator without gaining direct access to other users’ documents, messages or payment rows. Paid conversions count only the first captured positive Razorpay payment per account. Simulations and complimentary grants are excluded. The dashboard reports zero paid conversions while billing is disabled.

### First Owner Setup and Password Confirmation

Migration `030` automatically backfills every existing account where `role = 'admin'` and `admin_role IS NULL` to `admin_role = 'owner'`. To verify or assign the first owner on a database using the direct owner connection:

```sql
-- Verify existing owners
SELECT id, email, role, admin_role, admin_mfa_enabled
FROM public.users
WHERE role = 'admin';

-- Promote the first owner account (replace with the target account email)
UPDATE public.users
SET role = 'admin', admin_role = 'owner'
WHERE email = 'owner@example.com';
```

After signing in, confirm your password when the admin panel prompts you for a sensitive action.

The password confirmation endpoint is `POST /api/v1/admin/step-up`. Confirmation applies only to the signed-in session for ten minutes. Administrators need a working password with the configured identity provider. The older MFA columns remain in the database for compatibility. There are no admin MFA routes.

The checkout simulator is enabled by default and runs entirely in the browser using predefined fictional methods (no card, CVV or UPI inputs). It does not call Razorpay or alter subscriptions. Real checkout is available only when explicitly configured on the backend.

For browser Google sign-in, enable Google under Neon Auth providers, register the exact HTTPS app origin, and configure the callback requested by Neon in the provider console if using custom credentials. The application callback is the root of `DOCUMIND_ORIGIN`. Keep verifier, OAuth initialization URL, cookies and state out of logs. Use an isolated account to check the handoff, return to the library, sign out and sign back in. Email login remains available.

## Vercel release

1. Import the repository root. Keep [vercel.json](vercel.json) in control of the static output directory, Node installation, Python bundle, queue subscription and rewrites. Root [requirements.txt](requirements.txt) is the hosted Python dependency list. The larger development requirements stay in `backend/`.
2. Set `DOCUMIND_ORIGIN` to your canonical production HTTPS origin with no path. The Python and Node functions use this setting, falling back to Vercel's project production URL or deployment URL. Previews use only their own `VERCEL_URL`. Register that origin with Neon before testing auth. Use separate preview credentials and signing keys. Protected previews may block server callbacks, so use a dedicated staging project and domain for an end-to-end check.
3. Set the pooled `DATABASE_URL` for `documind_web`, `NEON_AUTH_BASE_URL` and `JWT_SECRET` in the target environment. Vercel generation uses AI Gateway with OIDC and the configured Gateway model; local Python defaults to CPU Qwen. Do not configure `MIGRATION_DATABASE_URL` or `DATABASE_URL_UNPOOLED` in Vercel. Verify that all three functions use the same signing secret. Keep `BILLING_ENABLED=false` until checkout and webhook tests pass. Do not publish `.env` files or copy credentials into `public/`.
4. Generate a separate random `CRON_SECRET` of at least 32 characters and store it as a sensitive production variable. The daily recovery job rejects unauthenticated calls. Confirm the `documind-ingest` queue trigger in [vercel.json](vercel.json) matches the [Python producer](backend/app/workers/ingestion.py). A signed Node callback forwards work to `/api/v1/internal/index`. The static UI, `api/index.py`, `api/identity.mjs` and `api/ingest.mjs` must all be present.
5. For the linked GitHub repository, pushing `main` triggers a production build. Build and inspect the release before database migration, then run 012 through 036 from a separate migration runner as described above. Promote the prepared release promptly after migration so no older app instance can call the dropped developer-key table. To check a build first, use the linked Vercel CLI from the repository root. The following creates an unpromoted production build with **production settings**. Limit this check to public pages, health and signed-out requests.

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

- Public `GET /health` should return only `{"status":"ok"}`. With an admin session, `GET /api/v1/admin/health` should report revision 036 and database role flags. Confirm the reported current role is `documind_web`, `rolsuper=false`, `rolbypassrls=false`, and it owns none of the protected tables. The home page and `/privacy.html` should return 200. Signed-out requests to `/api/v1/admin/overview`, `/api/v1/admin/health`, `/api/v1/admin/costs`, `/api/v1/admin/audit` and `/api/v1/billing/receipts` should return 401.
- On an isolated environment, verify signup, email confirmation, login, token refresh and logout. Confirm `/api/v1/admin/health` reports the deployed revision and a ready runtime role before checking admin costs. Upload the [handbook](docs/handbook.pdf) through the Streamlit dashboard, watch indexing reach Ready and check the page 2 citation. Try an English scan and a multipart upload larger than 4 MiB.
- In the web client, check desktop navigation and the menu drawer at phone and tablet widths. Open Chat history, close it with Escape, and verify page navigation and keyboard focus. Toggle the theme, reload and check the saved choice. In Streamlit, confirm the native sidebar starts expanded and signed-in users can reach Profile, with **Switch to Admin Panel** visible only to administrators. Switch back to the reader in Streamlit. On the web, use separate sessions to verify administrators land in the admin panel and regular users land in the library. Verify that `GET /api/v1/admin/overview?days=7` returns 403 for a regular user and seven daily growth entries for an administrator.
- Check a cited answer against the original page, including a multiline passage. For a disposable admin, verify the profile search and complimentary Pro controls and the Team Plan Inquiries inbox. Check password reset with a test mailbox and confirm old sessions are revoked. Keep payment simulation separate from any configured paid checkout.
- Confirm a second account cannot access the first account's PDF, citations, tools or receipts. Download a test receipt. Delete a disposable account and check that its sessions, messages, originals, chunks and vectors disappear while the other account still works.
- Run the [offline checks](README.md#run-and-test). For the database tests, use a disposable migrated Neon branch with managed auth tables, a direct owner connection, a fresh JWT secret, `LLM_PROVIDER=local` and `EMBEDDING_BACKEND=onnx`. Set `TEST_NEON=1` and `TEST_PHASE_A=1` only in that test process. Run `python -m pytest -q` from `backend`. These tests create and delete temporary identities. They simulate the managed SDK exchange and do not exercise real email or card payments.

## Recovery

| Symptom | Check |
| --- | --- |
| Authentication unavailable | Confirm the same Auth branch, trusted origin and signing secret in the Python and Node functions. Check the verification email flow. |
| Upload stays pending | Reopen Library to recover a missed queue notification. Inspect the queue subscription and callback domain. For local deployments check the poller's database access. |
| New AI calls fail | Check migrations 009 and 010, model availability, reservations, the configured price ceiling and plan limits. Never log raw prompts or tokens. |
| Unexpected access errors | Verify runtime role flags, ownership, `documind_web` grants and tenant context. Keep row policies enabled. |
| Release regression | Restore a known working application compatible with revision 034. Before any database downgrade, stop affected clients and workers and verify a backup. Running `alembic downgrade 024` drops active exam sessions and account streaks. Saved attempts and study plans remain. Downgrading further to 023 also disables new event notifications. Existing notices remain available. If reverting the database to 022 is required, stop clients and workers using the new functions, verify a backup, then run `alembic downgrade 022` from `backend/` with the migration owner. This removes the two business functions and associated policies. Revision 012 removes stored developer keys irreversibly. Restore a verified backup only through a planned recovery if the schema must be reverted. |

The [Phase A notes](PHASE_A.md) describe an earlier migration sequence. Use the current release checks above for this revision.

## Phase 10 release checks

Use the existing revision 034 and the existing environment variables. No new provider, migration, outbound alert destination or billing change is required. Use Node 24 and install from the lockfile. The queue SDK has a scoped minimatch override. Recheck queue routing and run `npm audit --audit-level=moderate` before changing it.

On staging, check `/status.html`, verify an ordinary account cannot access `/api/v1/admin/monitoring`, then check an administrator session separately. Confirm the export includes only the signed-in user's records. Use a fictional account to test document inactivity settings before publishing. A nonzero saved preference now moves qualifying documents into Trash on the next library load. Restoring a file restarts its timer. Notify affected users before rollout.

Review [operations](docs/OPERATIONS.md) and rehearse [isolated recovery](docs/INCIDENT-RUNBOOK.md). In the Streamlit coursework client open Profile, check device sessions, download the JSON export and verify privacy settings persist after a refresh. For rollback, redeploy the previous build at revision 034. Restore any affected files from Trash separately.
