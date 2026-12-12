# Selia — Academic MLOps & DevOps Integration Report

**Branch:** `feat/academic-mlops-devops` (branched from `fix/group-a-p0-remediation` at `5efb963`)  
**Date:** 2026-12-12  
**Architecture Policy:** Strictly additive (`mlops/` + `.github/workflows/academic-mlops.yml`). Zero modifications to Selia core services (PostgreSQL, Redis, MinIO, FastAPI, Ollama, RAG, Workflow Engine, 18-Agent Ecosystem, or Selia Carbon/Lime UI) and zero interference with unrelated containers (`maintidoc-cycle06-dev-*`).

---

## 1. Handover Summary

- **Previous Agent Stop Point:** Commit `5efb963` on `fix/group-a-p0-remediation` (`Seventh local pipeline run 20261203T142214Z-2361a9a ACCEPTED — 21/21 stages`).
- **Pre-existing Academic MLOps Files:** None existed in the repository prior to this handover.
- **Work Executed:** Implemented the complete additive academic MLOps & DevOps stack for Selia's **Lead-to-Deal Conversion & Revenue Risk Scoring** domain.

---

## 2. Requirements & Verification Matrix

| Technology / Requirement | Implementation Location | Verification Method | Status |
|---|---|---|---|
| **Python, Pandas, scikit-learn** | `mlops/src/selia_mlops/data/generator.py`, `training/pipeline.py` | Executed in `dvc repro` & `pytest` (Python 3.12.10, Pandas 2.3.3, scikit-learn 1.10.0) | **PASS** |
| **Bash, venv, Poetry** | `mlops/pyproject.toml`, `mlops/poetry.lock`, `mlops/scripts/*.sh` | `poetry install` (250 pkgs in `mlops/.venv`); `bash scripts/demo_e2e.sh` executed via Git Bash (`EXIT=0`) | **PASS** |
| **Git & GitHub** | Branch `feat/academic-mlops-devops`, `.gitignore` updated | Clean history, owner identity `Omar Soubaibi`, no force-push, no merge to `main`, no AI trailers | **PASS** |
| **pytest & Pandera** | `mlops/src/selia_mlops/data/validation.py`, `mlops/tests/` | `pytest tests/ -v`: **11/11 passed** in 76.23s; Pandera rejects out-of-range/invalid category & verifies zero leakage | **PASS** |
| **Baseline Comparison & Train/Val/Test Split** | `training/pipeline.py` (`Dummy`, `LogReg`, `RF`, `GBDT`; 60/20/20 stratified) | Verified `train=1080`, `val=360`, `test=360`; Winner `baseline_logistic_regression` `val_roc_auc=0.8698`, `test_roc_auc=0.8619`, `test_f1=0.8481` vs Dummy `val_roc_auc=0.5226` | **PASS** |
| **MLflow Tracking, Promotion & Rollback** | `training/registry.py`, `mlops/mlruns/mlflow.db` | Logged all 4 models, registered versions, promoted `@champion`, verified audited rollback `v8 -> v7` via API & `pytest` | **PASS** |
| **DVC with Local Storage** | `mlops/dvc.yaml`, `mlops/dvc.lock`, `mlops/.dvc/config` | `dvc init --subdir`, `dvc repro --force` (5 stages), `dvc push` (`6 files pushed` to `.dvc_storage`, `EXIT=0`) | **PASS** |
| **Feast Feature Store** | `mlops/feature_repo/`, `src/selia_mlops/features/store.py` | `feast apply` + `materialize` (1,800 leads into SQLite online store at 2,710 rows/s); live `/predict/by-lead` online lookup verified | **PASS** |
| **FastAPI + SQLite History + API-Key Protection** | `serving/app.py`, `serving/storage.py` | Live `uvicorn` test: 503 fail-closed when unset, 401 without `X-API-Key`, 200 `/predict` & `/predict/by-lead` logged to SQLite | **PASS** |
| **Evidently + Custom Statistical Controls + Drift Simulation** | `monitoring/drift.py`, `mlops/reports/drift_evidently.html`, `drift_summary.json` | Evidently detected 10/10 drifted columns; custom PSI (`max_psi=6.9249`), KS (`p=0.0`), Chi-square (`p=0.0`), prediction shift (`psi=6.4347`) | **PASS** |
| **Delayed Ground-Truth Evaluation** | `monitoring/delayed_eval.py`, `/ground-truth`, `/evaluation/delayed` | Verified both healthy live outcome (`accuracy=1.0`) and simulated degradation alert (`accuracy=0.40 < 0.65 -> DEGRADED`) in `pytest` | **PASS** |
| **Prometheus & Grafana** | `serving/metrics.py`, `infra/prometheus.yml`, `infra/grafana/provisioning/` | Live `/metrics` verified (`selia_mlops_predictions_total`, latency histogram, error counters); YAML & 6-panel Grafana JSON validated | **PASS** |
| **Prefect 3** | `orchestration/flows.py` (`training_and_promotion_flow`, `monitoring_and_retraining_flow`) | Both flows executed end-to-end inside `test_prefect_training_and_monitoring_flows` (`PASSED`) | **PASS** |
| **Docker & Docker Compose** | `mlops/Dockerfile`, `mlops/docker-compose.yml` | `docker compose -f mlops/docker-compose.yml config --quiet` (`EXIT=0`); isolated network & ports `8090/5050/9091/3030` | **PASS** (manifest validated; image build deferred to CI/demo start to avoid host Docker load) |
| **Kubernetes, kind & Terraform** | `mlops/k8s/*.yaml`, `mlops/k8s/kind-config.yaml`, `mlops/terraform/*.tf` | All 6 K8s/kind YAMLs syntax-validated; Terraform HCL authored & wired into GitHub Actions `terraform validate` | **PARTIAL** (`kind` & `terraform` CLI binaries not installed on local Windows host; manifests validated & CI-gated) |
| **GitHub Actions Academic Workflow** | `.github/workflows/academic-mlops.yml` | YAML validated; path-filtered to `mlops/**` + `workflow_dispatch`; preserves local-first `ci.yml` | **PASS** (manifest validated; runs on GitHub push/dispatch) |

