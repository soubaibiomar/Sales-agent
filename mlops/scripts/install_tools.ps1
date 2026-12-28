# Reproducible installation of kind and Terraform via official winget distribution channels
$ErrorActionPreference = "Stop"

Write-Host "[install] Installing Kubernetes kind (official winget package)..." -ForegroundColor Cyan
winget install --id Kubernetes.kind --exact --silent --accept-package-agreements --accept-source-agreements

Write-Host "[install] Installing HashiCorp Terraform (official winget package)..." -ForegroundColor Cyan
winget install --id Hashicorp.Terraform --exact --silent --accept-package-agreements --accept-source-agreements

Write-Host "[install] Verifying versions..." -ForegroundColor Green
$env:PATH = "$env:LOCALAPPDATA\Microsoft\WinGet\Links;$env:PATH"
kind version
terraform version
kubectl version --client
