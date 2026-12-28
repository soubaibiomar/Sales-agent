"""SQLite prediction history and delayed ground-truth storage ledger.

Hardened for multi-tenant isolation, idempotent prediction logging,
concurrent multi-worker writes (SQLite WAL mode + busy_timeout),
and unified support across lead_scoring, sales_forecasting, and customer_churn.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from selia_mlops.config import PREDICTIONS_DB_PATH

TABLE_SQL = """
CREATE TABLE IF NOT EXISTS prediction_history (
    prediction_id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    tenant_id TEXT NOT NULL DEFAULT 'tenant-atlas',
    task_type TEXT NOT NULL DEFAULT 'lead_scoring',
    idempotency_key TEXT,
    lead_id TEXT,
    model_name TEXT NOT NULL,
    model_version TEXT NOT NULL,
    algorithm TEXT NOT NULL,
    feature_source TEXT NOT NULL,
    features_json TEXT NOT NULL,
    predicted_label INTEGER,
    probability REAL,
    predicted_value REAL,
    latency_ms REAL NOT NULL,
    actual_label INTEGER,
    actual_value REAL,
    ground_truth_at TEXT
);
"""

INDEX_SQL = """
CREATE INDEX IF NOT EXISTS idx_pred_tenant_created ON prediction_history(tenant_id, created_at);
CREATE INDEX IF NOT EXISTS idx_pred_tenant_task ON prediction_history(tenant_id, task_type);
CREATE INDEX IF NOT EXISTS idx_pred_lead_id ON prediction_history(tenant_id, lead_id);
CREATE INDEX IF NOT EXISTS idx_pred_model_ver ON prediction_history(tenant_id, model_version);
CREATE UNIQUE INDEX IF NOT EXISTS uq_pred_tenant_idempotency
    ON prediction_history(tenant_id, idempotency_key)
    WHERE idempotency_key IS NOT NULL;
