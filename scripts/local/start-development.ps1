<#
.SYNOPSIS
  DEVELOPMENT environment: the shared dev infrastructure (project "infra": PostgreSQL
  sales_ai_db on 127.0.0.1:5432, Redis :6379, MinIO :9000), its migrations, and optionally
  the API.
.PARAMETER Setup
  Create or refresh the project virtualenv .venv from the pinned requirements.
.PARAMETER Api
  Run the API on http://127.0.0.1:8765 as the least-privileged role (Ctrl+C stops it).
.PARAMETER Stop
  Stop the development containers (their data volumes are kept).
#>
param([switch]$Setup, [switch]$Api, [switch]$Stop)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
Set-Location $root
if ($Stop) { docker compose -f infra/docker-compose.yml stop; exit $LASTEXITCODE }
if ($Setup) {
    if (-not (Test-Path '.venv\Scripts\python.exe')) { python -m venv .venv }
    & .venv\Scripts\python.exe -m pip install --upgrade pip
    & .venv\Scripts\python.exe -m pip install -r requirements-dev.txt
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}
if (-not (Test-Path '.venv\Scripts\python.exe')) { Write-Host 'BLOCKED: run with -Setup first'; exit 2 }
docker compose -f infra/docker-compose.yml up -d --wait --wait-timeout 120
if ($LASTEXITCODE -ne 0) { Write-Host 'BLOCKED: development infrastructure did not start'; exit 2 }
docker start ollama | Out-Null
$env:MIGRATION_DATABASE_URL = 'postgresql://postgres:postgres_dev_password_change_in_prod@127.0.0.1:5432/sales_ai_db'
$env:APP_DB_PASSWORD = 'sales_app_dev_password'
& .venv\Scripts\python.exe -m src.backend.migrations.runner
Remove-Item Env:\MIGRATION_DATABASE_URL
if ($Api) {
    $env:ENVIRONMENT = 'development'
    $env:DATABASE_URL = 'postgresql+psycopg://sales_app_user:sales_app_dev_password@127.0.0.1:5432/sales_ai_db'
    $env:OLLAMA_BASE_URL = 'http://127.0.0.1:11434'
    & .venv\Scripts\python.exe -m uvicorn src.backend.main:app --host 127.0.0.1 --port 8765
}
