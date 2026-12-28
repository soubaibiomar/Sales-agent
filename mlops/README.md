# Selia — Academic MLOps & DevOps Integration

Additive MLOps & DevOps module for **Selia** implementing Lead-to-Deal Conversion & Revenue Risk Scoring using the full academic stack without replacing any core Selia production service (PostgreSQL, Redis, MinIO, FastAPI, Ollama, RAG, Workflow Engine, 18-Agent Ecosystem).

## Stack Coverage
- **Core ML**: Python 3.12, Pandas, scikit-learn (baseline comparison: Dummy, Logistic Regression, Random Forest, Gradient Boosting; strict 60/20/20 stratified train/val/test split).
- **Environment & Automation**: Bash (`scripts/bootstrap.sh`, `scripts/run_pipeline.sh`, `scripts/demo_e2e.sh`), `.venv`, Poetry (`pyproject.toml`).
- **Testing & Data Contracts**: `pytest` and `Pandera` (`Raw`/`Training`/`Inference` schemas + leakage checks).
- **Experiment Tracking & Model Lifecycle**: MLflow Tracking + Model Registry (`@champion` promotion, `@previous-champion` audited rollback).
- **Data & Pipeline Versioning**: DVC with local storage (`dvc.yaml`, `.dvc_storage`).
- **Feature Store**: Feast (`feature_repo/`, SQLite online store + Parquet offline store).
- **Serving & Security**: FastAPI (`:8090`), `X-API-Key` header protection (constant-time, fail-closed), SQLite prediction history (`state/predictions.db`).
- **Monitoring & Drift**: Evidently `DataDriftPreset` (HTML + JSON) + custom statistical controls (PSI, KS-test, Chi-square, prediction probability shift) + delayed ground-truth evaluation.
- **Observability**: Prometheus (`/metrics`, `:9091`) + Grafana (`:3030`) with provisioned dashboard.
- **Orchestration**: Prefect 3 (`training_and_promotion_flow`, `monitoring_and_retraining_flow`).
- **Containers, Orchestration & IaC**: Docker, Docker Compose, Kubernetes (`k8s/`), `kind` (`k8s/kind-config.yaml`), Terraform (`terraform/`).
- **CI**: Isolated GitHub Actions workflow (`.github/workflows/academic-mlops.yml`).
