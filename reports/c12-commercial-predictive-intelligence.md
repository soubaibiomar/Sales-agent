# C12 — Commercial Predictive Intelligence: verification report (2026-12-19)

Status: **PASS (Local Lab)** on a disposable, generated fixture. Real customer conversion impact: **NOT TESTED**.
Branch `feat/selia-commercial-production`, base `4e3dd23`, uncommitted, awaiting owner review.

## 1. Pre-flight and architecture

- RAM gate: 862 MB available at first check, so I stopped; 7,915 MB after the owner freed memory; 6,597 MB before
  starting the stack. The commercial stack used 796 MB (MLflow) + 409 MB (API) right after start and 198 + 47 MB after
  the restart test. 1,249 MB was available at the end, with other host apps running. The stack is now stopped again;
  its volumes keep the state.
- The commercial API image is `selia-commercial-mlops-api:1.1.0`, built `FROM selia-mlops-api:1.0.0`. The academic
  image ID is unchanged (`sha256:951d451d…`).
- Selia (FastAPI) is the only reader of tenant data. It extracts under RLS and sends feature rows only (no ids, no PII)
  plus a SHA-256 fingerprint. The commercial API recomputes that fingerprint, trains, applies the quality gate and
  registers `selia_tenant_<id>_<family>` in MLflow `:5055`.
- Tenant keys are `HMAC-SHA256(secret, "selia-commercial-ml:v1:" + tenant_id)`, derived server-side. The tenant id
  comes only from the verified RS256 context.

| Layer | Files |
|---|---|
| Governance (Module A) | `src/backend/migrations/027_commercial_ml_governance.sql` (+ rollback), `infra/init-db.sql`, `src/backend/models/entities.py`, `src/backend/ml/governance.py` |
| Pipeline (Module B) | `src/backend/ml/{extraction,features,service,client}.py`, `src/backend/domains/analytics/forecasting.py` (`walk_forward_backtest`) |
| Registry and serving (Module C) | `services/commercial-mlops/` (Dockerfile, `selia_commercial_ml/{app,auth,trainer,registry,bootstrap_explain}.py`, 9 tests), `infra/docker-compose.commercial-mlops.yml` |
| Integration | `src/backend/api/mlops_bridge.py`, `src/backend/sales_intel/next_action.py`, `src/backend/api/sales_intel.py`, `src/backend/api/analytics.py`, `src/backend/core/config.py` |
| UI (flagged, additive) | `src/frontend/js/pages/analytics_dashboard.js`: the banner text now follows `provenance` and keeps the old synthetic text when the field is absent |

## 2. Migration 027 and API contract

- `python -m scripts.c12.migration_027_cycle` ran up → down → up on dev PostgreSQL 16: `cycle_ok: true`, exit 0.
  Both tables have RLS forced. `sales_app_user` has governance SELECT/INSERT/UPDATE and run-log SELECT/INSERT only.
- New routes:
  - `GET|PUT /api/v1/mlops/governance`
  - `POST /mlops/commercial/train|promote|rollback`
  - `GET /mlops/commercial/runs|predictions`
  - `POST /mlops/predict/churn/by-account`
- Admin routes need `ai:manage` and step-up MFA. Read routes keep the existing read permissions.
- Additive response fields:
  - `provenance`, `model_name`, `model_version`, `mlflow_run_id`, `trained_at`, `dataset_sha256`, `explanation.drivers`
    and `is_production_conversion_validated: false`.
  - `/analytics/forecast` adds `provenance: "deterministic"` and `model_backtest`.
  - Existing keys are unchanged, so the overview still returns `champion.{version,algorithm,test_roc_auc}`,
    `drift_summary` and `delayed_evaluation`.

## 3. Live results

All 45 checks in `evidence/commercial/c12_commercial_predictive_intelligence_live.json` passed. The tenants are a
generated fixture (seed 1212): 158 closed leads and 55 accounts with 1,015 orders.

