<#
.SYNOPSIS
  Smoke-tests the running local production stack through its TLS proxy (https://localhost:8443).
#>
. (Join-Path $PSScriptRoot '_common.ps1')
Invoke-Selia @('verify-production')
