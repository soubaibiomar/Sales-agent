"""
Stage 2: isolated TEST infrastructure (project selia-test: PostgreSQL, Redis, MinIO on
127.0.0.1:55432/56379/59000, tmpfs data). `up --fresh` recreates the containers, so the
database is empty and is then built only by the versioned migrations (stage 4).
Readiness has explicit deadlines and bounded retries.
"""
import socket
import subprocess
import sys
import time
import urllib.request

from common import BLOCKED, FAIL, PASS, ROOT, out

FILES = ["-f", "infra/docker-compose.yml", "-f", "infra/docker-compose.test.yml", "--env-file", "infra/selia-test.env"]
BASE = ["docker", "compose", "-p", "selia-test", *FILES]


def env():
    vals = {}
    for line in (ROOT / "infra" / "selia-test.env").read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            vals[k] = v
    return vals


def wait_until(label, probe, deadline_s, interval=2.0):
    end = time.monotonic() + deadline_s
    last = ""
    attempts = 0
    while time.monotonic() < end:
        attempts += 1
        try:
            if probe():
                out(f"  ready: {label} (attempt {attempts})")
                return True
        except Exception as exc:  # noqa: BLE001
            last = f"{type(exc).__name__}: {exc}"
        time.sleep(interval)
    out(f"  NOT READY after {deadline_s}s / {attempts} attempts: {label} {last}")
    return False


def redis_ping(port, password):
    with socket.create_connection(("127.0.0.1", port), timeout=3) as s:
        s.sendall(f"*2\r\n$4\r\nAUTH\r\n${len(password)}\r\n{password}\r\n*1\r\n$4\r\nPING\r\n".encode())
        data = b""
        while data.count(b"\r\n") < 2:
            chunk = s.recv(256)
            if not chunk:
                break
            data += chunk
        return b"+PONG" in data


def pg_ready(port, db, password):
    import psycopg
    with psycopg.connect(f"postgresql://postgres:{password}@127.0.0.1:{port}/{db}", connect_timeout=3) as c:
        return c.execute("SELECT 1").fetchone()[0] == 1


def minio_ready(port):
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/minio/health/live", timeout=3) as r:  # noqa: S310
        return r.status == 200


def main() -> int:
    action = sys.argv[1] if len(sys.argv) > 1 else "status"
    if action == "down":
        return subprocess.run([*BASE, "down", "--remove-orphans"], cwd=ROOT, timeout=180).returncode
    if action == "status":
        return subprocess.run([*BASE, "ps"], cwd=ROOT, timeout=60).returncode
    args = ["up", "-d", "--wait", "--wait-timeout", "150"]
    if "--fresh" in sys.argv:
        args.insert(2, "--force-recreate")
    out(f"$ docker compose -p selia-test ... {' '.join(args)}")
    try:
        r = subprocess.run([*BASE, *args], cwd=ROOT, timeout=240)
    except subprocess.TimeoutExpired:
        out("BLOCKED: TEST stack did not start within 240s")
        return BLOCKED
    if r.returncode != 0:
        out(f"BLOCKED: docker compose up failed with exit {r.returncode}")
        return BLOCKED
    e = env()
    ok = all([
        wait_until("PostgreSQL :%s/%s" % (e["SELIA_TEST_PG_PORT"], e["POSTGRES_DB"]),
                   lambda: pg_ready(e["SELIA_TEST_PG_PORT"], e["POSTGRES_DB"], e["POSTGRES_PASSWORD"]), 60),
        wait_until("Redis :%s (AUTH + PING)" % e["SELIA_TEST_REDIS_PORT"],
                   lambda: redis_ping(int(e["SELIA_TEST_REDIS_PORT"]), e["REDIS_PASSWORD"]), 30),
        wait_until("MinIO :%s /minio/health/live" % e["SELIA_TEST_S3_PORT"], lambda: minio_ready(e["SELIA_TEST_S3_PORT"]), 45),
    ])
    return PASS if ok else FAIL


if __name__ == "__main__":
    raise SystemExit(main())
