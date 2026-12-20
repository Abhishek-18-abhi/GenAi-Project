# Deployment guide

## Docker Compose

Use a private environment file with the complete settings in .env.example, populated with the pooled URL, migration URL, managed Auth URL, JWT secret and any chosen provider keys. For Compose set DOCUMIND_ENV_FILE to its location or use .env. The Windows AppData fallback is not mounted in containers.

Run `docker compose up --build` from documind-ai. Stop the native servers first if they are using ports 8012 and 8502. The API image includes Node for the Neon SDK and runs Alembic before serving. The UI receives only API_URL. New PDF originals are stored in Neon. Retain the documents volume for older local files. Use a persistent Hugging Face cache for frequent restarts with local inference. Avoid printing resolved Compose config with real secrets.

## Render or Railway API

1. Deploy from documind-ai as the build context using backend/Dockerfile. Configure the private environment in the platform dashboard. Set STORAGE=/storage and attach a writable persistent disk there.
2. Set ORIGINS to your exact HTTPS frontend origin and AUTH_ORIGIN to an origin trusted by Neon. Check [Neon Auth configuration](https://neon.com/docs/ai/skills/neon-auth/SKILL.md) and configure production SMTP and email verification before a public launch. Require NEON_AUTH_BASE_URL in the deployment configuration for managed identities.
3. Run the local poller with a database role that can see the job queue. See [Phase A](PHASE_A.md) for hosted deployment and recovery. Configure health checks at /health. Move migrations to a single release job before using multiple replicas. Confirm the proxy supports long requests and preserves streamed NDJSON.
4. Use a dedicated least-privileged application connection for production. Keep migration credentials in a separate release environment when splitting the migration step. Set request body limits at the proxy and restrict public docs and logs. Back up the file volume separately from Postgres.

## Streamlit

Build frontend/Dockerfile with frontend as its context and set API_URL to the public HTTPS backend root without /api/v1. Alternatively point Streamlit Community Cloud to documind-ai/frontend/app.py, install frontend/requirements.txt and expose API_URL as a root-level secret. Never give the frontend database passwords or provider keys.

Before admitting users, test signup, logout, a second account, retrieval, deletion, paid webhook retries and the configured provider. Local verification does not exercise hosted infrastructure, delivery of verification emails or money movement.
