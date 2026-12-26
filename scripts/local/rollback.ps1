<#
.SYNOPSIS
  Redeploys the previous successful release image (or -To <image tag>) to local production,
  then smoke-tests it. Needs -Yes. Images are never deleted, so every recorded release stays
  available. Database rollback is a restore into a new database (docs/ROLLBACK.md).
#>
param([string]$To = '', [switch]$Yes)
. (Join-Path $PSScriptRoot '_common.ps1')
$a = @('rollback')
if ($To) { $a += @('--to', $To) }
if ($Yes) { $a += '--yes' }
Invoke-Selia $a
