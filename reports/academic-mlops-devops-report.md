# Selia — Academic MLOps & DevOps Final Verification Report

**Branch:** `feat/academic-mlops-devops` (branched from `fix/group-a-p0-remediation` at `5efb963`)  
**Date:** 2026-12-12  
**Architecture Policy:** Strictly additive (`mlops/`, `src/frontend/mlops_lab.*`, `.github/workflows/academic-mlops.yml`). Preserves Selia's PostgreSQL, Redis, MinIO, FastAPI, Ollama, RAG, Workflow Engine, 18-Agent Ecosystem, and unrelated projects (`maintidoc-cycle06-dev-*`).  
**Dataset Disclosure:** All academic datasets (`selia_leads.csv`, sales forecasting series, customer churn dataset) are **SYNTHETIC** and reproducible (`seed=42`).

---

## 1. Installed Tooling & Verified Versions

| Tool | Installed Version | Distribution Source |
|---|---|---|
| Python (Academic venv) | `3.12.10` (`mlops/.venv`) | Official Python Install Manager (`py install 3.12`) |
| Poetry | `2.5.1` | Official installer (`mlops/poetry.lock`) |
| Docker & Docker Compose | Docker Desktop | Local host runtime |
| kubectl | `v1.36.1` | Docker Desktop Kubernetes CLI |
| kind | `v0.33.0` (`go1.26.7 windows/amd64`) | Official winget (`Kubernetes.kind`, hash verified) |
| Terraform | `v1.17.3` (`windows_amd64`) | Official winget (`Hashicorp.Terraform`, hash verified) |
| HashiCorp Kubernetes Provider | `v2.38.0` | Official Terraform Registry (signed by HashiCorp) |

---

## 2. Professor-Requirement Traceability Matrix (Evidence-Backed)

| # | Technology / Requirement | Implementation Files | Executed Command & Real Evidence | Status |
|---|---|---|---|---|
| 1 | **Python, Pandas, scikit-learn** | `mlops/src/selia_mlops/data/generator.py`, `training/pipeline.py`, `forecasting.py`, `churn.py` | 4-model Lead Scoring (`LogReg` val AUC `0.8698`, test AUC `0.8619`, test F1 `0.8481` vs `Dummy` `0.5226`), Sales Forecasting (`Ridge` chronological test MAE `5,533.95 MAD` vs Naive `8,558.93 MAD`), Churn (`LogReg` 90d/30d test AUC `0.8156`) | **PASS** |
| 2 | **Bash, venv, Poetry** | `mlops/pyproject.toml`, `mlops/poetry.lock`, `mlops/scripts/*.sh` | `poetry install` (250 pkgs in `mlops/.venv`); `bash scripts/demo_e2e.sh` via Git Bash (`DEMO_EXIT=0`) | **PASS** |
| 3 | **Git & GitHub** | Branch `feat/academic-mlops-devops` | Clean history, owner identity `Omar Soubaibi`, no force-push, no merge to `main`, no AI trailers | **PASS** |
| 4 | **pytest & Pandera** | `mlops/src/selia_mlops/data/validation.py`, `mlops/tests/` | `pytest tests/ -v`: **16/16 passed** in 97.69s (including tenant-bound credential anti-spoofing, fail-closed `503`/`403` admin RBAC, SQLite WAL concurrency, Feast isolation, cached forecasting & churn history + delayed eval) | **PASS** |
| 5 | **MLflow Tracking & Model Registry** | `mlops/src/selia_mlops/training/registry.py`, `mlops/docker-compose.yml` | Live `mlflow-server:5050` (`v2.19.0`) with 3 experiments, 10 logged runs, SHA-256 artifact integrity tags, `@champion` promotion, and live rollback `v2 -> v1 -> v2` (`evidence/academic-mlops/mlflow_ui.png`) | **PASS** |
| 6 | **DVC with Local Storage** | `mlops/dvc.yaml`, `mlops/dvc.lock`, `mlops/.dvc/config` | `dvc repro --force` (5 stages), `dvc push` (6 files), V1 (`17ABFF0C...`) -> V2 (`B4C14299...`) -> deleted local CSV -> restored byte-exact V1 (`17ABFF0C...`) via `dvc pull --force` (`DVC_VERSIONING_AND_RESTORE=PASS`) | **PASS** |
| 7 | **Feast Feature Store** | `mlops/feature_repo/`, `src/selia_mlops/features/store.py` | `feast apply` + `materialize` (1,800 rows at 4,024 rows/s inside Linux container); live `/predict/by-lead` online lookup (`54.72 ms`); cross-tenant `LEAD-10000` lookup blocked (`404`) | **PASS** |
| 8 | **FastAPI + SQLite WAL + Security** | `mlops/src/selia_mlops/serving/app.py`, `storage.py` | Containerized FastAPI (`:8090`): tenant-bound `MLOPS_TENANT_API_KEYS` (spoofed `X-Tenant-ID` -> `403`), fail-closed admin RBAC (`503` if unset, `403` for tenant keys), `Idempotency-Key` replay & SQLite WAL history across all 3 models (`lead_scoring`, `sales_forecasting`, `customer_churn`), 40 predictions persisted across `docker restart` | **PASS** |
| 9 | **Docker & Docker Compose** | `mlops/Dockerfile`, `mlops/docker-compose.yml` | Built `selia-mlops-api:1.0.0` (non-root UID 10001), started isolated 4-container stack (`8090/5050/9091/3030`), passed all 8 live checks (`evidence/academic-mlops/compose_verification.json`) | **PASS** |
| 10 | **Evidently + Custom Drift + Delayed GT** | `mlops/src/selia_mlops/monitoring/drift.py`, `delayed_eval.py` | Evidently `10/10` drifted columns (`evidence/academic-mlops/evidently_drift.png`), custom `max_psi=6.9249`, `KS p=0.0`, `Chi2 p=0.0`, prediction shift `psi=6.4347`; delayed GT healthy & degraded (`0.40 -> DEGRADED`) verified | **PASS** |
| 11 | **Prometheus & Grafana** | `mlops/infra/prometheus.yml`, `mlops/infra/grafana/provisioning/` | Prometheus target `selia-mlops-api` `UP` scraping `selia_mlops_predictions_total=13.0` (`evidence/academic-mlops/prometheus_targets.png`); Grafana `database=ok` with 7-panel dashboard `selia-mlops-overview` provisioned (`evidence/academic-mlops/grafana_ui.png`) | **PASS** |
| 12 | **Prefect 3** | `mlops/src/selia_mlops/orchestration/flows.py` | `training_and_promotion_flow` & `monitoring_and_retraining_flow` executed end-to-end in `pytest` (`PASSED`) | **PASS** |
| 13 | **Kubernetes & kind** | `mlops/k8s/*.yaml`, `mlops/k8s/kind-config.yaml` | Cluster `selia-mlops-lab` created, image loaded, `selia-mlops` deployed (`1/1 Running`), `/ready` + `/predict` (`145.13 ms`) on `:8095`, pod deleted & replaced (`pbc59 -> q44jl`) with recovery (`144.21 ms`), rolling update + `kubectl rollout undo` (`K8S_FULL_VERIFICATION=PASS`) | **PASS** |
| 14 | **Terraform** | `mlops/terraform/*.tf` | Separate namespace `selia-mlops-tf` (explicit ownership boundary): `init`, `fmt -check`, `validate`, `apply` (`5 added, 0 changed, 0 destroyed`), 2nd `plan -detailed-exitcode` converged (`0 / No changes`), live `/ready` on `:8096` (`TERRAFORM_FULL_VERIFICATION=PASS`) | **PASS** |
| 15 | **Selia Carbon/Lime UI Integration** | `src/frontend/mlops_lab.html`, `css/pages/mlops_lab.css`, `js/pages/mlops_lab.js`, `js/app_shell.js` | Carbon `#0B0B0B` / Lime `#C5F536` / Off-white `#F5F6F2` strict-CSP workspace calling live `http://127.0.0.1:8090` (`evidence/academic-mlops/selia_mlops_lab.png`) | **PASS** |
| 16 | **GitHub Actions Academic CI** | `.github/workflows/academic-mlops.yml` | Live run `#49035350317` on commit `6afe433` (`https://github.com/soubaibiomar/Sales-agent/actions/runs/49035350317`): `mlops-pipeline-and-tests` = `success`, `devops-validation` = `success` | **PASS** |

