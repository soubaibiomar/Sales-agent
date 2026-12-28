#!/usr/bin/env bash
set -euo pipefail

# Bootstrap the isolated Selia Academic MLOps environment (venv + Poetry + DVC local remote + Feast)
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MLOPS_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${MLOPS_DIR}"

echo "[bootstrap] Configuring Poetry in-project virtualenv..."
poetry config virtualenvs.in-project true --local
poetry install --no-interaction

echo "[bootstrap] Initializing DVC local remote storage..."
mkdir -p "${MLOPS_DIR}/.dvc_storage"
if [ ! -d "${MLOPS_DIR}/.dvc" ]; then
  poetry run dvc init --subdir
fi
poetry run dvc remote add -d -f localstore "${MLOPS_DIR}/.dvc_storage"

echo "[bootstrap] Generating datasets and materializing Feast online store..."
poetry run python -m selia_mlops.data.generator
poetry run python -m selia_mlops.data.validation
poetry run python -m selia_mlops.features.store

echo "[bootstrap] Done."
