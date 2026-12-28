<#
.SYNOPSIS
  Deploys an ACCEPTED pipeline run to LOCAL PRODUCTION (https://localhost:8443).
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts/local/deploy.ps1 -InitEnv
  (once: creates infra/selia-prod.env with fresh random secrets, never printed)
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts/local/deploy.ps1 -Run 20261130T120000Z-abc1234 -Yes
.NOTES
  Refuses runs that are not ACCEPTED or not for the current commit. Backs up the production
  database first, deploys with --no-build, runs the smoke tests and records the release in
  evidence/local-pipeline/releases.jsonl.
#>
param([string]$Run = '', [switch]$Yes, [switch]$InitEnv)
. (Join-Path $PSScriptRoot '_common.ps1')
if ($InitEnv) { Invoke-Selia @('init-prod-env') }
if (-not $Run) { Write-Host 'Usage: deploy.ps1 -Run <run-id> -Yes   (run ids are folders in evidence/local-pipeline/)'; exit 2 }
$a = @('deploy', '--run', $Run)
if ($Yes) { $a += '--yes' }
Invoke-Selia $a