---

## 3. Measured Model & Drift Evidence (`dvc repro`)

| Model | Val ROC-AUC | Val F1 | Val Brier | Test ROC-AUC | Test F1 |
|---|---|---|---|---|---|
| `baseline_dummy_stratified` | 0.5226 | 0.6765 | 0.4278 | — | — |
| `candidate_random_forest` | 0.8529 | 0.8317 | 0.1535 | — | — |
| `candidate_gradient_boosting` | 0.8589 | 0.8485 | 0.1461 | — | — |
| **`baseline_logistic_regression` (Champion)** | **0.8698** | **0.8370** | **0.1415** | **0.8619** | **0.8481** |

- **Live API Latency (`demo_e2e.sh`):** First scored request `172.48 ms` (cold model load), Feast online lookup + score `43.01 ms`.
- **Simulated Drift (`drift_batch.parquet` vs `train.parquet`):** Evidently `10/10` drifted columns (`dataset_drift=true`); custom `max_psi=6.9249` (`response_time_hours`), `prediction_shift.psi=6.4347` (`drifted=true`).

---

## 4. Professor Demonstration Commands

```bash
# 1. Run automated test suite (11 tests)
cd mlops && poetry run pytest tests/ -v

# 2. Reproduce full DVC pipeline (prepare -> validate -> feast -> train -> drift)
cd mlops && poetry run dvc repro

# 3. Start local MLOps API + run interactive E2E demo walkthrough
export MLOPS_API_KEY="selia-academic-demo-key"
cd mlops && poetry run uvicorn selia_mlops.serving.app:app --host 127.0.0.1 --port 8090 &
bash scripts/demo_e2e.sh

# 4. Launch full observability stack (FastAPI + MLflow UI + Prometheus + Grafana)
export GRAFANA_ADMIN_PASSWORD="<choose-local-password>"
docker compose -f mlops/docker-compose.yml up --build -d
```
