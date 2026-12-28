"""
Workspace and pipeline ownership safeguards for the Selia local pipeline.

Why: an earlier development session committed another session's unfinished model-lifecycle
work while validation was in progress, so release evidence no longer matched one intended
source tree. These safeguards make that impossible for a pipeline run:

1. Exclusive pipeline lock  (<git-common-dir>/selia-pipeline.lock)
   Created atomically (O_CREAT|O_EXCL). It records pid, host, commit and start time. A second
   pipeline refuses to start while the holder process is alive; a lock left by a dead process
   is moved aside as *.stale-<utc> (kept for the record) and taken over.

2. Committed-source snapshot
   The full pipeline never runs in the shared working tree. It runs in a detached git worktree
   checked out at the exact candidate commit (outside the repository). Edits, checkouts or
   commits made in the main checkout during the run cannot reach the tests, scans, image or
   evidence. The run's evidence is copied back into evidence/local-pipeline/<run-id>/.

3. Integrity re-check
   Inside the snapshot, HEAD and the tracked source tree are re-verified after every stage
   (evidence/ excluded). Any drift aborts the run with verdict INVALIDATED.

4. Commit guard (git pre-commit hook in .githooks/, enabled with core.hooksPath)
   Refuses commits in this checkout while a live pipeline holds the lock, and while another
   owner holds the workspace lease (selia-workspace.lease) — set SELIA_WORKSPACE_OWNER to the
   lease owner's name to commit as the owner.

CLI:  python scripts/local/pipeline_guard.py status | lease-claim OWNER [--hours H] [--purpose P]
                                             | lease-release OWNER | check-commit
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional

ROOT = Path(__file__).resolve().parents[2]
SNAPSHOT_BASE = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "selia-pipeline" / "snapshots"


def _utc(dt: Optional[datetime] = None) -> str:
    return (dt or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")


def git(*args: str, cwd: Path = ROOT, check: bool = False) -> str:
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    if check and r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {r.stderr.strip()}")
    return r.stdout.strip()


def git_common_dir(cwd: Path = ROOT) -> Path:
    p = Path(git("rev-parse", "--git-common-dir", cwd=cwd))
    return p if p.is_absolute() else (cwd / p).resolve()


def lock_path(cwd: Path = ROOT) -> Path:
    return git_common_dir(cwd) / "selia-pipeline.lock"


def lease_path(cwd: Path = ROOT) -> Path:
    return git_common_dir(cwd) / "selia-workspace.lease"


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH", "/FO", "CSV"],
                             capture_output=True, text=True).stdout
        return f'"{pid}"' in out
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def read_json(path: Path) -> Optional[dict]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


# ----------------------------------------------------------------------------- lock
class LockHeld(RuntimeError):
    pass


def acquire_lock(commit: str, purpose: str) -> dict:
    path = lock_path()
    info = {"pid": os.getpid(), "host": socket.gethostname(), "commit": commit, "purpose": purpose,
            "started_utc": _utc(), "token": os.urandom(8).hex()}
    for _ in range(2):
        try:
            fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            held = read_json(path) or {}
            if held.get("host") == socket.gethostname() and not pid_alive(int(held.get("pid", 0))):
                stale = path.with_name(f"{path.name}.stale-{_utc().replace(':', '')}")
                path.replace(stale)
                info["took_over_stale_lock"] = str(stale.name)
                continue
            raise LockHeld(f"pipeline lock held by pid {held.get('pid')} on {held.get('host')} for commit "
                           f"{str(held.get('commit'))[:7]} since {held.get('started_utc')} ({held.get('purpose')})")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(info, fh, indent=1)
        return info
    raise LockHeld("could not acquire the pipeline lock")


def release_lock(info: dict) -> None:
    path = lock_path()
    held = read_json(path)
    if held and held.get("token") == info.get("token"):
        path.unlink(missing_ok=True)


def live_lock() -> Optional[dict]:
    held = read_json(lock_path())
    if held and (held.get("host") != socket.gethostname() or pid_alive(int(held.get("pid", 0)))):
        return held
    return None


# ----------------------------------------------------------------------------- lease
def live_lease() -> Optional[dict]:
    lease = read_json(lease_path())
    if not lease:
        return None
    try:
        if datetime.strptime(lease["expires_utc"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc) < datetime.now(timezone.utc):
            return None
    except (KeyError, ValueError):
        return None
    return lease


def claim_lease(owner: str, hours: float, purpose: str) -> int:
    cur = live_lease()
    if cur and cur["owner"] != owner:
        print(f"REFUSED: workspace leased by {cur['owner']} until {cur['expires_utc']} ({cur.get('purpose')})")
        return 1
    lease = {"owner": owner, "purpose": purpose, "claimed_utc": _utc(),
             "expires_utc": _utc(datetime.now(timezone.utc) + timedelta(hours=hours)), "head": git("rev-parse", "HEAD")}
    lease_path().write_text(json.dumps(lease, indent=1), encoding="utf-8")
    print(f"workspace leased to {owner} until {lease['expires_utc']}")
    return 0


def release_lease(owner: str) -> int:
    cur = live_lease()
    if cur and cur["owner"] != owner:
        print(f"REFUSED: lease belongs to {cur['owner']}")
        return 1
    lease_path().unlink(missing_ok=True)
    print("workspace lease released")
    return 0


def check_commit() -> int:
    """Used by .githooks/pre-commit."""
    held = live_lock()
    if held and os.environ.get("SELIA_PIPELINE_LOCK_TOKEN") != held.get("token"):
        print(f"selia guard: commit refused, a local pipeline is validating commit {str(held.get('commit'))[:7]} "
              f"(pid {held.get('pid')}, since {held.get('started_utc')}). Wait for it to finish.", file=sys.stderr)
        return 1
    lease = live_lease()
    if lease and os.environ.get("SELIA_WORKSPACE_OWNER") != lease["owner"]:
        print(f"selia guard: commit refused, workspace leased by '{lease['owner']}' until {lease['expires_utc']} "
              f"({lease.get('purpose')}). Commit as the owner with SELIA_WORKSPACE_OWNER={lease['owner']}, "
              "or ask the owner to release the lease.", file=sys.stderr)
        return 1
    return 0


# ----------------------------------------------------------------------------- snapshot
def tracked_drift(cwd: Path) -> List[str]:
    """Tracked-source changes in cwd, ignoring evidence output and ignored files."""
    out = git("status", "--porcelain", "--untracked-files=all", "--", ".", ":(exclude)evidence", cwd=cwd)
    return [l for l in out.splitlines() if l.strip()]


def create_snapshot(commit: str) -> Path:
    SNAPSHOT_BASE.mkdir(parents=True, exist_ok=True)
    path = SNAPSHOT_BASE / f"{commit[:12]}-{os.getpid()}"
    if path.exists():
        remove_snapshot(path)
    git("worktree", "add", "--detach", str(path), commit, check=True)
    venv = ROOT / ".venv"
    if venv.exists():
        if os.name == "nt":
            subprocess.run(["cmd", "/c", "mklink", "/J", str(path / ".venv"), str(venv)], capture_output=True, check=True)
        else:
            (path / ".venv").symlink_to(venv)
    head = git("rev-parse", "HEAD", cwd=path)
    if head != commit or tracked_drift(path):
        raise RuntimeError(f"snapshot at {path} does not match {commit}")
    return path


def remove_snapshot(path: Path) -> None:
    venv = path / ".venv"
    if venv.exists() or venv.is_symlink():
        # Remove only the junction/link itself, never the shared virtualenv it points to.
        if os.name == "nt":
            subprocess.run(["cmd", "/c", "rmdir", str(venv)], capture_output=True)
        else:
            venv.unlink()
    git("worktree", "remove", "--force", str(path))
    if path.exists():
        shutil.rmtree(path, ignore_errors=True)
    git("worktree", "prune")


def status() -> int:
    print(json.dumps({"head": git("rev-parse", "HEAD"), "branch": git("rev-parse", "--abbrev-ref", "HEAD"),
                      "dirty": git("status", "--porcelain").splitlines()[:20], "pipeline_lock": live_lock(),
                      "workspace_lease": live_lease(), "worktrees": git("worktree", "list").splitlines(),
                      "hooks_path": git("config", "--get", "core.hooksPath")}, indent=1))
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    sub.add_parser("check-commit")
    c = sub.add_parser("lease-claim")
    c.add_argument("owner")
    c.add_argument("--hours", type=float, default=4)
    c.add_argument("--purpose", default="")
    r = sub.add_parser("lease-release")
    r.add_argument("owner")
    a = p.parse_args(argv)
    if a.cmd == "status":
        return status()
    if a.cmd == "check-commit":
        return check_commit()
    if a.cmd == "lease-claim":
        return claim_lease(a.owner, a.hours, a.purpose)
    return release_lease(a.owner)


if __name__ == "__main__":
    sys.exit(main())
