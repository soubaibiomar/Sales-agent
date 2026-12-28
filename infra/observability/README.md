# Selia alerts and dashboard

| File | Content |
| --- | --- |
| `prometheus.yml` | scrape configuration (the API's `/metrics` with the operator token) |
| `alerts.yml` | 25 alert rules |
| `alerts_test.yml` | promtool tests: one firing and one quiet case per rule |
| `grafana/` | provisioned data source and the "Selia operations" dashboard |

`alerts_test.yml` and the dashboard are generated: edit `scripts/c16/build_observability_files.py`, then run it.

## What fires, and when

| Area | Alert | Condition |
| --- | --- | --- |
| API | `ApiDown`, `ApiNotReady`, `DatabaseNotReady`, `ModelRuntimeDown` | scrape failing 2 min; `/ready` not 200 for 1 min; dependency down |
| Traffic | `HighErrorRate` | more than 1% of requests answered 5xx for 2 min, above 0.2 requests/s |
| | `ReadLatencyP95High`, `WriteLatencyP95High` | p95 above 250 ms / 400 ms for 5 min |
| Redis | `RedisStall` | any rate-limit decision Redis did not answer in time during the last 5 min |
| | `RedisDown`, `RedisSlow` | readiness check failing 30 s; above 250 ms for 1 min |
| Outbox | `OutboxLagHigh` | oldest unsent message older than 120 s |
| | `OutboxBacklogHigh`, `OutboxLeasesExpired`, `DeadLettersGrowing` | above 200 waiting; worker leases expired; any new dead letter |
| Database | `DatabaseConnectionsHigh`, `DatabaseConnectionsNearServerLimit` | more than 25; above 80% of `max_connections` |
| | `OperationalMetricsBlind` | the gauges above could not be refreshed: their values are old |
| Backups | `BackupStale` | last good logical backup older than 26 h, or none recorded |
| | `BaseBackupStale`, `WalShippingStale`, `WalArchiveFailing` | only when WAL archiving is on |
| Security | `CrossTenantAttempt` | any refused request that claimed or targeted another tenant in the last 10 min |
| | `LoginFailuresBurst`, `LoginLockouts` | more than 20 failed sign-ins in 5 min; more than 2 accounts locked in 15 min |
| Voice | `VoiceTurnTimeouts` | more than 2 caller turns cut off in 10 min |

`RedisStall` uses a counter because the 3 s stall seen in the C14 soak falls between two scrapes of the up/down gauge.

## Before relying on it

- [ ] **Add a receiver.** No Alertmanager is configured: alerts are visible in Prometheus and Grafana, and nobody is notified.
      Run Alertmanager, add its address under `alerting:` in `prometheus.yml`, and route `severity="critical"` to a person.
- [ ] Set `GRAFANA_ADMIN_PASSWORD`, and add `infra/docker-compose.observability.yml` to the compose command. Grafana then
      listens on `127.0.0.1:3300` only.
- [ ] Register the backup jobs ([Backup and restore](../../docs/BACKUP_AND_RESTORE.md)). Until the first run, `BackupStale`
      fires: that is intended.
- [ ] Without the overlay the API cannot see the status file, so `BackupStale` fires even if backups run.
- [ ] Set `BACKUP_STATUS_DIR` if the backups are written with another `--out`.

## Check a change

```powershell
docker run --rm --network none --entrypoint promtool -v "${PWD}/infra/observability:/o:ro" -w /o prom/prometheus:v3.1.0 check rules alerts.yml
```

```powershell
docker run --rm --network none --entrypoint promtool -v "${PWD}/infra/observability:/o:ro" -w /o prom/prometheus:v3.1.0 test rules alerts_test.yml
```

A rule on a metric that does not exist stays silent forever, and promtool cannot see that. This compares every rule and
panel with a real API on a throwaway database:

```powershell
python scripts/c16/live_lab.py audit
```
