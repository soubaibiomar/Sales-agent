"""Hermetic set-up for the commercial package tests (run with mlops/.venv): a throw-away SQLite MLflow registry and
prediction store per session, so neither the academic nor the commercial live state is ever touched."""
import os
import sys
import tempfile
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="c12-commercial-tests-"))
os.environ["MLOPS_PREDICTIONS_DB"] = str(_TMP / "predictions.db")
os.environ["MLFLOW_TRACKING_URI"] = f"sqlite:///{(_TMP / 'mlflow.db').as_posix()}"
os.environ["COMM_ML_TENANT_KEY_SECRET"] = "unit-test-tenant-secret"   # test-only value, not a credential
os.environ["MLOPS_ADMIN_API_KEY"] = "unit-test-admin"                  # test-only value, not a credential
os.environ.pop("MLOPS_API_KEY", None)
os.environ.pop("MLOPS_TENANT_API_KEYS", None)
os.chdir(_TMP)  # MLflow's default artifact root (./mlruns) lands in the temp dir
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
