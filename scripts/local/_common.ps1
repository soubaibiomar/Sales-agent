# Shared helpers for the Selia local CI/CD wrappers (Windows PowerShell 5.1 compatible).
# Run any wrapper with:  powershell -ExecutionPolicy Bypass -File scripts/local/<name>.ps1
# (the bypass applies to that one process only; no system-wide policy is changed).
$ErrorActionPreference = 'Stop'
$script:SeliaRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
Set-Location $script:SeliaRoot

function Get-SeliaPython {
    $py = Join-Path $script:SeliaRoot '.venv\Scripts\python.exe'
    if (-not (Test-Path $py)) {
        Write-Host 'BLOCKED: project virtualenv .venv is missing.' -ForegroundColor Yellow
        Write-Host '         Create it once with: powershell -ExecutionPolicy Bypass -File scripts/local/start-development.ps1 -Setup'
        exit 2
    }
    return $py
}

function Invoke-Selia([string[]]$Arguments) {
    $py = Get-SeliaPython
    & $py (Join-Path $script:SeliaRoot 'scripts\local\selia_local.py') @Arguments
    exit $LASTEXITCODE
}
