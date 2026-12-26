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

## Scheduled backups (C16)

`scripts/ops/scheduled_backup.py` is what a scheduler runs. Nothing is registered until an operator does it.

| Job | Default schedule | Retention |
| --- | --- | --- |
| `logical`: encrypted `pg_dump` | daily 02:00 | 30 days, and always the 3 newest |
| `base`: encrypted `pg_basebackup` (needs the PITR overlay) | daily 02:30 | 7 days, and always the 3 newest |
| `wal-ship`: encrypted WAL segments (needs the PITR overlay) | every minute | back to the oldest retained base backup |

**Windows.** The first command only prints the tasks. The second registers them for the current user:

```powershell
powershell -ExecutionPolicy Bypass -File scripts/ops/schedule/register_backup_tasks.ps1 -WithPitr
```

```powershell
powershell -ExecutionPolicy Bypass -File scripts/ops/schedule/register_backup_tasks.ps1 -WithPitr -CopyTo E:\selia-backups -Install
```

`-Remove` unregisters them. The tasks run only while that user is logged on, as Docker Desktop does.

**Linux.** Edit and install `scripts/ops/schedule/selia-backup.cron.example`.

Files go to `backups/ops/` (gitignored). **They are on the same disk as the database until `-CopyTo` / `--copy-to` names
another one**, and a lost disk then loses both. Retention does not delete from the second location.

Each run records its result in `backups/ops/status/status.json`. The API exports it when the observability overlay is
used, and `BackupStale` fires when the last good logical backup is older than 26 hours
([alerts](../infra/observability/README.md)).

## Point-in-time recovery (C16, opt-in)

Add `-f infra/docker-compose.pitr.yml` to the production compose command. It turns on WAL archiving with
`archive_timeout=60`. Turning `archive_mode` on restarts PostgreSQL once.

| Loss | Recovery | Data lost at most (design) |
| --- | --- | --- |
| Database volume | last base + WAL shipped + WAL still in the spool volume | about 65 s |
| Whole machine | last base + WAL at the `--copy-to` location | about 125 s |
| Accidental `DELETE` or bad release | the same, stopped at a chosen time | nothing before that time |

If shipping stops, WAL accumulates in the spool volume and nothing is lost, but the disk fills: `WalShippingStale` and
`WalArchiveFailing` cover this. The measured values are in `reports/c16-ops-latency-qa.md`.

### Recover

The live database is never overwritten: recovery happens in a new container and new volumes. `BACKUP_ENCRYPTION_KEY`
must be in the environment, or pass `--env-file infra/selia-prod.env`.

1. Decrypt the newest base backup and the WAL. `--base <file>` selects an older one, which must predate the target time:

```powershell
python scripts/ops/scheduled_backup.py unpack --to C:\selia-recovery --env-file infra/selia-prod.env
```

2. If the machine survived, also copy what is still in the spool volume:

```powershell
docker run --rm -v selia-prod_wal_archive:/spool:ro -v C:\selia-recovery\wal:/wal postgres:16-alpine sh -c "cp -n /spool/0* /wal/"
```

3. Fill two new volumes:

```powershell
docker run --rm -v selia_recovery_data:/data -v selia_recovery_wal:/wal -v C:\selia-recovery:/in:ro postgres:16-alpine sh -c "tar -xzf /in/base.tar.gz -C /data && cp /in/wal/* /wal/ && touch /data/recovery.signal && chown -R 70:70 /data /wal && chmod 700 /data"
```

4. Start PostgreSQL on them. For the latest possible state, leave out the two `recovery_target` settings:

```powershell
docker run -d --name selia-recovery -p 127.0.0.1:55432:5432 -v selia_recovery_data:/var/lib/postgresql/data -v selia_recovery_wal:/wal_archive postgres:16-alpine postgres -c "restore_command=cp /wal_archive/%f %p" -c "recovery_target_time=2026-12-23 16:00:36+00" -c "recovery_target_action=promote"
```

5. `docker logs selia-recovery` ends with "database system is ready to accept connections". Check the data, take a logical
   backup of it with `pg_backup.py`, and restore that into production as described under "Restore".
6. Delete `C:\selia-recovery`: it holds unencrypted customer data.

### Drill

`python scripts/c16/pitr_restore_drill.py` runs all of this on throwaway containers in about four minutes and measures
the data lost and the recovery time.