---

## 3. Measured Runtime Performance & Before/After Optimization

- **Environment:** Windows 11, Intel Core i7-13620H, 16 GB RAM, Docker Desktop (while `maintidoc-cycle06-dev-*` containers remained running untouched).
- **Containerized `/predict` (Lead Scoring, 10 samples):** Mean `35.95 ms`, p95 `41.79 ms`.
- **Containerized Feast online `/predict/by-lead`:** `61.79 ms`.
- **Cached `ModelRuntime` Before/After Benchmark (5 warm samples each on live container `:8090`):**
  - `/predict/forecast`: **BEFORE** mean `1,747.74 ms` / median `442.95 ms` → **AFTER** mean `7.05 ms` / median `6.39 ms` (**69× faster median**).
  - `/predict/churn`: **BEFORE** mean `108.99 ms` / median `76.63 ms` → **AFTER** mean `5.49 ms` / median `3.99 ms` (**19× faster median**).
- **Kubernetes NodePort `/predict` (`kind`):** `145.13 ms` (initial pod), `144.21 ms` (after pod deletion & automatic replacement).
- **Feast online materialization (1,800 rows):** `0.45 s` (`4,024 rows/s` in Linux container).
- **Full 16-test academic `pytest` suite:** `97.69 s` (`16 passed, 0 failed`).
- **Selia core regression sanity check (`tests/step01/`, `tests/security/test_auth_and_rbac.py`):** **33/33 passed** in `198.72 s` (`0` regressions).

---

## 4. Remaining Limitations (Academic Scope Frozen)

1. All academic training, drift, forecasting, and churn datasets are **SYNTHETIC** (deterministic seed `42`).
2. The isolated academic MLOps API authenticates tenants via tenant-bound API keys (`MLOPS_TENANT_API_KEYS`) and fail-closed `MLOPS_ADMIN_API_KEY`; unifying it with Selia core's RS256 OIDC JWT issuer is deferred until after the professor demonstration.
3. Prefect 3 flows execute against Prefect's local ephemeral server during automated verification (`pytest`), rather than running a permanent extra container in `docker-compose.yml` to respect the 16 GB RAM laptop envelope.
4. `kind` pods use `emptyDir` volumes bootstrapped by an `initContainer` for self-contained academic portability; persistent `PersistentVolumeClaim` storage is deferred to production Kubernetes deployments.
