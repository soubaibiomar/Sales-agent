# Selia commercial MLOps API (C12)

Tenant-scoped training, registry and explainable serving for the isolated `selia-commercial-mlops` stack
(MLflow `:5055`, API `:8092`). See `reports/c12-commercial-predictive-intelligence.md`.

- Image `selia-commercial-mlops-api:1.1.0` is built `FROM selia-mlops-api:1.0.0`; the academic tag is never rebuilt.
- `/commercial/*` routes authenticate a tenant with `HMAC-SHA256(COMM_ML_TENANT_KEY_SECRET, "selia-commercial-ml:v1:<tenant>")`;
  training / promotion / rollback also need `MLOPS_ADMIN_API_KEY`.
- Registered model names: `selia_tenant_<tenant_id>_<lead_scoring|churn>`; forecast backtests are logged as runs.
- Unit tests: `mlops/.venv/Scripts/python.exe -m pytest services/commercial-mlops/tests -q`
