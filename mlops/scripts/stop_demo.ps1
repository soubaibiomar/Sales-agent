# Graceful shutdown of Selia Academic MLOps Docker Compose stack
# Preserves all persistent Docker volumes (MLflow DB/artifacts, SQLite history, Feast, Grafana).
$ErrorActionPreference = "Stop"
$MlopsDir = Split-Path -Parent $PSScriptRoot
Set-Location $MlopsDir

Write-Host "[selia-mlops] Stopping academic containers (preserving volumes)..." -ForegroundColor Cyan
$env:MLOPS_API_KEY = "stop-placeholder"
$env:MLOPS_ADMIN_API_KEY = "stop-placeholder"
$env:GRAFANA_ADMIN_PASSWORD = "stop-placeholder"
docker compose -f docker-compose.yml stop
Write-Host "[selia-mlops] Stopped cleanly. Persistent volumes preserved." -ForegroundColor Green
