"""
Upgrades a throwaway database from schema 031 to the newest migration on the isolated TEST PostgreSQL,
with a row written before the upgrade, then rolls 033 and 032 back and applies them again.

    .venv/Scripts/python.exe scripts/c16/migration_upgrade_check.py --report <json>
"""
import argparse
import json
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import psycopg

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts" / "local")]
from selia_local import load_env_file  # noqa: E402
from src.backend.migrations import runner  # noqa: E402

DB = "c16_upgrade_check"
ROW = "SELECT id, grand_total_cents, site_id FROM sales_orders"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--report", type=Path, required=True)
    a = ap.parse_args()
    # Only ever the loopback TEST instance; its credentials come from infra/selia-test.env.
    base = f"postgresql://postgres:{load_env_file(ROOT / 'infra' / 'selia-test.env')['POSTGRES_PASSWORD']}@127.0.0.1:55432/"
    files = sorted(runner.MIGRATIONS_DIR.glob("[0-9][0-9][0-9]_*.sql"))
    numbers = [int(f.name[:3]) for f in files]

    def query(sql, db=DB):
        with psycopg.connect(base + db, autocommit=True) as c:
            cur = c.execute(sql)
            return cur.fetchall() if cur.description else None

    def applied():
        return query("SELECT count(*), max(version) FROM schema_migrations")[0]

    def migrate(directory):
        runner.migrate(base + DB, directory=Path(directory), log=lambda *_: None)

    query(f"DROP DATABASE IF EXISTS {DB}", "postgres")
    query(f"CREATE DATABASE {DB}", "postgres")
    try:
        with tempfile.TemporaryDirectory() as tmp:
            for f in files:
                if int(f.name[:3]) <= 31:
                    shutil.copy(f, tmp)
            migrate(tmp)
        at_031 = applied()
        query("INSERT INTO tenants(id,name,slug) VALUES('t1','t1','t1')")
        query("INSERT INTO sales_orders(id,tenant_id,order_number,grand_total_cents,terms_hash) VALUES('o1','t1','SO-1',100,'h')")
        migrate(runner.MIGRATIONS_DIR)
        upgraded, kept = applied(), query(ROW)
        for v in ("033", "032"):
            query(next((runner.MIGRATIONS_DIR / "rollback").glob(f"{v}_*.down.sql")).read_text(encoding="utf-8"))
            query(f"DELETE FROM schema_migrations WHERE version = '{v}'")
        rolled_back = applied()
        migrate(runner.MIGRATIONS_DIR)
        again = applied()
    finally:
        query(f"DROP DATABASE IF EXISTS {DB} WITH (FORCE)", "postgres")
    full = (len(files), files[-1].name[:3])
    checks = {"numbers_contiguous_from_000": numbers == list(range(len(files))), "started_at_031": at_031 == (32, "031"), "upgraded_to_newest": upgraded == full,
              "existing_row_kept": kept == [("o1", 100, None)], "rolled_back_to_031": rolled_back == (32, "031"), "applied_again": again == full}
    rep = {"check": "migration upgrade from 031", "time_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "files": len(files),
           "newest": files[-1].name, "checks": checks, "result": "PASS" if all(checks.values()) else "FAIL"}
    a.report.parent.mkdir(parents=True, exist_ok=True)
    a.report.write_text(json.dumps(rep, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps(rep))
    return 0 if rep["result"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
