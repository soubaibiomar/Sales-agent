"""Data & prediction drift detection combining Evidently and custom statistical controls.

Implements:
- Evidently DataDriftPreset (exports HTML + JSON reports)
- Custom Population Stability Index (PSI) per numeric feature
- Two-sample Kolmogorov-Smirnov (KS) test per numeric feature
- Chi-square goodness-of-fit test per categorical feature
- Optional prediction probability distribution shift (PSI + KS on model scores)
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from evidently.metric_preset import DataDriftPreset
from evidently.report import Report
from scipy.stats import chisquare, ks_2samp

from selia_mlops.config import (
    ALL_FEATURES,
    CATEGORICAL_FEATURES,
    CHI2_PVALUE_THRESHOLD,
    DRIFT_BATCH_PATH,
    KS_PVALUE_THRESHOLD,
    NUMERIC_FEATURES,
    PSI_CRITICAL_THRESHOLD,
    PSI_WARNING_THRESHOLD,
    REPORTS_DIR,
    TRAIN_PATH,
)


def compute_psi(reference: np.ndarray, current: np.ndarray, bins: int = 10) -> float:
    """Compute Population Stability Index (PSI) between reference and current arrays."""
    ref = np.asarray(reference, dtype=float)
    cur = np.asarray(current, dtype=float)
    ref = ref[~np.isnan(ref)]
    cur = cur[~np.isnan(cur)]
    if len(ref) == 0 or len(cur) == 0:
        return 0.0

    quantiles = np.linspace(0.0, 1.0, bins + 1)
    edges = np.unique(np.quantile(ref, quantiles))
    if len(edges) < 3:
        edges = np.linspace(float(ref.min()), float(ref.max()) + 1e-6, bins + 1)
    edges[0] = -np.inf
    edges[-1] = np.inf

    ref_counts, _ = np.histogram(ref, bins=edges)
    cur_counts, _ = np.histogram(cur, bins=edges)

    eps = 1e-6
    ref_pct = np.clip(ref_counts / max(len(ref), 1), eps, 1.0)
    cur_pct = np.clip(cur_counts / max(len(cur), 1), eps, 1.0)

    psi_val = float(np.sum((cur_pct - ref_pct) * np.log(cur_pct / ref_pct)))
    return round(max(psi_val, 0.0), 4)


def run_custom_statistical_controls(
    reference_df: pd.DataFrame,
    current_df: pd.DataFrame,
) -> dict[str, Any]:
    """Run custom PSI, KS-test, and Chi-square drift controls on all Selia features."""
    numeric_results: dict[str, dict[str, Any]] = {}
    categorical_results: dict[str, dict[str, Any]] = {}
    drifted_features: list[str] = []

    for col in NUMERIC_FEATURES:
        ref_vals = reference_df[col].to_numpy(dtype=float)
        cur_vals = current_df[col].to_numpy(dtype=float)
        psi = compute_psi(ref_vals, cur_vals)
        ks_stat, ks_p = ks_2samp(ref_vals, cur_vals)
        status = (
            "CRITICAL"
            if psi >= PSI_CRITICAL_THRESHOLD
            else "WARNING"
            if psi >= PSI_WARNING_THRESHOLD
            else "OK"
        )
        drifted = bool(psi >= PSI_CRITICAL_THRESHOLD or ks_p < KS_PVALUE_THRESHOLD)
        if drifted:
            drifted_features.append(col)
        numeric_results[col] = {
            "psi": psi,
            "psi_status": status,
            "ks_statistic": round(float(ks_stat), 4),
            "ks_pvalue": round(float(ks_p), 6),
            "drifted": drifted,
        }

    for col in CATEGORICAL_FEATURES:
        categories = sorted(set(reference_df[col].astype(str)) | set(current_df[col].astype(str)))
        ref_freq = reference_df[col].astype(str).value_counts(normalize=True)
        cur_counts = current_df[col].astype(str).value_counts()

        obs = np.array([float(cur_counts.get(cat, 0)) for cat in categories], dtype=float)
        exp_props = np.array([max(float(ref_freq.get(cat, 1e-4)), 1e-4) for cat in categories])
        exp_props = exp_props / exp_props.sum()
        exp = exp_props * max(obs.sum(), 1.0)

        chi2_stat, chi2_p = chisquare(f_obs=obs, f_exp=exp)
        drifted = bool(chi2_p < CHI2_PVALUE_THRESHOLD)
        if drifted:
            drifted_features.append(col)
        categorical_results[col] = {
            "chi2_statistic": round(float(chi2_stat), 4),
            "chi2_pvalue": round(float(chi2_p), 6),
            "drifted": drifted,
        }

    max_psi = max((v["psi"] for v in numeric_results.values()), default=0.0)
    drift_share = round(len(drifted_features) / max(len(ALL_FEATURES), 1), 4)

    return {
        "drifted_features": drifted_features,
        "drift_share": drift_share,
        "max_psi": max_psi,
        "dataset_drift_detected": bool(max_psi >= PSI_CRITICAL_THRESHOLD or drift_share >= 0.30),
        "numeric_controls": numeric_results,
        "categorical_controls": categorical_results,
    }


def run_drift_analysis(
    reference_df: pd.DataFrame,
    current_df: pd.DataFrame,
    output_dir: Path = REPORTS_DIR,
    report_prefix: str = "drift",
    reference_probs: np.ndarray | None = None,
    current_probs: np.ndarray | None = None,
) -> dict[str, Any]:
    """Execute Evidently DataDriftPreset + custom statistical controls and save HTML/JSON evidence."""
    output_dir.mkdir(parents=True, exist_ok=True)
    ref_features = reference_df[ALL_FEATURES].copy()
    cur_features = current_df[ALL_FEATURES].copy()

    evidently_report = Report(metrics=[DataDriftPreset()])
    evidently_report.run(reference_data=ref_features, current_data=cur_features)

    html_path = output_dir / f"{report_prefix}_evidently.html"
    evidently_report.save_html(str(html_path))
    evidently_dict = evidently_report.as_dict()

    dataset_drift_metric = evidently_dict["metrics"][0]["result"]
    evidently_summary = {
        "dataset_drift": bool(dataset_drift_metric.get("dataset_drift", False)),
        "drift_share": round(float(dataset_drift_metric.get("share_of_drifted_columns", 0.0)), 4),
        "number_of_drifted_columns": int(dataset_drift_metric.get("number_of_drifted_columns", 0)),
        "number_of_columns": int(dataset_drift_metric.get("number_of_columns", len(ALL_FEATURES))),
    }

    custom_controls = run_custom_statistical_controls(ref_features, cur_features)

    prediction_shift: dict[str, Any] | None = None
    if reference_probs is not None and current_probs is not None:
        pred_psi = compute_psi(reference_probs, current_probs)
        pred_ks, pred_p = ks_2samp(reference_probs, current_probs)
        prediction_shift = {
            "psi": pred_psi,
            "ks_statistic": round(float(pred_ks), 4),
            "ks_pvalue": round(float(pred_p), 6),
            "drifted": bool(pred_psi >= PSI_CRITICAL_THRESHOLD or pred_p < KS_PVALUE_THRESHOLD),
        }

    summary = {
        "reference_rows": len(ref_features),
        "current_rows": len(cur_features),
        "evidently": evidently_summary,
        "custom_controls": custom_controls,
        "prediction_shift": prediction_shift,
        "overall_drift_alert": bool(
            evidently_summary["dataset_drift"] or custom_controls["dataset_drift_detected"]
        ),
        "html_report": str(html_path),
    }

    json_path = output_dir / f"{report_prefix}_summary.json"
    json_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    summary["json_report"] = str(json_path)
    return summary


if __name__ == "__main__":
    ref = pd.read_parquet(TRAIN_PATH)
    cur = pd.read_parquet(DRIFT_BATCH_PATH)
    res = run_drift_analysis(ref, cur)
    print(json.dumps(res, indent=2))
