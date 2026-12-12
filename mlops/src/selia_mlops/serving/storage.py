"""SQLite prediction history and delayed ground-truth storage ledger."""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from selia_mlops.config import PREDICTIONS_DB_PATH

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS prediction_history (
    prediction_id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    lead_id TEXT,
    model_name TEXT NOT NULL,
    model_version TEXT NOT NULL,
    algorithm TEXT NOT NULL,
    feature_source TEXT NOT NULL,
    features_json TEXT NOT NULL,
    predicted_label INTEGER NOT NULL,
    probability REAL NOT NULL,
    latency_ms REAL NOT NULL,
    actual_label INTEGER,
    ground_truth_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_pred_lead_id ON prediction_history(lead_id);
CREATE INDEX IF NOT EXISTS idx_pred_created_at ON prediction_history(created_at);
CREATE INDEX IF NOT EXISTS idx_pred_model_ver ON prediction_history(model_version);
"""


class PredictionStore:
    """Thread-safe SQLite store for predictions and delayed ground-truth outcomes."""

    def __init__(self, db_path: Path = PREDICTIONS_DB_PATH) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(SCHEMA_SQL)

    def log_prediction(
        self,
        *,
        lead_id: str | None,
        model_name: str,
        model_version: str,
        algorithm: str,
        feature_source: str,
        features: dict[str, Any],
        predicted_label: int,
        probability: float,
        latency_ms: float,
        prediction_id: str | None = None,
    ) -> str:
        pid = prediction_id or f"pred-{uuid.uuid4().hex[:12]}"
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO prediction_history (
                    prediction_id, created_at, lead_id, model_name, model_version,
                    algorithm, feature_source, features_json, predicted_label,
                    probability, latency_ms
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    pid,
                    now,
                    lead_id,
                    model_name,
                    str(model_version),
                    algorithm,
                    feature_source,
                    json.dumps(features),
                    int(predicted_label),
                    float(probability),
                    float(latency_ms),
                ),
            )
        return pid

    def record_ground_truth(
        self,
        *,
        actual_label: int,
        prediction_id: str | None = None,
        lead_id: str | None = None,
    ) -> int:
        """Attach a delayed ground-truth outcome by ``prediction_id`` or ``lead_id``."""
        if not prediction_id and not lead_id:
            raise ValueError("Either prediction_id or lead_id must be provided.")
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            if prediction_id:
                cur = conn.execute(
                    """
                    UPDATE prediction_history
                    SET actual_label = ?, ground_truth_at = ?
                    WHERE prediction_id = ?
                    """,
                    (int(actual_label), now, prediction_id),
                )
            else:
                cur = conn.execute(
                    """
                    UPDATE prediction_history
                    SET actual_label = ?, ground_truth_at = ?
                    WHERE lead_id = ? AND actual_label IS NULL
                    """,
                    (int(actual_label), now, lead_id),
                )
            return int(cur.rowcount)

    def list_predictions(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM prediction_history
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        results: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            item["features"] = json.loads(item.pop("features_json"))
            results.append(item)
        return results

    def fetch_labeled_predictions(
        self, model_version: str | None = None
    ) -> list[dict[str, Any]]:
        with self._connect() as conn:
            if model_version is not None:
                rows = conn.execute(
                    """
                    SELECT * FROM prediction_history
                    WHERE actual_label IS NOT NULL AND model_version = ?
                    ORDER BY created_at ASC
                    """,
                    (str(model_version),),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM prediction_history
                    WHERE actual_label IS NOT NULL
                    ORDER BY created_at ASC
                    """
                ).fetchall()
        return [dict(r) for r in rows]
