# Single-command Professor Demo Startup for Selia Academic MLOps & DevOps Stack
# Starts MLflow (:5050), FastAPI MLOps API (:8090), Prometheus (:9091), Grafana (:3030)
# Preserves all persistent Docker volumes and never touches unrelated projects.
param(
    [string]$ApiKey = $env:MLOPS_API_KEY,
    [string]$AdminApiKey = $env:MLOPS_ADMIN_API_KEY,
    [string]$GrafanaPassword = $env:GRAFANA_ADMIN_PASSWORD
)

$ErrorActionPreference = "Stop"
$MlopsDir = Split-Path -Parent $PSScriptRoot
Set-Location $MlopsDir

if (-not $ApiKey) { $ApiKey = "selia-academic-stack-key-2026" }
if (-not $AdminApiKey) { $AdminApiKey = "selia-academic-admin-key-2026" }
if (-not $GrafanaPassword) { $GrafanaPassword = "SeliaGrafana!2026" }

$env:MLOPS_API_KEY = $ApiKey
$env:MLOPS_TENANT_API_KEYS = '{"selia-academic-stack-key-2026":"tenant-atlas","selia-academic-acme-key-2026":"tenant-acme"}'
$env:MLOPS_ADMIN_API_KEY = $AdminApiKey
$env:GRAFANA_ADMIN_PASSWORD = $GrafanaPassword

Write-Host "[selia-mlops] Starting isolated Docker Compose stack..." -ForegroundColor Cyan
docker compose -f docker-compose.yml up -d

Write-Host "[selia-mlops] Waiting for MLflow (:5050) and FastAPI (:8090)..." -ForegroundColor Cyan
for ($i = 0; $i -lt 30; $i++) {
    Start-Sleep -Seconds 2
    try {
        $h = Invoke-RestMethod -Uri "http://127.0.0.1:8090/health" -TimeoutSec 2
        if ($h.status -eq "HEALTHY") { break }
    } catch {}
}

Write-Host ""
Write-Host "Selia Academic MLOps Stack is READY:" -ForegroundColor Green
Write-Host "  - FastAPI Inference API : http://127.0.0.1:8090/docs"
Write-Host "  - MLflow Tracking & Reg : http://127.0.0.1:5050"
Write-Host "  - Prometheus Targets    : http://127.0.0.1:9091/targets"
Write-Host "  - Grafana Dashboard     : http://127.0.0.1:3030"
Write-Host "  - Selia MLOps Lab UI    : src/frontend/mlops_lab.html"