| Family | Result |
|---|---|
| Lead scoring v1 (C=0.1) / v2 (C=1.0) | ROC-AUC 0.736 / 0.732, PR-AUC 0.567 / 0.577 (prevalence 0.40), Brier 0.200 / 0.211; gate passed |
| Lead scoring, tenant floor 0.99 | `rejected_gate` (0.730 < 0.99), recorded as version 3; promoting it returns `409` |
| Churn v1 | ROC-AUC 0.922, PR-AUC 0.910, recall at the top 20 % = 0.52; promoted and served |
| Forecast backtest | Holt WAPE 70.9 % vs naive 63.6 % and seasonal-naive 68.0 % → recorded as **rejected**; nothing promoted |

Promote v1 and v2 → predict v2 → rollback → predict v1 → stop API (`503`) → start API → champion still v1, 4/4
predictions kept → predict v1. Tenant B gets `403 TRAINING_NOT_AUTHORIZED`, then
`422 INSUFFICIENT_HISTORY` (observed 3 of 30 required leads) after opting in.

## 4. Isolation

- Tenant B cannot list A's runs (`[]`). Promoting or rolling back A's model, and scoring A's lead or account, all
  return `404`.
- On the commercial API, B's key presented for A returns `401`. B's scope with the admin key returns `404`.
- Commercial keys (tenant-derived and static) on `:8090` get `401`. The academic key on `:8092` (legacy and
  `/commercial`) gets `401`.
- Academic snapshot: tenant-atlas has 41 predictions, ID hash `7ee1202b…`; tenant-acme has 0. The champions
  (lead v2, churn v1, forecast v1) are identical before and after.
- Docker engine restart: at 13:47:36 UTC every running container started at the same instant, all with
  `RestartCount=0`, the academic ones included. The engine restarted, and none of my commands targeted those
  containers. The academic data was unaffected (zero diff above).

## 5. Analytics and Best Next Action

- `/mlops/overview`: `200` with provenance `tenant_historical`.
- `/analytics/forecast`: `200`, provenance `deterministic`, latest backtest attached.
- Best Next Action `lead_score` signal: provenance `tenant_historical` with the top three coefficient drivers.
- Without a promoted champion the signal is labelled `heuristic`; when the bridge is unbound it is `synthetic_bootstrap`.
- With the bridge down: `503`.
- Not done: a Playwright browser smoke test of the dashboard. The banner logic is covered only by the JS change and
  the existing Node tests.

## 6. Commands and counts

| Scope | Command | Result |
|---|---|---|
| unit + live-PG | `.venv/Scripts/python.exe -m pytest tests/security tests/unit tests/analytics tests/sales_intel tests/step01/test_repo_hygiene.py tests/ml -q` | 987 passed, 0 failed, 0 skipped |
| unit (service) | `mlops/.venv/Scripts/python.exe -m pytest services/commercial-mlops/tests -q` | 9 passed |
| unit (frontend) | `node --test tests/frontend/test_*.mjs` | 51 passed |
| live-PG | `.venv/Scripts/python.exe -m scripts.c12.migration_027_cycle` | exit 0 |
| live-Commercial-MLOps | `.venv/Scripts/python.exe -m scripts.c12.live_commercial_ml <academic_before.json>` | 45/45, exit 0 |
| secrets | `zricethezav/gitleaks:v8.30.1 dir` over the 32 changed and new files | no leaks, exit 0 |

## 7. Cleanup and limitations

- PostgreSQL: 0 fixture rows left in users, leads, activities, opportunities, accounts, sales_orders, support_tickets,
  commercial_ml_runs, tenant_ml_governance, audit_logs and tenants.
- MLflow: the fixture registered models were deleted. Their 3 experiments were soft-deleted and stay in MLflow's
  trash until `mlflow gc`, which I did not run. The 5 fixture prediction rows were purged.
- The local-lab secrets are in the git-ignored `.env.commercial-mlops`. They were never printed or written to evidence.
- Limitations:
  - The metrics come from a generated fixture and say nothing about any real tenant.
  - Probabilities are uncalibrated logistic-regression outputs; Brier and mean-predicted vs observed are reported.
  - No post-deployment outcome tracking, so `is_production_conversion_validated` stays `false`.
  - The legacy bridge churn/forecast payload mismatch is still there (not changed).
