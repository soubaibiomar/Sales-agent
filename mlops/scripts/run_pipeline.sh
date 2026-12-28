#!/usr/bin/env bash
set -euo pipefail

# Run the complete academic MLOps pipeline end-to-end
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MLOPS_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${MLOPS_DIR}"

echo "[pipeline] 1/5 Preparing Selia CRM datasets (train/val/test + drift batch)..."
poetry run python -m selia_mlops.data.generator

echo "[pipeline] 2/5 Validating data contracts with Pandera..."
poetry run python -m selia_mlops.data.validation

echo "[pipeline] 3/5 Materializing Feast feature store..."
poetry run python -m selia_mlops.features.store

echo "[pipeline] 4/5 Running MLflow baseline comparison, training & registry promotion..."
poetry run python -m selia_mlops.training.pipeline

echo "[pipeline] 5/5 Running Evidently + custom statistical drift simulation..."
poetry run python -m selia_mlops.monitoring.drift

echo "[pipeline] Complete. Reports written to ${MLOPS_DIR}/reports/"
