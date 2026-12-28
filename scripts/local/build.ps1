<#
.SYNOPSIS
  Builds the versioned image selia/sales-ai-platform:<commit>, scans it with Trivy and
  writes its SBOM. A deployable image must come from a full ACCEPTED pipeline run.
#>
. (Join-Path $PSScriptRoot '_common.ps1')
Invoke-Selia @('pipeline', '--only', '1,3,17,18,19')
