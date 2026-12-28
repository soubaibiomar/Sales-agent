"""C13: apply migration 028 up -> down -> up on the dev PostgreSQL (owner connection) and verify each state.

Dev-only defaults (the committed development credentials used by tests/pg_target.py). Prints a JSON summary.
Like the 024-027 cycles, the dev database's schema_migrations ledger is not written here (it stops at 023 on
this dev database); the forward runner records 028 when it applies it on a managed database.
    .venv/Scripts/python.exe -m scripts.c13.migration_028_cycle
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import psycopg

from tests.pg_target import PG_TARGET

ROOT = Path(__file__).resolve().parents[2]
UP = ROOT / "src/backend/migrations/028_external_provider_lifecycle.sql"
DOWN = ROOT / "src/backend/migrations/rollback/028_external_provider_lifecycle.down.sql"
ADMIN = os.environ.get("C13_ADMIN_PG_URL", f"postgresql://postgres:postgres_dev_password_change_in_prod@{PG_TARGET}")
LOG_COLS = ("outbox_event_id", "provider_name", "provider_message_id", "provider_status",
            "delivered_at", "read_at", "failed_at")


def state(c: psycopg.Connection) -> dict:
    exists = c.execute("SELECT to_regclass('notification_opt_outs')").fetchone()[0] is not None
    row = {"opt_outs_table": exists}
    if exists:
        rls, forced = c.execute(
            "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname='notification_opt_outs'").fetchone()
        row.update(rls=rls, forced=forced,
                   policies=[p for (p,) in c.execute(
                       "SELECT policyname FROM pg_policies WHERE tablename='notification_opt_outs'")],
                   app_privileges=sorted(p for (p,) in c.execute(
                       "SELECT privilege_type FROM information_schema.role_table_grants "
                       "WHERE table_name='notification_opt_outs' AND grantee='sales_app_user'")))
    cols = {r[0] for r in c.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_name='notification_logs'")}
    row["notification_log_columns"] = sorted(set(LOG_COLS) & cols)
    row["outbox_columns"] = sorted({r[0] for r in c.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_name='outbox_events' "
        "AND column_name IN ('provider_name','provider_message_id')")})
    row["status_default"] = c.execute(
        "SELECT column_default FROM information_schema.columns WHERE table_name='notification_logs' "
        "AND column_name='status'").fetchone()[0]
    check = c.execute("SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname='chk_notif_log_status'").fetchone()
    row["status_check_allows_lifecycle"] = bool(check) and all(x in check[0] for x in ("'QUEUED'", "'READ'", "'BOUNCED'"))
    return row


def main() -> None:
    steps = []
    with psycopg.connect(ADMIN, autocommit=True) as c:
        before = state(c)
        steps.append({"step": "before", **before})
        if before["opt_outs_table"]:  # already applied by an earlier run: start the cycle from the pre-028 schema
            c.execute(DOWN.read_text(encoding="utf-8"))
            steps.append({"step": "reset_to_pre_028", **state(c)})
        with c.transaction():
            c.execute(UP.read_text(encoding="utf-8"))
        steps.append({"step": "up", **state(c)})
        c.execute(DOWN.read_text(encoding="utf-8"))
        steps.append({"step": "down", **state(c)})
        with c.transaction():
            c.execute(UP.read_text(encoding="utf-8"))
        steps.append({"step": "up_again", **state(c)})
    up_ok = lambda s: (s["opt_outs_table"] and s["forced"] and len(s["notification_log_columns"]) == len(LOG_COLS)
                       and len(s["outbox_columns"]) == 2 and "QUEUED" in (s["status_default"] or "")
                       and s["app_privileges"] == ["INSERT", "SELECT"] and s["status_check_allows_lifecycle"])
    by = {s["step"]: s for s in steps}
    down = by["down"]
    ok = (up_ok(by["up"]) and up_ok(by["up_again"]) and not down["opt_outs_table"]
          and not down["notification_log_columns"] and not down["outbox_columns"]
          and "PENDING" in (down["status_default"] or "") and not down["status_check_allows_lifecycle"])
    print(json.dumps({"target": PG_TARGET, "cycle_ok": ok, "steps": steps}, indent=2, default=str))
    raise SystemExit(0 if ok else 1)


if __name__ == "__main__":
    main()
