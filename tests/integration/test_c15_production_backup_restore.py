"""
Local production backup and restore, through the same functions as backup.ps1, restore.ps1 and
the automatic backup in deploy.ps1.

Found by the C15 rollback drill: those commands never worked. They gave pg_backup.py no database
address, and the production database publishes no host port, so every deployment over a running
stack was refused. The queries now run inside the database container. Runs on the isolated TEST
stack only (its container stands in for selia-prod-postgres).
"""
import argparse
import importlib.util
import os
import secrets
import sys
import uuid
from pathlib import Path

import pytest

from tests.pg_target import PG_DB

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import pg_backup  # noqa: E402

CONTAINER = "selia-test-postgres"
pytestmark = pytest.mark.skipif("SELIA_TEST_PG_PORT" not in os.environ, reason="needs the isolated TEST stack")


@pytest.fixture
def prod(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("selia_local", ROOT / "scripts" / "local" / "selia_local.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["selia_local"] = mod   # dataclasses resolve their module through sys.modules
    spec.loader.exec_module(mod)
    env = tmp_path / "prod.env"
    env.write_text(f"POSTGRES_DB={PG_DB}\nBACKUP_ENCRYPTION_KEY={secrets.token_hex(32)}\n", encoding="utf-8")
    monkeypatch.setattr(mod, "PROD_ENV", env)
    monkeypatch.setattr(mod, "PROD_PG", CONTAINER)
    monkeypatch.setattr(mod, "PROD_BACKUPS", tmp_path / "backups")
    monkeypatch.delenv("BACKUP_ADMIN_URL", raising=False)
    return mod, tmp_path / "backups"


def test_backup_and_restore_work_without_a_published_database_port(prod):
    mod, out = prod
    assert mod.backup(None) == 0
    [dump] = out.glob("*.dump.enc")
    assert dump.read_bytes().startswith(pg_backup.MAGIC)
    source, target = f"docker://postgres@{CONTAINER}/{PG_DB}", f"c15_restore_{uuid.uuid4().hex[:8]}"
    try:
        assert mod.restore(argparse.Namespace(file=str(dump), target_db=target)) == 0
        restored = f"docker://postgres@{CONTAINER}/{target}"
        assert pg_backup.security_catalog(restored) == pg_backup.security_catalog(source)
        assert set(pg_backup.table_counts(restored)) == set(pg_backup.table_counts(source))
        assert pg_backup.security_catalog(restored)["rls_forced_tables"] > 50
        # A second restore into the same name must be refused, never overwrite.
        assert mod.restore(argparse.Namespace(file=str(dump), target_db=target)) != 0
    finally:
        pg_backup._query(f"docker://postgres@{CONTAINER}/postgres", f'DROP DATABASE IF EXISTS "{target}" WITH (FORCE)')


def test_failed_query_and_unsafe_database_name_are_errors():
    with pytest.raises(pg_backup.BackupError):
        pg_backup._query(f"docker://postgres@{CONTAINER}/{PG_DB}", "SELECT * FROM no_such_table")
    with pytest.raises(pg_backup.BackupError, match="letters, digits"):
        pg_backup.restore(ROOT / "x", "docker://postgres@unused/postgres", 'x"; DROP DATABASE y', "postgres", b"", "unused")
