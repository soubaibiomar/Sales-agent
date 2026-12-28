"""C12: apply migration 027 up -> down -> up on the dev PostgreSQL (owner connection) and verify each state.

Dev-only defaults (the committed development credentials used by tests/pg_target.py). Prints a JSON summary.
    .venv/Scripts/python.exe -m scripts.c12.migration_027_cycle
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import psycopg

from tests.pg_target import PG_TARGET

ROOT = Path(__file__).resolve().parents[2]
UP = ROOT / "src/backend/migrations/027_commercial_ml_governance.sql"
DOWN = ROOT / "src/backend/migrations/rollback/027_commercial_ml_governance.down.sql"
ADMIN = os.environ.get("C12_ADMIN_PG_URL", f"postgresql://postgres:postgres_dev_password_change_in_prod@{PG_TARGET}")
TABLES = ("tenant_ml_governance", "commercial_ml_runs")


def state(c: psycopg.Connection) -> dict:
    out = {}
    for t in TABLES:
        exists = c.execute("SELECT to_regclass(%s)", (t,)).fetchone()[0] is not None
        row = {"exists": exists}
        if exists:
            rls, forced = c.execute("SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname=%s", (t,)).fetchone()
            row.update(rls=rls, forced=forced,
                       policies=[p for (p,) in c.execute("SELECT policyname FROM pg_policies WHERE tablename=%s", (t,))],
                       app_privileges=sorted(p for (p,) in c.execute(
                           "SELECT privilege_type FROM information_schema.role_table_grants "
                           "WHERE table_name=%s AND grantee='sales_app_user'", (t,))))
        out[t] = row
    return out


def main() -> None:
    steps = []
    with psycopg.connect(ADMIN, autocommit=True) as c:
        steps.append({"step": "before", **state(c)})
        with c.transaction():
            c.execute(UP.read_text(encoding="utf-8"))
        steps.append({"step": "up", **state(c)})
        c.execute(DOWN.read_text(encoding="utf-8"))
        steps.append({"step": "down", **state(c)})
        with c.transaction():
            c.execute(UP.read_text(encoding="utf-8"))
        steps.append({"step": "up_again", **state(c)})
    ok = (all(steps[1][t]["exists"] and steps[1][t]["forced"] for t in TABLES)
          and not any(steps[2][t]["exists"] for t in TABLES)
          and all(steps[3][t]["exists"] and steps[3][t]["forced"] for t in TABLES))
    print(json.dumps({"target": PG_TARGET, "cycle_ok": ok, "steps": steps}, indent=2))
    raise SystemExit(0 if ok else 1)


if __name__ == "__main__":
    main()
