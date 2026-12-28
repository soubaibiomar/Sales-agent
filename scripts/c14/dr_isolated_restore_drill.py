"""
C14: encrypted backup of the dev database (schema 028) restored into a brand-new, isolated, disposable PostgreSQL
container (separate container, separate port, separate data directory: not a second database on the same server).

Steps (all timed):
  1. seed a marker tenant with known rows (tenant, users, accounts, notification_opt_outs) and checksum them;
  2. AES-256-GCM encrypted backup with scripts/pg_backup.py (SAIBK2), with an ephemeral random key held only in
     memory for this drill (never written to disk or printed);
  3. start postgres:16-alpine (same major version as dev) on a free 127.0.0.1 port, create the application role the
     schema's grants and policies name (roles are cluster objects, not in pg_dump: the bootstrap recreates them);
  4. decrypt + pg_restore into it (checksum verified first, restore never overwrites);
  5. verify: per-table row counts, migration 024-028 signature objects, FORCE RLS + policy counts equal to the
     source, the marker rows' checksum, and RLS really applied (as sales_app_user: 0 marker rows without a tenant
     binding, all of them with it);
  6. negative checks: wrong key, tampered and truncated files are refused;
  7. destroy the container, delete the backup files and the marker tenant.

RTO here = backup + decrypt/restore + verify wall time on this host. RPO is NOT measured: with nightly logical
dumps and no WAL archiving / point-in-time recovery, the worst-case data loss equals the backup interval.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import psycopg

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import pg_backup  # noqa: E402

SRC_ADMIN = "postgresql://postgres:postgres_dev_password_change_in_prod@127.0.0.1:5432"
DB = "sales_ai_db"
IMAGE = "postgres:16-alpine"
SRC_CONTAINER = os.environ.get("SELIA_PG_CONTAINER", "selia-postgres")  # docker-compose.canonical.yml


def free_port() -> int:
    """A port nobody holds: a fixed one collides with other projects' test databases on this host."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


PORT = int(os.environ.get("SELIA_DR_PORT") or free_port())
NAME = f"selia-c14-dr-restore-{uuid.uuid4().hex[:6]}"
DR_PW = uuid.uuid4().hex  # disposable container only, never persisted
APP_PW = "sales_app_dev_password"  # the dev role's documented dev password (docker-compose / .env.example)
DST_ADMIN = f"postgresql://postgres:{DR_PW}@127.0.0.1:{PORT}"
OUT = ROOT / "evidence" / "commercial" / "c14_engineering_acceptance" / "dr_isolated_restore.json"
RUN = uuid.uuid4().hex[:8]
MARK = f"t-c14dr-{RUN}"
SIGNATURES = {
    "024": ("table", "tenant_telephony_configs"),
    "025": ("table", "tenant_sales_playbook_versions"),
    "026": ("column", "tenant_telephony_configs.ivr_language_map"),
    "027": ("table", "commercial_ml_runs"),
    "028": ("table", "notification_opt_outs"),
    "028b": ("column", "notification_logs.provider_message_id"),
}


