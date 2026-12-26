"""
C16: point-in-time recovery drill with a measured RPO, on throwaway containers only (no Selia database is touched).

  1. a primary built from infra/init-db.sql, started with the exact `command` of infra/docker-compose.pitr.yml;
  2. an encrypted base backup and a `wal-ship` every --ship-interval seconds, both through the real
     scripts/ops/scheduled_backup.py entry points;
  3. a writer commits one row every 100 ms and notes when each commit was acknowledged; meanwhile one tenant's
     accounts are deleted "by accident";
  4. the primary is killed (SIGKILL) shortly before the next archive switch, i.e. close to the worst moment;
  5. three recoveries, each into a new container:
       data_volume_lost   base + shipped WAL + what was still in the spool volume, to the latest point
       host_lost          base + shipped WAL only, to the latest point
       before_accident    recovery_target_time just before the DELETE
  6. RPO = time of the kill - acknowledgement time of the last commit that survived. RTO = decrypt to verified.

The password and the backup key exist only in this process, container environments and the containers themselves;
neither is ever on a command line. Containers and volumes carry a label and are removed even on failure.

Usage: python scripts/c16/pitr_restore_drill.py [--ship-interval 60] [--cycles 2]   (about 3 minutes: the archive
interval being measured is 60 s, so a shorter run could not observe it)
"""
from __future__ import annotations

import argparse
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import psycopg
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "scripts" / "ops")]
import pg_backup  # noqa: E402
import scheduled_backup as sb  # noqa: E402

IMAGE, DB = "postgres:16-alpine", "sales_ai_db"
RUN = uuid.uuid4().hex[:8]
LABEL = f"selia.c16.pitr={RUN}"
PW = uuid.uuid4().hex
APP_PW = "sales_app_dev_password"  # documented development password created by infra/init-db.sql
OUT = ROOT / "evidence" / "commercial" / "c16_ops_latency_qa" / "pitr_restore_drill.json"
TA, TB = f"t-c16a-{RUN}", f"t-c16b-{RUN}"


def sh(*cmd: str, check: bool = True, **kw) -> subprocess.CompletedProcess:
    return subprocess.run(list(cmd), capture_output=True, check=check, **kw)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def volume(kind: str) -> str:
    name = f"selia-c16-{kind}-{RUN}"
    sh("docker", "volume", "create", "--label", LABEL, name)
    return name


def helper(vol: str, script: str, stdin: bytes | None = None) -> None:
    sh("docker", "run", "--rm", "-i", "--network", "none", "--label", LABEL, "-v", f"{vol}:/v", "--entrypoint", "sh",
       IMAGE, "-c", script, input=stdin or b"")


def connect(port: int, user: str = "postgres", pw: str = PW, **kw):
    return psycopg.connect(host="127.0.0.1", port=port, dbname=DB, user=user, password=pw, connect_timeout=3, **kw)


def wait_sql(port: int, name: str, query: str, want, timeout: float = 120) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            with connect(port) as c:
                if c.execute(query).fetchone()[0] == want:
                    return
        except psycopg.Error:
            pass
        if sh("docker", "inspect", "-f", "{{.State.Running}}", name, check=False).stdout.strip() == b"false":
            break
        time.sleep(0.25)
    logs = sh("docker", "logs", "--tail", "15", name, check=False)
    raise RuntimeError(f"{name} not ready: {(logs.stderr or logs.stdout).decode(errors='replace')[-900:]}")


def catalog(port: int) -> dict:
    with connect(port) as c:
        tables = [r[0] for r in c.execute("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY 1")]
        counts = {t: c.execute(f'SELECT count(*) FROM "{t}"').fetchone()[0] for t in tables}
        sec = c.execute("SELECT (SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' "
                        "AND c.relkind='r' AND c.relforcerowsecurity), (SELECT count(*) FROM pg_policies WHERE schemaname='public'), "
                        "(SELECT count(*) FROM pg_proc WHERE pronamespace='public'::regnamespace)").fetchone()
    counts.pop("accounts")  # the writer's table is compared row by row instead
    return {"counts": counts, "security": dict(zip(("rls_forced_tables", "policies", "functions"), sec))}


