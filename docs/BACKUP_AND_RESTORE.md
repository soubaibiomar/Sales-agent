# Selia Backup and Restore (local production)

Tooling: `scripts/pg_backup.py` (report 18, F-26), wrapped by `scripts/local/backup.ps1` and `restore.ps1`.

## Backup

```powershell
powershell -ExecutionPolicy Bypass -File scripts/local/backup.ps1
```

- **What is dumped:** the whole production database, through `pg_dump -Fc` inside `selia-prod-postgres`. That covers schema, RLS policies, functions, grants and data.
- **Encryption:** it is streamed and encrypted (AES-256-GCM, 1 MiB authenticated chunks), so a plaintext dump never touches the disk.
- **Key:** a dedicated 256-bit key, `BACKUP_ENCRYPTION_KEY` in `infra/selia-prod.env`. It is never an application secret.
- **Location:** `backups/prod/` (gitignored), with a manifest holding the SHA-256 of the ciphertext, per-table row counts and the PostgreSQL version.
- **Before every deployment:** `deploy.ps1` runs a backup automatically and refuses to deploy if it fails.
- **Off-site:** copy `backups/prod/` and its manifests to separate storage (an external disk). `pg_backup.py backup --copy-to <dir>` re-verifies the checksum at the destination.

**Keep a copy of `BACKUP_ENCRYPTION_KEY` outside this machine**, for example in a password manager. Without it, backups cannot be restored.

## Restore (never overwrites)

```powershell
powershell -ExecutionPolicy Bypass -File scripts/local/restore.ps1 -File backups/prod/<backup-file> -TargetDb sales_ai_db_restore_20261130
```

The restore runs in this order:
1. Verify the checksum.
2. Decrypt as a stream into `pg_restore`.
3. Write into a **new** database. The live database is never overwritten.

To switch production to the restored database:
1. Set `POSTGRES_DB=sales_ai_db_restore_20261130` in `infra/selia-prod.env`.
2. Redeploy the same image: `deploy.ps1` with the same run id, or `rollback.ps1 -To <current tag> -Yes`.
3. Keep the previous database until the restored one is verified.

## Drill

`python scripts/pg_backup.py drill` backs up, restores into a scratch database and compares every table's row count. Run it on development, or on a stopped copy of production, after any schema change.
