"""Deterministic Selia CRM lead-to-deal dataset generator and train/val/test splitter.

Generates realistic Moroccan B2B/B2C commercial records matching Selia's CRM schema
(MAD currency, omnichannel WhatsApp/voice/web/email, Moroccan cities, discounts,
response latency, and deal win outcomes). Also provides a controlled drift batch
generator for Evidently + statistical drift simulation.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Tuple

import numpy as np
import pandas as pd
from sklearn.model_selection import train_test_split

from selia_mlops.config import (
    ALLOWED_CHANNELS,
    ALLOWED_REGIONS,
    ALLOWED_SEGMENTS,
    ALLOWED_TENANTS,
    DRIFT_BATCH_PATH,
    FEAST_OFFLINE_PATH,
    PROCESSED_DIR,
    RAW_DATA_PATH,
    TARGET_COLUMN,
    TEST_PATH,
    TRAIN_PATH,
    VAL_PATH,
)


def _sigmoid(x: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-np.clip(x, -20.0, 20.0)))


def generate_selia_leads_dataset(
    n_samples: int = 1800,
    seed: int = 42,
    drift: bool = False,
) -> pd.DataFrame:
    """Create a reproducible Selia CRM leads dataset.

    When ``drift=True``, introduces realistic covariate + concept drift:
    - Larger discounts and slower response times (sales team overload)
    - Shifted channel mix (surge in unverified web leads)
    - Higher deal amounts with lower conversion efficiency
    """
    rng = np.random.default_rng(seed)

    if not drift:
        estimated_amount_mad = np.round(
            rng.lognormal(mean=10.3, sigma=0.75, size=n_samples).clip(1_500, 600_000),
            2,
        )
        discount_pct = np.round(rng.beta(a=2.0, b=9.0, size=n_samples) * 35.0, 2)
        interactions_count = rng.poisson(lam=6.5, size=n_samples).clip(1, 35)
        response_time_hours = np.round(
            rng.exponential(scale=4.5, size=n_samples).clip(0.1, 72.0), 2
        )
        days_in_stage = rng.integers(1, 45, size=n_samples)
        account_tenure_months = rng.integers(0, 72, size=n_samples)
        has_voice_contact = rng.binomial(n=1, p=0.45, size=n_samples)
        channel = rng.choice(ALLOWED_CHANNELS, size=n_samples, p=[0.42, 0.25, 0.20, 0.13])
        segment = rng.choice(ALLOWED_SEGMENTS, size=n_samples, p=[0.22, 0.38, 0.40])
        region = rng.choice(ALLOWED_REGIONS, size=n_samples, p=[0.45, 0.22, 0.14, 0.11, 0.08])
    else:
        # Simulated production drift (covariate shift across numeric & categorical features)
        estimated_amount_mad = np.round(
            rng.lognormal(mean=11.1, sigma=0.85, size=n_samples).clip(3_000, 900_000),
            2,
        )
        discount_pct = np.round((rng.beta(a=4.5, b=5.5, size=n_samples) * 38.0).clip(0.0, 40.0), 2)
        interactions_count = rng.poisson(lam=3.0, size=n_samples).clip(1, 25)
        response_time_hours = np.round(
            (rng.exponential(scale=16.0, size=n_samples) + 4.0).clip(0.5, 96.0), 2
        )
        days_in_stage = rng.integers(10, 75, size=n_samples)
        account_tenure_months = rng.integers(0, 36, size=n_samples)
        has_voice_contact = rng.binomial(n=1, p=0.18, size=n_samples)
        channel = rng.choice(ALLOWED_CHANNELS, size=n_samples, p=[0.18, 0.10, 0.55, 0.17])
        segment = rng.choice(ALLOWED_SEGMENTS, size=n_samples, p=[0.12, 0.28, 0.60])
        region = rng.choice(ALLOWED_REGIONS, size=n_samples, p=[0.25, 0.20, 0.25, 0.18, 0.12])

    channel_effect = np.where(
        channel == "voice",
        1.10,
        np.where(channel == "whatsapp", 0.70, np.where(channel == "email", -0.35, -0.75)),
    )
    segment_effect = np.where(
        segment == "enterprise", 0.85, np.where(segment == "mid_market", 0.30, -0.55)
    )

    # Realistic commercial conversion drivers (including nonlinear discount & voice-enterprise synergy)
    voice_enterprise_boost = np.where((has_voice_contact == 1) & (segment == "enterprise"), 1.25, 0.0)
    fast_response_boost = np.where(response_time_hours <= 3.0, 0.95, -0.45)

    logit = (
        -0.80
        + 0.75 * np.log1p(interactions_count)
        - 0.24 * response_time_hours
        - 0.08 * days_in_stage
        + 0.035 * account_tenure_months
        + 1.15 * has_voice_contact
        + 0.08 * discount_pct
        - 0.0045 * (discount_pct ** 2)
        + 0.28 * np.log1p(estimated_amount_mad / 10_000.0)
        + channel_effect
        + segment_effect
        + voice_enterprise_boost
        + fast_response_boost
        + rng.normal(0.0, 0.35, size=n_samples)
    )
    if drift:
        # Subtle concept drift: high discounts erode buyer trust in drifted market
        logit = logit - 0.07 * discount_pct - 0.65

    win_prob = _sigmoid(logit)
    deal_won = rng.binomial(n=1, p=win_prob, size=n_samples).astype(int)

    base_ts = datetime(2026, 10, 1, 8, 0, tzinfo=timezone.utc)
    if drift:
        base_ts = datetime(2026, 12, 1, 8, 0, tzinfo=timezone.utc)
    timestamps = [base_ts + timedelta(minutes=int(i * 15)) for i in range(n_samples)]
    prefix = "DRIFT" if drift else "LEAD"
    lead_ids = [f"{prefix}-{10000 + i}" for i in range(n_samples)]
    # Deterministic tenant assignment (synthetic multi-tenant isolation test data)
    tenant_ids = [ALLOWED_TENANTS[i % len(ALLOWED_TENANTS)] for i in range(n_samples)]

    df = pd.DataFrame(
        {
            "lead_id": lead_ids,
            "tenant_id": tenant_ids,
            "event_timestamp": pd.to_datetime(timestamps, utc=True),
            "estimated_amount_mad": estimated_amount_mad.astype(float),
            "discount_pct": discount_pct.astype(float),
            "interactions_count": interactions_count.astype(int),
            "response_time_hours": response_time_hours.astype(float),
            "days_in_stage": days_in_stage.astype(int),
            "account_tenure_months": account_tenure_months.astype(int),
            "has_voice_contact": has_voice_contact.astype(int),
            "channel": channel.astype(str),
            "segment": segment.astype(str),
            "region": region.astype(str),
            TARGET_COLUMN: deal_won.astype(int),
        }
    )
    return df


def split_train_val_test(
    df: pd.DataFrame,
    seed: int = 42,
) -> Tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Strict stratified 60% train / 20% validation / 20% test split with disjoint lead_ids."""
    train_df, temp_df = train_test_split(
        df,
        test_size=0.40,
        random_state=seed,
        stratify=df[TARGET_COLUMN],
    )
    val_df, test_df = train_test_split(
        temp_df,
        test_size=0.50,
        random_state=seed,
        stratify=temp_df[TARGET_COLUMN],
    )
    return (
        train_df.reset_index(drop=True),
        val_df.reset_index(drop=True),
        test_df.reset_index(drop=True),
    )