class Writer(threading.Thread):
    """One autocommit INSERT every 100 ms. `acks[n]` = wall time at which commit n was acknowledged."""

    def __init__(self, port: int):
        super().__init__(daemon=True)
        self.port, self.acks, self.stopped = port, {}, threading.Event()

    def run(self) -> None:
        n = 0
        try:
            with connect(self.port, autocommit=True) as c:
                while not self.stopped.is_set():
                    n += 1
                    c.execute("INSERT INTO accounts (id, tenant_id, name) VALUES (%s,%s,%s)", (f"w-{RUN}-{n:06d}", TA, f"C16 writer {n}"))
                    self.acks[n] = time.time()
                    time.sleep(0.1)
        except psycopg.Error:
            pass  # the kill


def recover(label: str, wal_files: dict[str, bytes], work: Path, key: bytes, expect: dict, acks: dict, t_kill: float,
            target: str | None, deleted_rows: int) -> dict:
    port, name = free_port(), f"selia-c16-restore-{label.replace('_', '-')}-{RUN}"
    data, wal = volume(f"data-{label}"), volume(f"wal-{label}")
    t0 = time.perf_counter()
    base = next((work / "base").glob("*.enc"))
    buf = io.BytesIO()
    with open(base, "rb") as f:
        pg_backup.decrypt_stream(f, buf, key)
    helper(data, "tar -xzf - -C /v && touch /v/recovery.signal && chown -R 70:70 /v && chmod 700 /v", buf.getvalue())
    tar = io.BytesIO()
    with tarfile.open(fileobj=tar, mode="w") as t:
        for n, blob in wal_files.items():
            info = tarfile.TarInfo(n)
            info.size = len(blob)
            t.addfile(info, io.BytesIO(blob))
    helper(wal, "tar -xf - -C /v && chown -R 70:70 /v", tar.getvalue())
    t1 = time.perf_counter()
    opts = ["-c", 'restore_command=cp /wal_archive/%f "%p"', "-c", "recovery_target_timeline=latest"]
    if target:
        opts += ["-c", f"recovery_target_time={target}", "-c", "recovery_target_action=promote"]
    sh("docker", "run", "-d", "--name", name, "--label", LABEL, "--memory", "384m", "-p", f"127.0.0.1:{port}:5432",
       "-v", f"{data}:/var/lib/postgresql/data", "-v", f"{wal}:/wal_archive", IMAGE, "postgres", *opts)
    wait_sql(port, name, "SELECT pg_is_in_recovery()", False)
    t2 = time.perf_counter()

    got = catalog(port)
    with connect(port) as c:
        nums = [int(r[0].rsplit("-", 1)[1]) for r in c.execute("SELECT id FROM accounts WHERE tenant_id=%s ORDER BY id", (TA,))]
        victim = c.execute("SELECT count(*) FROM accounts WHERE tenant_id=%s", (TB,)).fetchone()[0]
    with connect(port, "sales_app_user", APP_PW) as c:
        unbound = c.execute("SELECT count(*) FROM accounts").fetchone()[0]
        c.execute("SELECT set_config('app.current_tenant_id', %s, true)", (TA,))
        bound, foreign = c.execute("SELECT count(*) FILTER (WHERE tenant_id=%s), count(*) FILTER (WHERE tenant_id<>%s) FROM accounts", (TA, TA)).fetchone()
    with connect(port, autocommit=True) as c:  # promoted: it accepts writes again
        c.execute("INSERT INTO accounts (id, tenant_id, name) VALUES (%s,%s,'after recovery')", (f"post-{RUN}", TA))
    t3 = time.perf_counter()
    last = max(nums, default=0)
    checks = {
        "row_count_mismatches": {t: (n, got["counts"].get(t)) for t, n in expect["counts"].items() if got["counts"].get(t) != n},
        "tables_compared": len(expect["counts"]), "security_catalog": got["security"],
        "security_catalog_equal": got["security"] == expect["security"],
        "recovered_commits_have_no_gap": nums == list(range(1, last + 1)),
        "rls_as_app_user": {"unbound_rows": unbound, "bound_rows": bound, "other_tenant_rows": foreign},
        "rls_ok": unbound == 0 and foreign == 0 and bound == len(nums) > 0,
        "accidentally_deleted_rows_present": victim,
        "accident_state_ok": victim == (deleted_rows if target else 0),
    }
    res = {"wal_files": len(wal_files), "last_recovered_commit": last,
           "rto_s": {"decrypt_and_load": round(t1 - t0, 2), "start_and_replay": round(t2 - t1, 2), "verify": round(t3 - t2, 2), "total": round(t3 - t0, 2)},
           "checks": checks}
    if target:
        res["recovery_target_time"] = target
    else:
        res["rpo_s"] = round(t_kill - acks[last], 2)
        res["commits_lost"] = len(acks) - last
    res["ok"] = (not checks["row_count_mismatches"] and checks["security_catalog_equal"] and checks["recovered_commits_have_no_gap"]
                 and checks["rls_ok"] and checks["accident_state_ok"])
    sh("docker", "rm", "-f", "-v", name)
    return res


