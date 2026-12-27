# Backend database tests

The database tests use only the disposable Docker container named `documind-test`, published on `127.0.0.1:55432` with database `documind`. If Windows reserves port 55432, publish the disposable container on 127.0.0.1:45432, set DOCUMIND_TEST_ALT_PORT=1 and use that port in both test URLs. Other hosts, ports and database names are refused. Independent integration suites use separate synthetic client addresses to avoid sharing a rate-limit window. The runtime connection is the restricted `documind_app` role; `TEST_OWNER_URL` is used only for disposable fixture inserts and cleanup. No Neon URL or live service is used.

Run these commands from the repository root in PowerShell after `documind-test` is running and migrated to Alembic revision `024`:

```powershell
$env:DATABASE_URL = 'postgresql://documind_app:apptest@127.0.0.1:55432/documind'
$env:DATABASE_URL_UNPOOLED = $env:DATABASE_URL
$env:TEST_OWNER_URL = 'postgresql://postgres:testpass@127.0.0.1:55432/documind'
$env:TEST_NEON = '1'
$env:TEST_PHASE_A = '1'
$env:LLM_PROVIDER = 'local'
$env:EMBEDDING_BACKEND = 'onnx'
$env:HF_HUB_OFFLINE = '1'
Remove-Item Env:TEST_MODEL -ErrorAction SilentlyContinue
Push-Location backend
..\.venv\Scripts\python.exe -m pytest -q tests/test_access.py tests/test_live.py tests/test_phase_a.py tests/test_reliability.py tests/test_trust.py
Pop-Location
```

`test_live.py` is opted in with `TEST_NEON=1`, but its model is stubbed unless `TEST_MODEL` is separately enabled. `TEST_PHASE_A=1` enables the four disposable database regressions. The RLS probe tests check absent, foreign, and malformed user context; forged document and billing inserts; private password hash access; and tenant-scoped billing rows.

For migrations, set `MIGRATION_DATABASE_URL` to the disposable owner URL, then run Alembic from the backend directory. Alembic prefers this explicit setting over `DATABASE_URL_UNPOOLED`. The default database name is `documind`. For an alternate disposable name, Alembic accepts `TEST_DISPOSABLE_DATABASE` only when it matches the URL database exactly on `127.0.0.1:55432`.

```powershell
$env:MIGRATION_DATABASE_URL = 'postgresql://postgres:testpass@127.0.0.1:55432/documind'
$env:DATABASE_URL_UNPOOLED = $env:MIGRATION_DATABASE_URL
Push-Location backend
..\.venv\Scripts\python.exe -m alembic upgrade head
Pop-Location
```

Tests create minimal `neon_auth."user"`, `neon_auth.account`, and `neon_auth.verification` stubs as the disposable fixture owner. The user stub has UUID `id`, `email`, `name`, `emailVerified`, `banned`, `createdAt`, and `updatedAt`; account has `userId`, `providerId`, and `updatedAt` for session checks; verification has `identifier` for erasure. These are test-only tables, not a production Neon schema. Tests mock the SDK exchange boundary; they never contact Neon Auth.
