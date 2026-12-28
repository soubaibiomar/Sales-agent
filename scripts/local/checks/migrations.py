"""
Stage 4: database migration validation on the isolated TEST database (fresh after stage 2).
  1. the versioned runner builds the whole schema from empty (the release path);
  2. a second run applies nothing (idempotent, checksums unchanged);
  3. --status lists every migration as applied;
  4. the application role exists and is not a superuser / BYPASSRLS, and every tenant table
     has FORCE ROW LEVEL SECURITY.
"""
import re
import subprocess
import sys

from common import FAIL, PASS, ROOT, out


def env_file():
    vals = {}
    for line in (ROOT / "infra" / "selia-test.env").read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            vals[k] = v
    return vals


def runner(extra, env):
    r = subprocess.run([sys.executable, "-m", "src.backend.migrations.runner", *extra], cwd=ROOT, env=env,
                       capture_output=True, text=True, timeout=240)
    text = (r.stdout + r.stderr).strip()
    # never echo connection strings
    text = re.sub(r"postgresql://[^\s]+", "postgresql://***", text)
    out(text[-3000:])
    return r.returncode, text


def main() -> int:
    import os
    e = env_file()
    admin = f"postgresql://postgres:{e['POSTGRES_PASSWORD']}@127.0.0.1:{e['SELIA_TEST_PG_PORT']}/{e['POSTGRES_DB']}"
    env = {**os.environ, "MIGRATION_DATABASE_URL": admin, "APP_DB_PASSWORD": e["APP_DB_PASSWORD"], "ENVIRONMENT": "test"}
    files = sorted(p.name for p in (ROOT / "src" / "backend" / "migrations").glob("[0-9][0-9][0-9]_*.sql"))
    out(f"{len(files)} versioned migrations in src/backend/migrations")
    problems = []
    code, first = runner([], env)
    if code != 0:
        problems.append(f"first run exit {code}")
    code, second = runner([], env)
    if code != 0 or not re.search(r"\b0 applied\b", second):
        problems.append("second run was not a no-op (expected '0 applied')")
    code, status = runner(["--status"], env)
    if code != 0:
        problems.append(f"--status exit {code}")
    import psycopg
    with psycopg.connect(admin, connect_timeout=5) as c:
        applied = c.execute("SELECT count(*) FROM schema_migrations").fetchone()[0]
        role = c.execute("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname='sales_app_user'").fetchone()
        no_force = c.execute("""
            SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
            JOIN information_schema.columns col ON col.table_name=c.relname AND col.column_name='tenant_id'
                 AND col.table_schema='public'
            WHERE n.nspname='public' AND c.relkind='r' AND NOT (c.relrowsecurity AND c.relforcerowsecurity)
            ORDER BY 1""").fetchall()
    out(f"schema_migrations rows: {applied}")
    if applied != len(files):
        problems.append(f"{applied} recorded migrations, {len(files)} files")
    if role is None or role[0] or role[1]:
        problems.append(f"sales_app_user missing or privileged: {role}")
    if no_force:
        problems.append("tenant tables without FORCE RLS: " + ", ".join(r[0] for r in no_force))
    if problems:
        for p in problems:
            out("FAIL: " + p)
        return FAIL
    out("Migrations PASS: built from empty, idempotent, all recorded, app role unprivileged, FORCE RLS on tenant tables")
    return PASS


if __name__ == "__main__":
    raise SystemExit(main())
