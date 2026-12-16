# Launch DocuMind AI (100% Python Frontend + Backend on http://localhost:8000)
$root = Split-Path -Parent $MyInvocation.MyCommand.Path

Write-Host "Starting DocuMind AI (Python FastAPI Web UI + API) on http://localhost:8000 ..." -ForegroundColor Cyan
Set-Location "$root\backend"
& "$root\backend\.venv\Scripts\python.exe" -m uvicorn app.main:app --reload --port 8000