"""


class PredictionStore:
    """Thread- and process-safe SQLite store (WAL mode) for tenant-scoped prediction history."""

    def __init__(self, db_path: Path = PREDICTIONS_DB_PATH) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA busy_timeout=5000;")
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(TABLE_SQL)
            # Additive schema migration preserving pre-existing lead_scoring rows
            cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(prediction_history)").fetchall()
            }
            if "tenant_id" not in cols:
                conn.execute(
                    "ALTER TABLE prediction_history ADD COLUMN tenant_id TEXT NOT NULL DEFAULT 'tenant-atlas'"
                )
            if "task_type" not in cols:
                conn.execute(
                    "ALTER TABLE prediction_history ADD COLUMN task_type TEXT NOT NULL DEFAULT 'lead_scoring'"
                )
            if "idempotency_key" not in cols:
                conn.execute("ALTER TABLE prediction_history ADD COLUMN idempotency_key TEXT")
            if "predicted_value" not in cols:
                conn.execute("ALTER TABLE prediction_history ADD COLUMN predicted_value REAL")
            if "actual_value" not in cols:
                conn.execute("ALTER TABLE prediction_history ADD COLUMN actual_value REAL")
            conn.executescript(INDEX_SQL)

    def get_by_idempotency_key(
        self, tenant_id: str, idempotency_key: str
    ) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM prediction_history
                WHERE tenant_id = ? AND idempotency_key = ?
                """,
                (tenant_id, idempotency_key),
            ).fetchone()
        if row is None:
            return None
        item = dict(row)
        item["features"] = json.loads(item.pop("features_json"))
        return item

    def log_prediction(
        self,
        *,
        lead_id: str | None,
        model_name: str,
        model_version: str,
        algorithm: str,
        feature_source: str,
        features: dict[str, Any],
        latency_ms: float,
        predicted_label: int | None = None,
        probability: float | None = None,
        predicted_value: float | None = None,
        task_type: str = "lead_scoring",
        tenant_id: str = "tenant-atlas",
        idempotency_key: str | None = None,
        prediction_id: str | None = None,
    ) -> str:
        if idempotency_key:
            existing = self.get_by_idempotency_key(tenant_id, idempotency_key)
            if existing is not None:
                return str(existing["prediction_id"])

        pid = prediction_id or f"pred-{uuid.uuid4().hex[:12]}"
        now = datetime.now(timezone.utc).isoformat()
        # Preserve legacy NOT NULL compatibility on older SQLite files for predicted_label/probability
        stored_label = int(predicted_label) if predicted_label is not None else 0
        stored_prob = float(probability) if probability is not None else 0.0
        with self._connect() as conn:
            try:
                conn.execute(
                    """
                    INSERT INTO prediction_history (
                        prediction_id, created_at, tenant_id, task_type, idempotency_key,
                        lead_id, model_name, model_version, algorithm, feature_source,
                        features_json, predicted_label, probability, predicted_value, latency_ms
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        pid,
                        now,
                        tenant_id,
                        task_type,
                        idempotency_key,
                        lead_id,
                        model_name,
                        str(model_version),
                        algorithm,
                        feature_source,
                        json.dumps(features),
                        stored_label,
                        stored_prob,
                        float(predicted_value) if predicted_value is not None else None,
                        float(latency_ms),
                    ),
                )
            except sqlite3.IntegrityError:
                if idempotency_key:
                    existing = self.get_by_idempotency_key(tenant_id, idempotency_key)
                    if existing is not None:
                        return str(existing["prediction_id"])
                raise
        return pid

    def record_ground_truth(
        self,
        *,
        actual_label: int | None = None,
        actual_value: float | None = None,
        prediction_id: str | None = None,
        lead_id: str | None = None,
        tenant_id: str | None = None,
    ) -> int:
        """Attach delayed ground truth (classification label or regression value) scoped to ``tenant_id``."""
        if not prediction_id and not lead_id:
            raise ValueError("Either prediction_id or lead_id must be provided.")
        if actual_label is None and actual_value is None:
            raise ValueError("Either actual_label or actual_value must be provided.")
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            if prediction_id:
                sql = """
                    UPDATE prediction_history
                    SET actual_label = COALESCE(?, actual_label),
                        actual_value = COALESCE(?, actual_value),
                        ground_truth_at = ?
                    WHERE prediction_id = ?
                """
                params: list[Any] = [
                    int(actual_label) if actual_label is not None else None,
                    float(actual_value) if actual_value is not None else None,
                    now,
                    prediction_id,
                ]
                if tenant_id:
                    sql += " AND tenant_id = ?"
                    params.append(tenant_id)
                cur = conn.execute(sql, params)
            else:
                sql = """
                    UPDATE prediction_history
                    SET actual_label = COALESCE(?, actual_label),
                        actual_value = COALESCE(?, actual_value),
                        ground_truth_at = ?
                    WHERE lead_id = ? AND ground_truth_at IS NULL
                """
                params = [
                    int(actual_label) if actual_label is not None else None,
                    float(actual_value) if actual_value is not None else None,
                    now,
                    lead_id,
                ]
                if tenant_id:
                    sql += " AND tenant_id = ?"
                    params.append(tenant_id)
                cur = conn.execute(sql, params)
            return int(cur.rowcount)

    def list_predictions(
        self,
        limit: int = 50,
        tenant_id: str | None = None,
        task_type: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if tenant_id:
            clauses.append("tenant_id = ?")
            params.append(tenant_id)
        if task_type:
            clauses.append("task_type = ?")
            params.append(task_type)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(limit)
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM prediction_history {where_sql} ORDER BY created_at DESC LIMIT ?",
                params,
            ).fetchall()
        results: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            item["features"] = json.loads(item.pop("features_json"))
            results.append(item)
        return results

    def fetch_labeled_predictions(
        self,
        model_version: str | None = None,
        tenant_id: str | None = None,
        task_type: str = "lead_scoring",
    ) -> list[dict[str, Any]]:
        if task_type == "sales_forecasting":
            clauses = ["actual_value IS NOT NULL", "task_type = ?"]
        else:
            clauses = ["actual_label IS NOT NULL", "task_type = ?"]
        params: list[Any] = [task_type]
        if model_version is not None:
            clauses.append("model_version = ?")
            params.append(str(model_version))
        if tenant_id is not None:
            clauses.append("tenant_id = ?")
            params.append(tenant_id)
        where_sql = " AND ".join(clauses)
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM prediction_history WHERE {where_sql} ORDER BY created_at ASC",
                params,
            ).fetchall()
        return [dict(r) for r in rows]
