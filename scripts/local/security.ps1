<#
.SYNOPSIS
  Security stages: dependency check, code quality, Bandit, pip-audit, the mobile and desktop
  lockfile scan (Trivy), Gitleaks over the
  full Git history and the Group A exploit probes. -WithImage adds the image build, the
  Trivy container scan and the SBOM.
#>
param([switch]$WithImage)
. (Join-Path $PSScriptRoot '_common.ps1')
$stages = '1,3,5,6,7,8,15'
if ($WithImage) { $stages += ',17,18,19' }
Invoke-Selia @('pipeline', '--only', $stages)