def cleanup() -> dict:
    ids = sh("docker", "ps", "-aq", "--filter", f"label={LABEL}", check=False).stdout.decode().split()
    if ids:
        sh("docker", "rm", "-f", "-v", *ids, check=False)
    vols = sh("docker", "volume", "ls", "-q", "--filter", f"label={LABEL}", check=False).stdout.decode().split()
    if vols:
        sh("docker", "volume", "rm", *vols, check=False)
    return {"containers_left": len(sh("docker", "ps", "-aq", "--filter", f"label={LABEL}", check=False).stdout.split()),
            "volumes_left": len(sh("docker", "volume", "ls", "-q", "--filter", f"label={LABEL}", check=False).stdout.split())}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ship-interval", type=float, default=60)
    ap.add_argument("--cycles", type=int, default=2, help="archive intervals to live through before the failure")
    a = ap.parse_args()
    command = yaml.safe_load((ROOT / "infra/docker-compose.pitr.yml").read_text(encoding="utf-8"))["services"]["sales-ai-postgres"]["command"]
    interval = float(next(c.split("=")[1] for c in command if c.startswith("archive_timeout=")))
    ev = {"generated_at": datetime.now(timezone.utc).isoformat(), "commit_base": sh("git", "rev-parse", "--short", "HEAD").stdout.decode().strip(),
          "image": IMAGE, "configured": {"archive_timeout_s": interval, "wal_ship_interval_s": a.ship_interval, "source": "infra/docker-compose.pitr.yml"}}
    key = os.urandom(32)
    os.environ["BACKUP_ENCRYPTION_KEY"] = key.hex()
    work = Path(tempfile.mkdtemp(prefix="c16pitr-"))
    primary, port = f"selia-c16-primary-{RUN}", free_port()
    stop_ship = threading.Event()
    try:
        spool = volume("spool")
        helper(spool, "chown 70:70 /v && chmod 700 /v")  # what sales-ai-wal-archive-init does
        sh("docker", "run", "-d", "--name", primary, "--label", LABEL, "--memory", "384m", "-e", "POSTGRES_PASSWORD", "-e", f"POSTGRES_DB={DB}",
           "-p", f"127.0.0.1:{port}:5432", "-v", f"{ROOT / 'infra/init-db.sql'}:/docker-entrypoint-initdb.d/init-db.sql:ro",
           "-v", f"{ROOT / 'infra/postgres/archive_wal.sh'}:/usr/local/lib/selia/archive_wal.sh:ro", "-v", f"{spool}:/wal_archive",
           IMAGE, *command, env={**os.environ, "POSTGRES_PASSWORD": PW})
        wait_sql(port, primary, "SELECT current_setting('archive_mode')", "on")
        with connect(port, autocommit=True) as c:
            for t in (TA, TB):
                c.execute("INSERT INTO tenants (id, name, slug, is_active, created_at, updated_at) VALUES (%s,%s,%s,true,now(),now())", (t, t, t))
            for i in range(50):
                c.execute("INSERT INTO accounts (id, tenant_id, name) VALUES (%s,%s,%s)", (f"b-{RUN}-{i:03d}", TB, f"victim {i}"))
        args = ["--container", primary, "--out", str(work)]
        if sb.main(["base", *args]) != 0:
            raise RuntimeError("base backup failed")
        t_base = time.time()
        writer = Writer(port)
        writer.start()
        ships: list[dict] = []

        def shipper():
            while not stop_ship.wait(max(0.0, t_base + (len(ships) + 1) * a.ship_interval - time.time())):
                rc = sb.main(["wal-ship", *args])
                ships.append({"at_s": round(time.time() - t_base, 1), "exit": rc})
        st = threading.Thread(target=shipper, daemon=True)
        st.start()

        time.sleep(interval / 2)
        with connect(port, autocommit=True) as c:
            target = c.execute("SELECT clock_timestamp()::text").fetchone()[0]
            time.sleep(0.5)
            deleted = c.execute("DELETE FROM accounts WHERE tenant_id=%s", (TB,)).rowcount
        # Fail late in an archive interval (52-57 s after the last switch), before the ship that would have saved it.
        # Shipping stops first, so no shipment is cut off half-way by the kill (a separate, idempotent case).
        expect = catalog(port)
        with connect(port, autocommit=True) as c:
            deadline, age = time.time() + interval * (a.cycles + 2), 0.0
            while not (time.time() - t_base > interval * (a.cycles - 0.4) and interval - 8 < age < interval - 3):
                if time.time() > deadline:
                    raise RuntimeError("WAL was not archived at the configured interval")
                time.sleep(0.2)
                archived, age = c.execute("SELECT archived_count, coalesce(extract(epoch FROM clock_timestamp()-last_archived_time), 0)::float FROM pg_stat_archiver").fetchone()
        stop_ship.set()
        st.join(30)
        t_kill = time.time()
        sh("docker", "kill", "-s", "KILL", primary)
        writer.stopped.set()
        writer.join(10)
        ev["primary"] = {"commits_acknowledged": len(writer.acks), "segments_archived": archived, "ships": ships,
                         "killed_s_after_base_backup": round(t_kill - t_base, 1), "killed_s_after_last_archive_switch": round(age, 1), "accident_deleted_rows": deleted}

        shipped = {p.name.removesuffix(".gz.enc"): sb.decrypt_segment(p, key) for p in sorted((work / "wal").glob("*.gz.enc"))}
        raw = sh("docker", "run", "--rm", "--network", "none", "--label", LABEL, "-v", f"{spool}:/v:ro", "--entrypoint", "sh", IMAGE,
                 "-c", "cd /v && tar -cf - .").stdout
        with tarfile.open(fileobj=io.BytesIO(raw)) as t:
            spooled = {Path(m.name).name: t.extractfile(m).read() for m in t if m.isfile() and sb.WAL_FILE.match(Path(m.name).name)}
        ev["wal"] = {"shipped_encrypted": len(shipped), "still_in_spool": len(spooled),
                     "encrypted_bytes_total": sum(p.stat().st_size for p in (work / "wal").glob("*.gz.enc"))}
        ev["base_backup"] = {k: v for k, v in json.loads(next((work / "base").glob("*.manifest.json")).read_text()).items() if k != "sha256"}
        try:
            sb.verify_encrypted(next((work / "base").glob("*.enc")), os.urandom(32))
            ev["wrong_key_rejected"] = False
        except pg_backup.BackupError:
            ev["wrong_key_rejected"] = True
        common = (work, key, expect, writer.acks, t_kill)
        ev["recoveries"] = {
            "data_volume_lost": recover("data_volume_lost", {**shipped, **spooled}, *common, None, deleted),
            "host_lost": recover("host_lost", shipped, *common, None, deleted),
            "before_accident": recover("before_accident", {**shipped, **spooled}, *common, target, deleted),
        }
        r = ev["recoveries"]
        slack = 5.0  # archiving, polling and kill latency
        ev["rpo"] = {"data_volume_lost_s": r["data_volume_lost"]["rpo_s"], "data_volume_lost_bound_s": interval + slack,
                     "host_lost_s": r["host_lost"]["rpo_s"], "host_lost_bound_s": interval + a.ship_interval + slack}
        within = r["data_volume_lost"]["rpo_s"] <= interval + slack and r["host_lost"]["rpo_s"] <= interval + a.ship_interval + slack
        ev["result"] = "PASS" if within and ev["wrong_key_rejected"] and all(x["ok"] for x in r.values()) and all(s["exit"] == 0 for s in ships) else "FAIL"
    except Exception as exc:  # noqa: BLE001
        detail = getattr(exc, "stderr", None) or b""
        ev["result"] = "FAIL"
        ev["error"] = f"{type(exc).__name__}: {exc} {detail.decode(errors='replace') if isinstance(detail, bytes) else detail}".replace(PW, "***").replace(key.hex(), "***")[:1500]
    finally:
        stop_ship.set()
        os.environ.pop("BACKUP_ENCRYPTION_KEY", None)
        ev["cleanup"] = cleanup()
        shutil.rmtree(work, ignore_errors=True)
        ev["cleanup"]["temporary_files_deleted"] = not work.exists()
    OUT.write_text(json.dumps(ev, indent=2), encoding="utf-8")
    print(json.dumps(ev, indent=1))
    return 0 if ev["result"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
