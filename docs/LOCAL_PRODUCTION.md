# Selia Local Production

Stable, local-only operation with persistent business data, real user accounts and production configuration. **It is not public:**
- no public DNS, tunnel or port forwarding;
- no LAN exposure unless the owner explicitly authorises it.

## Topology (Compose project `selia-prod`)

`infra/docker-compose.yml`, `infra/docker-compose.stack.yml`, `infra/docker-compose.prod.yml`, with configuration from `infra/selia-prod.env`.

| Service | Container | Exposure | Data |
|---|---|---|---|
| PostgreSQL 16 | `selia-prod-postgres` | internal only | volume `selia_prod_pg` |
| Redis 7 (cache, limits, locks; no persistence) | `selia-prod-redis` | internal only | volume `selia_prod_redis` |
| MinIO (documents, recordings) | `selia-prod-minio` | internal only | volume `selia_prod_minio` |
| Migrations (release gate) | `selia-prod-migrate` | runs once and must exit 0 | — |
| API (FastAPI and the Selia frontend under `/app`) | `selia-prod-api` | internal only | read-only model mounts |
| Worker (outbox, durable workflows, ADR-012) | `selia-prod-worker` | internal only | — |
| TLS reverse proxy (Caddy, local CA) | `selia-prod-proxy` | **127.0.0.1:8443** (HTTPS), :8080 | `caddy_data` |
| Prometheus | `selia-prod-prometheus` | internal only | `prometheus_data` |
| Ollama (shared with dev/test) | `ollama` | 127.0.0.1:11434, reached through `host.docker.internal` | `ollama_data` |

**Hardening, from `docker-compose.stack.yml`:**
- **Containers:** non-root image user (UID 10001), read-only root filesystems with a tmpfs `/tmp`, `cap_drop: ALL`, `no-new-privileges`.
- **Limits and restarts:** resource limits, health checks and `restart: unless-stopped`.
- **Secrets:** every secret is required (`:?`), so a missing value fails the deployment instead of falling back to a development default.

**Models:**
- The API mounts the Piper voices and the Hugging Face cache **read-only**, with `HF_HUB_OFFLINE=1`, so nothing is downloaded at runtime.
- The production network is `selia_prod_internal`, separate from development and test.

## First deployment

```powershell
# 1. Secrets (once). Creates infra/selia-prod.env (gitignored); values are never printed.
powershell -ExecutionPolicy Bypass -File scripts/local/deploy.ps1 -InitEnv

# 2. A full ACCEPTED pipeline run on the commit to deploy:
powershell -ExecutionPolicy Bypass -File scripts/local/pipeline.ps1

# 3. Deploy that run explicitly:
powershell -ExecutionPolicy Bypass -File scripts/local/deploy.ps1 -Run <run-id> -Yes
```

Open https://localhost:8443/app/login.html. The certificate comes from the stack's own local CA, so trust it once in the browser, or accept the warning on this machine only.

`deploy.ps1` refuses in each of these cases:
- the run is not ACCEPTED, is partial or dirty, or was for another commit;
- `infra/selia-prod.env` is missing;
- `-Yes` was not given;
- the pre-deployment database backup fails.

Each deployment:
- uses the exact image of the run (`selia/sales-ai-platform:<commit>`, `--no-build`);
- waits for every container to be healthy;
- runs the smoke tests;
- appends the result to `evidence/local-pipeline/releases.jsonl`.

## Operating

```powershell
powershell -ExecutionPolicy Bypass -File scripts/local/verify-production.ps1   # smoke tests
powershell -ExecutionPolicy Bypass -File scripts/local/backup.ps1              # encrypted backup
docker compose -p selia-prod -f infra/docker-compose.yml -f infra/docker-compose.stack.yml -f infra/docker-compose.prod.yml --env-file infra/selia-prod.env ps
docker compose -p selia-prod ... logs --tail 100 sales-ai-api
docker compose -p selia-prod ... stop        # stop; volumes and data are kept
```

**Never** run `down -v`, `docker volume rm` or `docker system prune --volumes` on `selia-prod`. They delete the business data.

## Release process (tied to one commit)

1. Clean working tree on the commit to release; otherwise the run is `-dirty` and never ACCEPTED.
2. `pipeline.ps1`. This covers the full mandatory test suite, the security scans, migration verification, the versioned image build, the Trivy scan, the SBOM, the recorded image id and the staging deployment verification.
3. `deploy.ps1 -Run <id> -Yes`. This backs up production, deploys, smoke-tests and records the result.
4. Rollback if needed: [ROLLBACK.md](ROLLBACK.md).
5. Backups and restore: [BACKUP_AND_RESTORE.md](BACKUP_AND_RESTORE.md).

`main` is never merged automatically.

## What "local production" does and does not mean

- **Verified locally:** the application, its security controls, the AI and voice stack on this hardware, and the deployment, backup and rollback mechanics.
- **Not established:** enterprise-scale or public production readiness.
- **Still simulated or unavailable** (report 20, section 5), each to be classified on provider evidence:
  - payment-provider refunds and reconciliation;
  - telephony and SMS/WhatsApp OTP delivery;
  - outbound messaging providers.
