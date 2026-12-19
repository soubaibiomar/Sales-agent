"""
Selia local CI/CD orchestrator (owner decision 2026-11-30: fully local execution).

GitHub stores the source; every test, scan, build, deployment and verification runs on
this machine against local infrastructure (Docker Desktop, PostgreSQL, Redis, MinIO,
Ollama on the RTX 4060, faster-whisper and Piper on CPU).

Commands (normally called through the PowerShell wrappers in scripts/local/):
    preflight                 environment + infrastructure + model checks only
    pipeline [--from N] [--only N,M] [--skip-build]
                              the 21-stage release-candidate pipeline (never deploys)
    test-env up|down|status   the isolated TEST stack (project selia-test, tmpfs data)
    init-prod-env             create infra/selia-prod.env with fresh random secrets
    deploy --run RUN_ID [--yes]
                              deploy an ACCEPTED pipeline run to local production
    verify-production         smoke-test the running local production stack
    backup | restore --file F --target-db NAME | rollback [--to TAG] [--yes]

Every stage runs as a separate process with an explicit timeout. Its result has a status
(PASS / FAIL / BLOCKED), exit code, duration, log file and diagnostics, written to
evidence/local-pipeline/<run-id>/. Exit codes of the check scripts: 0 = PASS,
2 = BLOCKED (a prerequisite is missing), anything else = FAIL. A stage whose
prerequisites did not pass is BLOCKED without running. Any non-PASS stage rejects the
release candidate.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[2]
CHECKS = ROOT / "scripts" / "local" / "checks"
EVIDENCE = ROOT / "evidence" / "local-pipeline"
# Every stage runs in the project's own virtualenv (.venv, built only from the pinned
# requirements by start-development.ps1), never in the shared global interpreter: the
# global one had drifted (vulnerable PyJWT/filelock, unrelated conflicting packages).
VENV_PY = ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
PY = str(VENV_PY) if VENV_PY.exists() else sys.executable

TEST_PROJECT = "selia-test"
TEST_COMPOSE = ["-f", "infra/docker-compose.yml", "-f", "infra/docker-compose.test.yml", "--env-file", "infra/selia-test.env"]
PROD_PROJECT = "selia-prod"
PROD_ENV = ROOT / "infra" / "selia-prod.env"
PROD_COMPOSE = ["-f", "infra/docker-compose.yml", "-f", "infra/docker-compose.stack.yml",
                "-f", "infra/docker-compose.prod.yml", "--env-file", str(PROD_ENV)]
IMAGE_REPO = "selia/sales-ai-platform"
GITLEAKS_IMAGE = "zricethezav/gitleaks:v8.30.1"
TRIVY_IMAGE = "aquasec/trivy:0.76.2"
RELEASES = EVIDENCE / "releases.jsonl"


# ----------------------------------------------------------------------------- helpers
def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True).stdout.strip()


def source_state() -> Dict[str, object]:
    sha = git("rev-parse", "HEAD")
    dirty = [l for l in git("status", "--porcelain").splitlines() if l.strip()]
    # Inside a pipeline snapshot the worktree is detached; the guard passes the branch name.
    branch = os.environ.get("SELIA_SOURCE_BRANCH") or git("rev-parse", "--abbrev-ref", "HEAD")
    return {"commit": sha, "short": sha[:7], "branch": branch, "dirty": bool(dirty), "dirty_files": dirty[:50],
            "snapshot": os.environ.get("SELIA_SNAPSHOT") == "1"}


def load_env_file(path: Path) -> Dict[str, str]:
    env = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip()
    return env


def kill_tree(pid: int) -> None:
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
    else:
        try:
            os.killpg(pid, 9)
        except Exception:  # noqa: BLE001
            pass


def run_logged(cmd: List[str], log: Path, timeout: int, env: Optional[Dict[str, str]] = None) -> tuple:
    """Runs cmd with stdout+stderr to `log`; returns (exit_code, timed_out, seconds)."""
    log.parent.mkdir(parents=True, exist_ok=True)
    full_env = {**os.environ, "PYTHONIOENCODING": "utf-8", **(env or {})}
    start = time.monotonic()
    with open(log, "w", encoding="utf-8", errors="replace") as fh:
        fh.write(f"$ {' '.join(cmd)}\n# started {utc_now()} timeout={timeout}s\n")
        fh.flush()
        kwargs = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
        proc = subprocess.Popen(cmd, cwd=ROOT, stdout=fh, stderr=subprocess.STDOUT, env=full_env, **kwargs)
        try:
            code = proc.wait(timeout=timeout)
            timed_out = False
        except subprocess.TimeoutExpired:
            kill_tree(proc.pid)
            proc.wait(timeout=30)
            code, timed_out = -9, True
        fh.write(f"\n# finished {utc_now()} exit={code} timed_out={timed_out}\n")
    return code, timed_out, round(time.monotonic() - start, 1)


def log_tail(log: Path, n: int = 25) -> List[str]:
    try:
        return log.read_text(encoding="utf-8", errors="replace").splitlines()[-n:]
    except OSError:
        return []


def test_env_vars() -> Dict[str, str]:
    e = load_env_file(ROOT / "infra" / "selia-test.env")
    return {k: e[k] for k in ("SELIA_TEST_PG_HOST", "SELIA_TEST_PG_PORT", "SELIA_TEST_PG_DB",
                              "SELIA_TEST_REDIS_PORT", "SELIA_TEST_S3_PORT")} | {
        "SELIA_TEST_REDIS_PASSWORD": e["REDIS_PASSWORD"], "SELIA_TEST_S3_ACCESS_KEY": e["S3_ACCESS_KEY"],
        "SELIA_TEST_S3_SECRET_KEY": e["S3_SECRET_KEY"], "OLLAMA_BASE_URL": "http://127.0.0.1:11434"}


# ----------------------------------------------------------------------------- stages
@dataclass
class Stage:
    num: int
    key: str
    title: str
    timeout: int
    cmd: Callable[["Run"], List[str]]
    requires: List[str] = field(default_factory=list)
    env: Callable[["Run"], Dict[str, str]] = lambda run: {}


class Run:
    def __init__(self, skip_build: bool = False):
        self.state = source_state()
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        self.id = f"{stamp}-{self.state['short']}{'-dirty' if self.state['dirty'] else ''}"
        self.dir = EVIDENCE / self.id
        self.dir.mkdir(parents=True, exist_ok=True)
        self.tag = f"{IMAGE_REPO}:{self.state['short']}{'-dirty' if self.state['dirty'] else ''}"
        self.skip_build = skip_build
        self.results: Dict[str, dict] = {}
        self.junit = self.dir / "regression-junit.xml"
        self.invalidated: Optional[str] = None


def _junit_stage(select: str, extra: Optional[List[str]] = None):
    return lambda run: [PY, str(CHECKS / "junit_stage.py"), "--junit", str(run.junit), "--select", select] + (extra or [])


STAGES: List[Stage] = [
    Stage(1, "preflight", "Environment preflight", 180,
          lambda run: [PY, str(CHECKS / "preflight.py"), "--report", str(run.dir / "preflight.json")]),
    Stage(2, "infra", "Infrastructure readiness (isolated TEST stack)", 300,
          lambda run: [PY, str(CHECKS / "test_infra.py"), "up", "--fresh"], ["preflight"]),
    Stage(3, "deps", "Dependency verification", 180,
          lambda run: [PY, str(CHECKS / "deps.py")], ["preflight"]),
    Stage(4, "migrations", "Database migration validation", 300,
          lambda run: [PY, str(CHECKS / "migrations.py")], ["infra"]),
    Stage(5, "quality", "Code quality checks", 300,
          lambda run: [PY, str(CHECKS / "quality.py")], ["deps"]),
    Stage(6, "sast", "Static security analysis (Bandit)", 600,
          lambda run: [PY, "-m", "bandit", "-q", "-r", "src", "-ll"], ["deps"]),
    Stage(7, "sca", "Dependency vulnerability scan (pip-audit)", 900,
          lambda run: [PY, "-m", "pip_audit", "-r", "requirements.txt", "--progress-spinner", "off"], ["deps"]),
    Stage(8, "gitleaks", "Git secret scan (full reachable history)", 900,
          lambda run: [PY, str(CHECKS / "gitleaks_scan.py"), "--out", str(run.dir / "gitleaks.json")], ["deps"]),
    Stage(9, "regression", "Full regression suite (real local AI + voice)", 3600,
          lambda run: [PY, str(CHECKS / "run_pytest.py"), "--junit", str(run.junit)], ["migrations", "deps"],
          env=lambda run: test_env_vars()),
    Stage(10, "postgres", "Real PostgreSQL integration (RLS, migrations, tenancy)", 60,
          _junit_stage(r"real_postgres|postgres_rls|omnichannel_rls|tenant_isolation|test_f09_|test_f12_|tenant_switch|step12_full_lifecycle"),
          ["regression"]),
    Stage(11, "redis_minio", "Real Redis and MinIO integration", 120,
          lambda run: [PY, str(CHECKS / "redis_minio_probe.py")], ["infra"], env=lambda run: test_env_vars()),
    Stage(12, "ollama", "Real Ollama integration (4B / 9B, VRAM exclusion)", 900,
          lambda run: [PY, str(CHECKS / "ollama_probe.py"), "--junit", str(run.junit),
                       "--report", str(run.dir / "ollama_probe.json")], ["regression"]),
    Stage(13, "rag", "RAG integration (embeddings, isolation, ACL)", 300,
          lambda run: [PY, str(CHECKS / "rag_probe.py"), "--junit", str(run.junit)], ["regression"]),
    Stage(14, "voice", "Voice AI integration (Piper TTS -> faster-whisper ASR)", 900,
          lambda run: [PY, str(CHECKS / "voice_probe.py"), "--junit", str(run.junit),
                       "--report", str(run.dir / "voice_probe.json")], ["regression"]),
    Stage(15, "exploits", "Group A exploit regression probes", 600,
          lambda run: [PY, str(CHECKS / "exploit_probes.py"), "--out", str(run.dir / "exploit_probes.json")], ["deps"]),
    Stage(16, "acceptance", "Current remediation-group acceptance tests", 60,
          _junit_stage(r"test_group_a_finalization|test_group_a_p0_regressions|test_group_c_regressions|test_selia_ui|test_permission_catalog"),
          ["regression"]),
    Stage(17, "build", "Docker image build (versioned)", 2400,
          lambda run: [PY, str(CHECKS / "build_image.py"), "--tag", run.tag, "--report", str(run.dir / "image.json")],
          ["regression", "sast", "sca", "gitleaks"]),
    Stage(18, "trivy", "Container vulnerability scan (Trivy)", 1800,
          lambda run: [PY, str(CHECKS / "trivy_scan.py"), "scan", "--image", run.tag, "--out", str(run.dir)], ["build"]),
    Stage(19, "sbom", "SBOM generation (SPDX)", 900,
          lambda run: [PY, str(CHECKS / "trivy_scan.py"), "sbom", "--image", run.tag, "--out", str(run.dir)], ["build"]),
    Stage(20, "staging", "Local deployment verification (ephemeral staging stack)", 900,
          lambda run: [PY, str(CHECKS / "staging_verify.py"), "--image", run.tag, "--report", str(run.dir / "staging.json")],
          ["build", "trivy"]),
]


def guarded_pipeline(args) -> int:
    """Runs the pipeline in a detached snapshot of HEAD under the exclusive pipeline lock
    (see scripts/local/pipeline_guard.py). The shared working tree is never tested."""
    sys.path.insert(0, str(ROOT / "scripts" / "local"))
    import pipeline_guard as guard
    state = source_state()
    print(f"Selia pipeline guard\n  HEAD {state['commit']} ({state['branch']})", flush=True)
    if state["dirty"]:
        print("BLOCKED: the working tree has uncommitted changes; the pipeline validates committed source only.\n"
              "         Commit (or stash) first. Uncommitted files:\n           " + "\n           ".join(state["dirty_files"][:20]))
        return 2
    try:
        lock = guard.acquire_lock(state["commit"], "pipeline " + " ".join(sys.argv[2:]))
    except guard.LockHeld as exc:
        print(f"BLOCKED: {exc}")
        return 2
    print(f"  lock {guard.lock_path()} acquired (pid {lock['pid']})"
          + (f"; replaced stale lock {lock['took_over_stale_lock']}" if lock.get("took_over_stale_lock") else ""), flush=True)
    snap = None
    before = set(p.name for p in EVIDENCE.iterdir()) if EVIDENCE.exists() else set()
    try:
        snap = guard.create_snapshot(state["commit"])
        print(f"  snapshot {snap} (detached worktree at {state['short']})\n", flush=True)
        inner = [PY, str(snap / "scripts" / "local" / "selia_local.py"), "pipeline", "--in-snapshot",
                 "--from", str(args.from_stage)] + (["--only", args.only] if args.only else []) + (
                 ["--skip-build"] if args.skip_build else [])
        env = {**os.environ, "SELIA_SNAPSHOT": "1", "SELIA_SOURCE_BRANCH": str(state["branch"]),
               "SELIA_EXPECTED_COMMIT": state["commit"], "SELIA_PIPELINE_LOCK_TOKEN": lock["token"],
               "SELIA_SOURCE_ROOT": str(ROOT)}
        code = subprocess.run(inner, cwd=snap, env=env).returncode
        snap_ev = snap / "evidence" / "local-pipeline"
        new_runs = [d for d in snap_ev.iterdir() if d.is_dir() and d.name not in before] if snap_ev.exists() else []
        for d in new_runs:
            dest = EVIDENCE / d.name
            shutil.copytree(d, dest, dirs_exist_ok=True)
            main_head_after = git("rev-parse", "HEAD")
            guard_rec = {"lock": {k: v for k, v in lock.items() if k != "token"}, "snapshot": str(snap),
                         "candidate_commit": state["commit"], "main_checkout_head_at_start": state["commit"],
                         "main_checkout_head_at_end": main_head_after,
                         "main_checkout_changed_during_run": main_head_after != state["commit"],
                         "released_utc": utc_now()}
            (dest / "guard.json").write_text(json.dumps(guard_rec, indent=1), encoding="utf-8")
            print(f"  evidence copied to {dest.relative_to(ROOT)}", flush=True)
        return code
    finally:
        if snap is not None:
            guard.remove_snapshot(snap)
        guard.release_lock(lock)
        print("  lock released, snapshot removed", flush=True)


def check_integrity() -> Optional[str]:
    """Inside a snapshot: the tested source must stay exactly the candidate commit."""
    if os.environ.get("SELIA_SNAPSHOT") != "1":
        return None
    head = git("rev-parse", "HEAD")
    if head != os.environ.get("SELIA_EXPECTED_COMMIT"):
        return f"snapshot HEAD changed to {head}"
    drift = [l for l in git("status", "--porcelain", "--untracked-files=all", "--", ".", ":(exclude)evidence").splitlines() if l.strip()]
    # Test runs may leave caches that .gitignore does not cover; only tracked-file changes count.
    drift = [l for l in drift if not l.startswith("??")]
    return f"tracked source changed during the run: {drift[:10]}" if drift else None


def run_pipeline(args) -> int:
    if not args.in_snapshot and not args.in_place:
        return guarded_pipeline(args)
    run = Run(skip_build=args.skip_build)
    only = {int(x) for x in args.only.split(",")} if args.only else None
    print(f"Selia local pipeline run {run.id}\n  commit {run.state['commit']} ({run.state['branch']})"
          f"{'  [DIRTY WORKING TREE]' if run.state['dirty'] else ''}\n  evidence {run.dir.relative_to(ROOT)}\n", flush=True)
    for st in STAGES:
        if only and st.num not in only:
            continue
        if st.num < args.from_stage:
            continue
        if run.skip_build and st.key in ("build", "trivy", "sbom", "staging"):
            res = {"status": "BLOCKED", "exit_code": None, "duration_s": 0, "diagnostics": ["skipped by --skip-build"]}
        else:
            # A prerequisite that ran in this invocation and did not pass blocks the stage.
            # (Partial runs never reach ACCEPTED, so skipping unrun prerequisites is safe.)
            missing = [r for r in st.requires if r in run.results and run.results[r]["status"] != "PASS"]
            if missing:
                res = {"status": "BLOCKED", "exit_code": None, "duration_s": 0,
                       "diagnostics": [f"prerequisite stage(s) did not pass: {', '.join(missing)}"]}
            else:
                log = run.dir / f"{st.num:02d}-{st.key}.log"
                print(f"[{st.num:02d}] {st.title} ... (timeout {st.timeout}s)", flush=True)
                code, timed_out, secs = run_logged(st.cmd(run), log, st.timeout, st.env(run))
                status = "PASS" if code == 0 else ("BLOCKED" if code == 2 else "FAIL")
                diag = log_tail(log) if status != "PASS" else []
                if timed_out:
                    diag = [f"TIMEOUT after {st.timeout}s: process tree killed"] + diag
                res = {"status": status, "exit_code": code, "duration_s": secs, "timed_out": timed_out,
                       "log": str(log.relative_to(ROOT)).replace("\\", "/"), "diagnostics": diag}
        res.update({"stage": st.num, "key": st.key, "title": st.title, "timeout_s": st.timeout, "finished_utc": utc_now()})
        run.results[st.key] = res
        drift = check_integrity()
        if drift:
            run.invalidated = drift
            print(f"INVALIDATED: {drift}", flush=True)
        with open(run.dir / "stages.jsonl", "a", encoding="utf-8") as fh:
            fh.write(json.dumps(res, ensure_ascii=False) + "\n")
        print(f"[{st.num:02d}] {res['status']:<7} {st.title} ({res['duration_s']}s)", flush=True)
        if res["status"] != "PASS":
            for line in res["diagnostics"][-8:]:
                print(f"       | {line}", flush=True)
        if run.invalidated:
            break
    return write_final_report(run, partial=bool(only or args.from_stage > 1))


def write_final_report(run: Run, partial: bool) -> int:
    """Stage 21: final acceptance report."""
    statuses = {k: v["status"] for k, v in run.results.items()}
    expected = len(STAGES)
    accepted = (not partial and len(statuses) == expected and all(s == "PASS" for s in statuses.values())
                and not run.state["dirty"] and run.state.get("snapshot") and not run.invalidated)
    verdict = ("INVALIDATED" if run.invalidated else "ACCEPTED" if accepted else ("PARTIAL_RUN" if partial else "REJECTED"))
    image = json.loads((run.dir / "image.json").read_text(encoding="utf-8")) if (run.dir / "image.json").exists() else None
    summary = {"run_id": run.id, "generated_utc": utc_now(), "source": run.state, "image_tag": run.tag, "image": image,
               "verdict": verdict, "counts": {s: list(statuses.values()).count(s) for s in ("PASS", "FAIL", "BLOCKED")},
               "deployable": accepted, "stages": list(run.results.values())}
    if run.invalidated:
        summary["invalidated"] = run.invalidated
    if not run.state.get("snapshot"):
        summary["note_snapshot"] = "Run in the shared working tree (--in-place): never ACCEPTED."
    if run.state["dirty"]:
        summary["note"] = "Working tree had uncommitted changes: a dirty run can never be ACCEPTED for deployment."
    (run.dir / "summary.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False), encoding="utf-8")
    lines = [f"# Local pipeline run {run.id}", "",
             f"- **Verdict:** {verdict}", f"- **Commit:** `{run.state['commit']}` on `{run.state['branch']}`"
             f"{' (dirty working tree)' if run.state['dirty'] else ''}",
             f"- **Image:** `{run.tag}`" + (f" (id `{image['id']}`)" if image else ""), "",
             "| # | Stage | Status | Exit | Duration (s) | Timeout (s) |", "|---|---|---|---|---|---|"]
    for r in run.results.values():
        lines.append(f"| {r['stage']} | {r['title']} | {r['status']} | {r['exit_code']} | {r['duration_s']} | {r['timeout_s']} |")
    lines.append(f"| 21 | Final acceptance report | {'PASS' if accepted else verdict} | | | |")
    failed = [r for r in run.results.values() if r["status"] != "PASS"]
    if failed:
        lines += ["", "## Diagnostics"]
        for r in failed:
            lines += ["", f"### {r['stage']}. {r['title']}: {r['status']}", "```"] + r["diagnostics"][-15:] + ["```"]
    (run.dir / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\n[21] Final acceptance report: {verdict} -> {(run.dir / 'summary.md').relative_to(ROOT)}")
    return 0 if accepted else 1


# ----------------------------------------------------------------------------- production
def compose(project: str, files: List[str], *args: str, timeout: int = 600, capture: bool = False) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", "compose", "-p", project, *files, *args], cwd=ROOT, timeout=timeout,
                          capture_output=capture, text=True)


def init_prod_env(_args) -> int:
    if PROD_ENV.exists():
        print(f"{PROD_ENV.relative_to(ROOT)} already exists; not overwriting (secrets would change).")
        return 0
    sys.path.insert(0, str(CHECKS))
    from common import generate_stack_env
    out = [f"{k}={v}" for k, v in generate_stack_env(ROOT / "infra" / "selia-prod.env.example").items()]
    PROD_ENV.write_text("# Generated by scripts/local/selia_local.py init-prod-env. NEVER commit.\n" + "\n".join(out) + "\n", encoding="utf-8")
    print(f"Created {PROD_ENV.relative_to(ROOT)} with fresh random secrets (values not printed).")
    return 0


def _record_release(entry: dict) -> None:
    RELEASES.parent.mkdir(parents=True, exist_ok=True)
    with open(RELEASES, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")


def _prod_running() -> bool:
    out = subprocess.run(["docker", "ps", "--filter", "name=selia-prod-postgres", "--format", "{{.Names}}"],
                         capture_output=True, text=True).stdout
    return "selia-prod-postgres" in out


def backup(_args) -> int:
    if not PROD_ENV.exists():
        print("BLOCKED: infra/selia-prod.env does not exist (run init-prod-env first).")
        return 2
    if not _prod_running():
        print("BLOCKED: local production database container selia-prod-postgres is not running.")
        return 2
    env = load_env_file(PROD_ENV)
    out_dir = ROOT / "backups" / "prod"
    cmd = [PY, "scripts/pg_backup.py", "backup", "--container", "selia-prod-postgres",
           "--db", env.get("POSTGRES_DB", "sales_ai_db"), "--out", str(out_dir)]
    r = subprocess.run(cmd, cwd=ROOT, env={**os.environ, "BACKUP_ENCRYPTION_KEY": env["BACKUP_ENCRYPTION_KEY"]})
    return r.returncode


def restore(args) -> int:
    if not PROD_ENV.exists() or not _prod_running():
        print("BLOCKED: local production stack is not initialised or not running.")
        return 2
    env = load_env_file(PROD_ENV)
    cmd = [PY, "scripts/pg_backup.py", "restore", "--container", "selia-prod-postgres",
           "--file", args.file, "--target-db", args.target_db]
    r = subprocess.run(cmd, cwd=ROOT, env={**os.environ, "BACKUP_ENCRYPTION_KEY": env["BACKUP_ENCRYPTION_KEY"]})
    if r.returncode == 0:
        print(f"Restored into NEW database '{args.target_db}'. The running release still uses "
              f"'{env.get('POSTGRES_DB', 'sales_ai_db')}'. To switch, set POSTGRES_DB={args.target_db} in "
              "infra/selia-prod.env and redeploy the same image (see docs/BACKUP_AND_RESTORE.md).")
    return r.returncode


def _deploy_image(tag: str, run_id: str, reason: str) -> int:
    env = {**os.environ, "APP_IMAGE": tag}
    sys.path.insert(0, str(CHECKS))
    from common import sync_models_volume
    # Never change the model files under a running production API: a changed or damaged
    # volume is refused while selia-prod-api runs (stop production first, then deploy).
    running = subprocess.run(["docker", "ps", "-q", "--filter", "name=^selia-prod-api$"],
                             capture_output=True, text=True).stdout.strip() != ""
    ok_models, detail = sync_models_volume("selia-prod-models", tag, load_env_file(PROD_ENV), in_use=running)
    print(("speech models: " if ok_models else "REFUSED: speech models: ") + detail, flush=True)
    if not ok_models:
        return 1
    print(f"Deploying {tag} to local production (project {PROD_PROJECT}) ...", flush=True)
    r = subprocess.run(["docker", "compose", "-p", PROD_PROJECT, *PROD_COMPOSE, "up", "-d", "--no-build",
                        "--wait", "--wait-timeout", "300"], cwd=ROOT, env=env, timeout=900)
    ok = r.returncode == 0
    smoke = verify_production(None) if ok else 1
    entry = {"time_utc": utc_now(), "action": reason, "image": tag, "run_id": run_id,
             "compose_exit": r.returncode, "smoke_exit": smoke, "result": "SUCCESS" if ok and smoke == 0 else "FAILED"}
    _record_release(entry)
    print(json.dumps(entry, indent=1))
    return 0 if entry["result"] == "SUCCESS" else 1


def deploy(args) -> int:
    summary_path = EVIDENCE / args.run / "summary.json"
    if not summary_path.exists():
        print(f"BLOCKED: no pipeline run {args.run}.")
        return 2
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    head = git("rev-parse", "HEAD")
    if summary["verdict"] != "ACCEPTED":
        print(f"REFUSED: run {args.run} verdict is {summary['verdict']}; only ACCEPTED runs can be deployed.")
        return 1
    if summary["source"]["commit"] != head:
        print(f"REFUSED: run was for {summary['source']['commit'][:7]} but HEAD is {head[:7]}.")
        return 1
    if not PROD_ENV.exists():
        print("BLOCKED: infra/selia-prod.env missing; run: scripts/local/selia_local.py init-prod-env")
        return 2
    if not args.yes:
        print("Deployment needs explicit authorisation: re-run with --yes (deploy.ps1 -Yes).")
        return 2
    if _prod_running():
        print("Backing up the current production database before deploying ...", flush=True)
        if backup(None) != 0:
            print("REFUSED: pre-deployment backup failed; nothing was changed.")
            return 1
    return _deploy_image(summary["image_tag"], args.run, "deploy")


def verify_production(_args) -> int:
    return subprocess.run([PY, str(CHECKS / "staging_verify.py"), "--verify-running", "--project", PROD_PROJECT,
                           "--base-url", "https://localhost:8443"], cwd=ROOT).returncode


def rollback(args) -> int:
    history = [json.loads(l) for l in RELEASES.read_text(encoding="utf-8").splitlines()] if RELEASES.exists() else []
    good = [h for h in history if h["result"] == "SUCCESS"]
    if args.to:
        target = args.to
    else:
        if len(good) < 2:
            print("BLOCKED: no previous successful release recorded to roll back to.")
            return 2
        target = good[-2]["image"]
    if subprocess.run(["docker", "image", "inspect", target], capture_output=True).returncode != 0:
        print(f"BLOCKED: image {target} is not present locally.")
        return 2
    if not args.yes:
        print(f"Rollback target: {target}. Re-run with --yes to apply (rollback.ps1 -Yes).")
        return 2
    return _deploy_image(target, "rollback", "rollback")


def test_env(args) -> int:
    return subprocess.run([PY, str(CHECKS / "test_infra.py"), args.action], cwd=ROOT).returncode


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Selia local CI/CD")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("preflight")
    pp = sub.add_parser("pipeline")
    pp.add_argument("--from", dest="from_stage", type=int, default=1)
    pp.add_argument("--only", default="")
    pp.add_argument("--skip-build", action="store_true")
    pp.add_argument("--in-snapshot", action="store_true", help=argparse.SUPPRESS)
    pp.add_argument("--in-place", action="store_true",
                    help="developer run in the shared working tree (no lock, no snapshot, never ACCEPTED)")
    te = sub.add_parser("test-env")
    te.add_argument("action", choices=["up", "down", "status"])
    sub.add_parser("init-prod-env")
    d = sub.add_parser("deploy")
    d.add_argument("--run", required=True)
    d.add_argument("--yes", action="store_true")
    sub.add_parser("verify-production")
    sub.add_parser("backup")
    r = sub.add_parser("restore")
    r.add_argument("--file", required=True)
    r.add_argument("--target-db", required=True)
    rb = sub.add_parser("rollback")
    rb.add_argument("--to")
    rb.add_argument("--yes", action="store_true")
    a = p.parse_args(argv)
    if a.cmd == "preflight":
        return subprocess.run([PY, str(CHECKS / "preflight.py")], cwd=ROOT).returncode
    return {"pipeline": run_pipeline, "test-env": test_env, "init-prod-env": init_prod_env, "deploy": deploy,
            "verify-production": verify_production, "backup": backup, "restore": restore,
            "rollback": rollback}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
