"""
C15 rollback drill on LOCAL PRODUCTION (project selia-prod, https://localhost:8443), using the
documented procedure (docs/ROLLBACK.md) through the real scripts:

  1. rollback.ps1 -To <v1> -Yes   first install of v1 (the previous commit's image)
  2. deploy.ps1 -Run <run> -Yes   v2 = the ACCEPTED pipeline run (takes a database backup first)
  3. rollback.ps1 -Yes            THE DRILL: back to the previous successful release (v1)
  4. rollback.ps1 -To <v2> -Yes   roll forward, so the stack ends on the accepted release

A poller calls /ready every 0.25 s during each step to measure how long the service was away.
After each step it records the image digest of the running containers and proves that the same
database is still there. No volume is ever deleted.

    .venv/Scripts/python.exe scripts/c15/rollback_drill.py --v1 selia/sales-ai-platform:<old> --run <run id> --report <json>
"""
import argparse
import json
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
RUNNING = ("selia-prod-api", "selia-prod-worker")


def run(*cmd, timeout=900):
    r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="replace")
    return r.returncode, (r.stdout + r.stderr).strip()


def image_id(ref):
    return run("docker", "image", "inspect", ref, "--format", "{{.Id}}")[1]


def psql(q):
    return run("docker", "exec", "selia-prod-postgres", "psql", "-U", "postgres", "-d", "sales_ai_db", "-tAc", q)[1]


class Poller(threading.Thread):
    """Availability as a client sees it. TLS is not verified here: this only measures up or down."""

    def __init__(self):
        super().__init__(daemon=True)
        self.samples, self.stop = [], threading.Event()

    def run(self):
        with httpx.Client(verify=False, timeout=3) as c:  # nosec B501 - loopback availability probe, no data sent
            while not self.stop.is_set():
                try:
                    code = c.get("https://localhost:8443/ready").status_code
                except httpx.HTTPError:
                    code = 0
                self.samples.append((time.monotonic(), code))
                self.stop.wait(0.25)

    def outage(self):
        bad = [t for t, c in self.samples if c != 200]
        return round(bad[-1] - bad[0], 1) if bad else 0.0


def state():
    out = {}
    with httpx.Client(verify=False, timeout=15) as c:  # nosec B501 - loopback; TLS trust is checked by verify-production
        for path in ("/health", "/ready"):
            r = c.get("https://localhost:8443" + path)
            out[path] = {"status": r.status_code, "body": r.text[:300]}
    out["containers"] = {n: run("docker", "inspect", n, "--format", "{{.Image}}")[1] for n in RUNNING}
    out["revision_label"] = run("docker", "inspect", "selia-prod-api", "--format", '{{index .Config.Labels "org.opencontainers.image.revision"}}')[1]
    # Recorded for the C15 drill, where it differed between the releases; the image digest and revision label are the proof.
    out["filelock_in_container"] = run("docker", "exec", "selia-prod-api", "python", "-c", "import filelock; print(filelock.__version__)")[1]
    out["database_system_identifier"] = psql("SELECT system_identifier FROM pg_control_system()")
    out["migrations_applied"] = psql("SELECT count(*) FROM schema_migrations")
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--v1", required=True)
    ap.add_argument("--run", required=True)
    ap.add_argument("--report", required=True)
    a = ap.parse_args()
    v2 = json.loads((ROOT / "evidence/local-pipeline" / a.run / "summary.json").read_text(encoding="utf-8"))["image_tag"]
    ids = {"v1": image_id(a.v1), "v2": image_id(v2)}
    ps = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File"]
    plan = [("install v1", [*ps, "scripts/local/rollback.ps1", "-To", a.v1, "-Yes"], "v1"),
            ("deploy v2 (accepted run)", [*ps, "scripts/local/deploy.ps1", "-Run", a.run, "-Yes"], "v2"),
            ("ROLLBACK v2 -> v1", [*ps, "scripts/local/rollback.ps1", "-Yes"], "v1"),
            ("roll forward v1 -> v2", [*ps, "scripts/local/rollback.ps1", "-To", v2, "-Yes"], "v2")]
    steps, ok = [], ids["v1"] != ids["v2"] and all(i.startswith("sha256:") for i in ids.values())
    for name, cmd, want in plan:
        if not ok:
            break
        print(f"== {name}", flush=True)
        poller, t = Poller(), time.monotonic()
        poller.start()
        code, log = run(*cmd, timeout=1500)
        secs = round(time.monotonic() - t, 1)
        poller.stop.set()
        poller.join()
        st = state() if code == 0 else {}
        good = (code == 0 and st["/health"]["status"] == 200 and st["/ready"]["status"] == 200
                and all(i == ids[want] for i in st["containers"].values()))
        smoke = [line.strip() for line in log.splitlines() if "[OK ]" in line or "[BAD]" in line]
        steps.append({"step": name, "command": " ".join(cmd[5:]), "exit_code": code, "total_seconds": secs,
                      "service_unavailable_seconds": poller.outage() if steps else None, "smoke_checks_ok": sum("[OK ]" in s for s in smoke),
                      "smoke_checks_bad": [s for s in smoke if "[BAD]" in s], "expected_image": ids[want], "image_matches": good, "state": st,
                      "log_tail": log.splitlines()[-14:]})
        print(f"   exit {code}, {secs} s, unavailable {steps[-1]['service_unavailable_seconds']} s, smoke {steps[-1]['smoke_checks_ok']} ok, expected image: {good}", flush=True)
        ok = good
    same_db = len({s["state"].get("database_system_identifier") for s in steps if s["state"]}) == 1
    result = "PASS" if ok and len(steps) == 4 and same_db else "FAIL"
    rep = {"drill": "local production rollback", "result": result, "time_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "v1": {"tag": a.v1, "id": ids["v1"]}, "v2": {"tag": v2, "id": ids["v2"], "pipeline_run": a.run},
           "same_database_throughout": same_db, "steps": steps}
    p = Path(a.report)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(rep, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    print("Rollback drill", result)
    return 0 if result == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
