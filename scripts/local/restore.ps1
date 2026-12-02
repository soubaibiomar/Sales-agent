<#
.SYNOPSIS
  Restores an encrypted backup into a NEW database; it never overwrites the live one.
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts/local/restore.ps1 -File backups/prod/<file> -TargetDb sales_ai_db_restore_20261130
#>
param([Parameter(Mandatory = $true)][string]$File, [Parameter(Mandatory = $true)][string]$TargetDb)
. (Join-Path $PSScriptRoot '_common.ps1')
Invoke-Selia @('restore', '--file', $File, '--target-db', $TargetDb)