def prepare_datasets(
    raw_path: Path = RAW_DATA_PATH,
    processed_dir: Path = PROCESSED_DIR,
    n_samples: int = 1800,
    drift_samples: int = 400,
    seed: int = 42,
) -> dict[str, Path]:
    """Generate raw dataset, Feast offline parquet, train/val/test splits, and drift batch."""
    raw_path.parent.mkdir(parents=True, exist_ok=True)
    processed_dir.mkdir(parents=True, exist_ok=True)

    df = generate_selia_leads_dataset(n_samples=n_samples, seed=seed, drift=False)
    df.to_csv(raw_path, index=False)

    train_df, val_df, test_df = split_train_val_test(df, seed=seed)
    train_path = processed_dir / TRAIN_PATH.name
    val_path = processed_dir / VAL_PATH.name
    test_path = processed_dir / TEST_PATH.name
    feast_path = processed_dir / FEAST_OFFLINE_PATH.name
    drift_path = processed_dir / DRIFT_BATCH_PATH.name

    train_df.to_parquet(train_path, index=False)
    val_df.to_parquet(val_path, index=False)
    test_df.to_parquet(test_path, index=False)

    # Feast offline store table (features + entity key + event_timestamp, without target)
    feast_df = df.drop(columns=[TARGET_COLUMN]).copy()
    feast_df["created_timestamp"] = feast_df["event_timestamp"]
    feast_df.to_parquet(feast_path, index=False)

    drift_df = generate_selia_leads_dataset(n_samples=drift_samples, seed=seed + 99, drift=True)
    drift_df.to_parquet(drift_path, index=False)

    return {
        "raw": raw_path,
        "train": train_path,
        "val": val_path,
        "test": test_path,
        "feast_offline": feast_path,
        "drift_batch": drift_path,
    }


if __name__ == "__main__":
    outputs = prepare_datasets()
    for name, path in outputs.items():
        print(f"[prepare] {name}: {path}")