def sh(*cmd: str, check: bool = True, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(list(cmd), capture_output=True, text=True, check=check, env=env)


def seed_marker() -> None:
    with psycopg.connect(f"{SRC_ADMIN}/{DB}", autocommit=True) as c:
        c.execute("INSERT INTO tenants (id, name, slug, is_active, created_at, updated_at) VALUES (%s,'C14 DR marker',%s,true,now(),now())",
                  (MARK, MARK))
        for i in range(25):
            c.execute("INSERT INTO users (id, tenant_id, email, hashed_password, full_name, is_active) VALUES (%s,%s,%s,'!none',%s,true)",
                      (f"u-c14dr-{RUN}-{i:02d}", MARK, f"dr{i:02d}-{RUN}@marker.test", f"DR marker {i:02d}"))
            c.execute("INSERT INTO accounts (id, tenant_id, name) VALUES (%s,%s,%s)",
                      (f"a-c14dr-{RUN}-{i:02d}", MARK, f"DR marker account {i:02d}"))


def marker_digest(url: str) -> dict:
    with psycopg.connect(url) as c:
        out = {}
        for tb, cols in (("users", "id, email, full_name"), ("accounts", "id, name")):
            rows = c.execute(f"SELECT {cols} FROM {tb} WHERE tenant_id = %s ORDER BY id", (MARK,)).fetchall()
            out[tb] = {"rows": len(rows), "sha256": hashlib.sha256(json.dumps(rows).encode()).hexdigest()}
        return out


def signatures(url: str) -> dict:
    with psycopg.connect(url) as c:
        res = {}
        for mig, (kind, name) in SIGNATURES.items():
            if kind == "table":
                ok = c.execute("SELECT to_regclass(%s) IS NOT NULL", (f"public.{name}",)).fetchone()[0]
            else:
                t, col = name.split(".")
                ok = bool(c.execute("SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name=%s "
                                    "AND column_name=%s", (t, col)).fetchone())
            res[mig] = ok
        return res


def main() -> int:
    ev = {"generated_at": datetime.now(timezone.utc).isoformat(),
          "commit_base": sh("git", "rev-parse", "--short", "HEAD").stdout.strip(),
          "source": f"dev PostgreSQL container {SRC_CONTAINER} ({DB})",
          "target": f"isolated disposable container {NAME} ({IMAGE}) on 127.0.0.1:{PORT}",
          "encryption": "AES-256-GCM (SAIBK2, 1 MiB chunks), ephemeral in-memory key for this drill",
          "checks": {}}
    key = os.urandom(32)
    work = Path(tempfile.mkdtemp(prefix="c14dr-"))  # outside the repository (F-22)
    started = None
    try:
        seed_marker()
        src_marker = marker_digest(f"{SRC_ADMIN}/{DB}")
        src_sec = pg_backup.security_catalog(f"{SRC_ADMIN}/{DB}")
        src_sig = signatures(f"{SRC_ADMIN}/{DB}")

        t0 = time.perf_counter()
        m = pg_backup.backup(f"{SRC_ADMIN}/{DB}", DB, "postgres", work, key, SRC_CONTAINER)
        t_backup = time.perf_counter() - t0
        src_counts = pg_backup.table_counts(f"{SRC_ADMIN}/{DB}")  # after the dump (dev is quiet)

        t1 = time.perf_counter()
        started = True  # before the call: a failed `docker run` can still leave a created container behind
        # the password goes through the environment, never the command line (which ends up in error messages)
        sh("docker", "run", "-d", "--name", NAME, "-e", "POSTGRES_PASSWORD", "-p", f"127.0.0.1:{PORT}:5432",
           "--memory", "512m", IMAGE, env={**os.environ, "POSTGRES_PASSWORD": DR_PW})
        for _ in range(120):
            if sh("docker", "exec", NAME, "pg_isready", "-U", "postgres", check=False).returncode == 0:
                try:
                    with psycopg.connect(f"{DST_ADMIN}/postgres", connect_timeout=2):
                        break
                except psycopg.OperationalError:
                    pass
            time.sleep(0.5)
        t_container = time.perf_counter() - t1
        with psycopg.connect(f"{DST_ADMIN}/postgres", autocommit=True) as c:
            c.execute(f"CREATE ROLE sales_app_user LOGIN PASSWORD '{APP_PW}' NOSUPERUSER NOBYPASSRLS")

        t2 = time.perf_counter()
        pg_backup.restore(Path(m["path"]), f"{DST_ADMIN}/postgres", DB, "postgres", key, NAME)
        t_restore = time.perf_counter() - t2

        t3 = time.perf_counter()
        dst = f"{DST_ADMIN}/{DB}"
        dst_counts = pg_backup.table_counts(dst)
        mism = {t: (src_counts.get(t), dst_counts.get(t)) for t in set(src_counts) | set(dst_counts)
                if src_counts.get(t) != dst_counts.get(t)}
        dst_sec = pg_backup.security_catalog(dst)
        dst_sig = signatures(dst)
        dst_marker = marker_digest(dst)
        app = f"postgresql://sales_app_user:{APP_PW}@127.0.0.1:{PORT}/{DB}"
        with psycopg.connect(app) as c:
            unbound = c.execute("SELECT count(*) FROM users WHERE tenant_id = %s", (MARK,)).fetchone()[0]
            c.execute("SELECT set_config('app.current_tenant_id', %s, true)", (MARK,))
            bound = c.execute("SELECT count(*) FROM users WHERE tenant_id = %s", (MARK,)).fetchone()[0]
            other = c.execute("SELECT count(*) FROM users WHERE tenant_id <> %s", (MARK,)).fetchone()[0]
        t_verify = time.perf_counter() - t3

        # negative checks (same as pg_backup drill)
        neg = {}
        for label, mutate, k in (("wrong_key_rejected", None, os.urandom(32)),
                                 ("tamper_rejected", "flip", key), ("truncation_rejected", "cut", key)):
            p = Path(m["path"])
            if mutate:
                data = bytearray(p.read_bytes())
                if mutate == "flip":
                    data[len(data) // 2] ^= 1
                else:
                    data = data[:-100]
                p = work / f"neg_{label}.enc"
                p.write_bytes(bytes(data))
            try:
                with open(p, "rb") as f, open(os.devnull, "wb") as null:
                    pg_backup.decrypt_stream(f, null, k)
                neg[label] = False
            except pg_backup.BackupError:
                neg[label] = True

        rto = t_backup + t_container + t_restore + t_verify
        ev["backup"] = {k: v for k, v in m.items() if k not in ("row_counts", "path")}
        ev["timings_s"] = {"backup_encrypt": round(t_backup, 2), "container_start": round(t_container, 2),
                           "decrypt_restore": round(t_restore, 2), "verify": round(t_verify, 2),
                           "rto_total": round(rto, 2)}
        ev["rpo"] = {
            "verdict": "NOT MEASURED (cannot be measured by a restore drill)",
            "statement": "Logical pg_dump backups only, no WAL archiving or point-in-time recovery: the worst-case data "
                         "loss equals the backup interval. Design interval: hourly (docs/runbooks/backup-and-restore.md "
                         "section 1.1) => RPO <= 1 h once scheduled.",
            "gap": "No backup schedule is installed on this lab host (scripts/local/backup.ps1 runs on demand), so the "
                   "effective RPO here is the time since the last manual backup.",
        }
        ev["checks"] = {
            "tables_compared": len(src_counts), "rows_compared": sum(src_counts.values()),
            "row_count_mismatches": mism,
            "migration_signatures_source": src_sig, "migration_signatures_restored": dst_sig,
            "security_catalog_source": src_sec, "security_catalog_restored": dst_sec,
            "marker_source": src_marker, "marker_restored": dst_marker,
            "rls_as_app_user": {"marker_rows_without_tenant_binding": unbound, "marker_rows_with_binding": bound,
                                "other_tenant_rows_visible_while_bound": other},
            **neg,
        }
        ok = (not mism and all(dst_sig.values()) and src_sec == dst_sec and src_marker == dst_marker
              and unbound == 0 and bound == 25 and other == 0 and all(neg.values()))
        ev["result"] = "PASS" if ok else "FAIL"
        ev["rto_declared_threshold_s"] = 900
        ev["rto_verdict"] = "PASS" if rto <= 900 else "FAIL"
    except Exception as exc:  # noqa: BLE001
        ev["result"] = "FAIL"
        detail = (getattr(exc, "stderr", None) or "").strip()
        ev["error"] = f"{type(exc).__name__}: {exc} {detail}".replace(DR_PW, "***")[:600]
    finally:
        if started:
            sh("docker", "rm", "-f", "-v", NAME, check=False)
        gone = NAME not in sh("docker", "ps", "-a", "--format", "{{.Names}}").stdout.split()
        shutil.rmtree(work, ignore_errors=True)
        with psycopg.connect(f"{SRC_ADMIN}/{DB}", autocommit=True) as c:
            c.execute("DELETE FROM tenants WHERE id = %s", (MARK,))
            left = sum(c.execute(f"SELECT count(*) FROM {t} WHERE tenant_id = %s", (MARK,)).fetchone()[0]
                       for t in ("users", "accounts"))
        ev["cleanup"] = {"container_removed": gone, "backup_files_deleted": not work.exists(), "marker_rows_left": left}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(ev, indent=2), encoding="utf-8")
    print(json.dumps({k: ev.get(k) for k in ("result", "timings_s", "cleanup", "error")}, indent=2))
    return 0 if ev["result"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
