# DocuMind AI — Incident Recovery & Backup Restoration Runbook

This runbook documents operational procedures for diagnosing incidents, recovering failed services, and verifying database backups for DocuMind AI without exposing secrets or risking production data.

## 1. Roles & Safety Rules

- **Production database changes:** Always confirm target branch/host before running migrations or restores. Never run destructive tests against production.
- **No secrets in logs or tickets:** Mask tokens, API keys, emails, and database URLs in incident notes.
- **Main branch only:** Hotfixes and rollbacks follow normal Git history on `main` (no force-push).

## 2. Quick Triage Checklist

1. **Check public status:** `GET https://genai-demo-documind.vercel.app/api/v1/status` (or open `/status.html`).
2. **Check basic health:** `GET https://genai-demo-documind.vercel.app/health` (returns `{"status":"ok"}`).
3. **Check admin monitoring (admin only):** `GET /api/v1/admin/monitoring` for failed documents, active sessions, and recent 24-hour security event counts.
4. **Check deployment state:** Confirm the latest Vercel production deployment is `READY` and matches `origin/main`, and check GitHub Actions (`test`, `db`, `security`).
5. **Check Neon Postgres:** Confirm the database is awake, connections are not exhausted, and Alembic head matches the deployed code.

## 3. Common Incident Scenarios

### A. Intermittent HTTP 500 or Database Timeout
1. Inspect Vercel function logs for the request ID and error type.
2. Verify Neon compute status (scale-to-zero wake-up latency or connection limit).
3. Verify the runtime role (`documind_app`) has expected grants on all tables added in the latest migration.
4. If caused by a bad deploy, roll back Vercel to the previous `READY` deployment immediately while investigating on a local copy.

### B. Failed Document Indexing / Stuck Processing
1. Open **Admin → Failed jobs / monitoring** to inspect failure counts (without exposing user document content).
2. Confirm `/api/v1/internal/index` and `/api/v1/internal/recover` reject unsigned calls and that queue configuration matches Vercel settings.
3. Users can retry individual failed documents from the Library. For widespread stalls, fix the root cause before triggering recovery.

### C. Migration Rollback / Schema Mismatch
1. Always take or verify a Neon branch/point-in-time recovery point before applying schema changes.
2. Additive migrations (`018`–`022`) include tested `downgrade()` paths exercised in CI against `pgvector/pgvector:pg16`.
3. To roll back a single revision on an **isolated copy first**:
   ```bash
   MIGRATION_DATABASE_URL="<isolated-owner-url>" alembic -c backend/alembic.ini downgrade -1
   ```
4. Never rewrite an already-applied migration; create a new corrective revision instead.

### D. Suspected Account Compromise or Suspicious Activity
1. Have the user open **Profile → Security & Privacy → Sign out all devices** (`POST /api/v1/auth/sessions/revoke-all`).
2. Review **Security activity** (`GET /api/v1/auth/security-events`) for unexpected logins or privacy changes.
3. Admins can suspend an affected account from **Admin → Users** while preserving audit logs.
4. If any credential/secret may have leaked, rotate it in Vercel and Neon immediately and verify git history with secret scanning.

### E. AI Provider / Gateway Outage or Budget Exhaustion
1. DocuMind AI degrades gracefully to the **cited-excerpt extractive fallback** when no hosted LLM gateway is reachable or configured.
2. Verify `BILLING_ENABLED` remains `false` (simulated checkout only) and check unsettled AI reservations in the Admin dashboard.

## 4. Backup Restoration Verification (Isolated Branch Only)

Run backup drills periodically on a **disposable Neon branch** or local Docker Postgres (`pgvector/pgvector:pg16`):

1. **Create an isolated restore branch** in Neon from a recent point-in-time snapshot (or restore a `pg_dump` archive into a fresh local DB).
2. **Do not connect production traffic** to the restore branch.
3. **Verify schema revision:**
   ```bash
   MIGRATION_DATABASE_URL="<restore-branch-owner-url>" alembic -c backend/alembic.ini current
   ```
4. **Verify Row Level Security (`FORCE RLS`):** Confirm tenant tables have both `relrowsecurity = true` and `relforcerowsecurity = true`, and verify the runtime role is `NOSUPERUSER`, `NOBYPASSRLS`, and non-owner.
5. **Verify row counts and app read paths:** Run a read-only smoke check against the restored database with synthetic/masked checks only.
6. **Delete the disposable restore branch** after recording the drill date and result.

## 5. Post-Incident Checklist

- [ ] Root cause documented with timestamps and affected revisions.
- [ ] Regression test added for the failure mode.
- [ ] No real secrets, PII, or user document text stored in logs or postmortems.
- [ ] Public status page and internal runbooks updated if procedures changed.
