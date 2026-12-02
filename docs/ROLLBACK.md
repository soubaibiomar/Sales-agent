# Selia Rollback (local production)

## Application rollback (image)

Every release is an immutable local image, `selia/sales-ai-platform:<commit>`. The pipeline never deletes images, and every deployment is recorded in `evidence/local-pipeline/releases.jsonl`.

```powershell
# previous successful release
powershell -ExecutionPolicy Bypass -File scripts/local/rollback.ps1 -Yes
# or a specific tag
powershell -ExecutionPolicy Bypass -File scripts/local/rollback.ps1 -To selia/sales-ai-platform:<commit> -Yes
```

- **Process:** the rollback redeploys the chosen image with `--no-build`, waits for health, runs the production smoke tests and records the result.
- **Without `-Yes`:** it only names the target.
- **BLOCKED:** if no previous successful release is recorded, or the image is not present locally.

## Database rollback

Migrations are forward-only. A schema rollback is a **restore into a new database** from the backup taken automatically before the deployment:
1. Find the pre-deployment backup in `backups/prod/`. Its timestamp precedes the release entry.
2. Restore it with `restore.ps1 -File <file> -TargetDb <new name>`.
3. Point `POSTGRES_DB` at the new database in `infra/selia-prod.env`.
4. Run `rollback.ps1 -To <the image that matches that schema> -Yes`.
5. Keep the newer database untouched until the rolled-back state is verified, then archive it with an explicit backup.

Never run `docker volume rm`, `down -v` or `DROP DATABASE` on production as part of a rollback.
