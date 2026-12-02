<#
.SYNOPSIS
  Full Selia local release-candidate pipeline (21 stages). It never deploys.
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts/local/pipeline.ps1
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts/local/pipeline.ps1 -From 9
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts/local/pipeline.ps1 -Only 1,12
.NOTES
  Exit code 0 only when every stage PASSed on a clean commit (verdict ACCEPTED).
  Evidence: evidence/local-pipeline/<run-id>/summary.md
#>
param([int]$From = 1, [int[]]$Only = @(), [switch]$SkipBuild)
. (Join-Path $PSScriptRoot '_common.ps1')
$a = @('pipeline', '--from', "$From")
if ($Only.Count -gt 0) { $a += @('--only', ($Only -join ',')) }
if ($SkipBuild) { $a += '--skip-build' }
Invoke-Selia $a
