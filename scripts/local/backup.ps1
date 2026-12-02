<#
.SYNOPSIS
  Encrypted full backup (pg_dump, AES-256-GCM, manifest) of the LOCAL PRODUCTION database
  into backups/prod/ (gitignored). Uses BACKUP_ENCRYPTION_KEY from infra/selia-prod.env.
  Never touches development or test data.
#>
. (Join-Path $PSScriptRoot '_common.ps1')
Invoke-Selia @('backup')
