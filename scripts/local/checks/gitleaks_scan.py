"""
Stage 8: Git secret scan of the COMPLETE reachable history (all refs), with the pinned
Gitleaks image, offline. The hosted gitleaks-action scanned the pushed commit range, which
broke after the owner-approved history rewrite (its "before" commit no longer existed);
scanning --all every time has no range to go stale. Findings are redacted in the report.

Two scans, because `git log -p` shows no changes for a merge commit, so a secret added while
resolving a conflict was never read: one for the regular commits, one for the merges. Gitleaks also
exits 0 when git refuses the range or finds nothing in it, so a scan that read no commit although
the range has some fails the stage.

The pipeline runs in a linked worktree, whose .git is a file with a host path that means nothing in
the container: from 2026-12-03 to 2026-12-26 every guarded run read 0 commits and still passed. So the
shared git directory is mounted by itself and named in GIT_DIR.
"""
import argparse
import json
import re
import subprocess
from pathlib import Path

from common import BLOCKED, FAIL, PASS, ROOT, out

IMAGE = "zricethezav/gitleaks:v8.30.1"
# name -> (filter for git rev-list, extra options for git log)
SCANS = {"regular": ("--no-merges", ""), "merge": ("--merges", " --diff-merges=first-parent")}


def scan_verdict(expected: int, exit_code: int, log: str) -> str:
    """"" when the scan is good, "findings", or why it proves nothing."""
    if exit_code == 3:
        return "findings"
    if exit_code != 0:
        return f"gitleaks exited {exit_code}"
    scanned = re.search(r"(\d+) commits scanned", log)
    if not scanned:
        return "gitleaks did not say how many commits it read"
    # Not an equality: a commit without a text change (empty, or a merge that took one side as it was) is not counted.
    if expected > 0 and int(scanned.group(1)) == 0:
        return f"0 commits scanned, but the range has {expected}"
    return ""


def scan(kind: str, revisions: str, repo: Path, report: Path) -> bool:
    only, log_opts = SCANS[kind]
    counted = subprocess.run(["git", "rev-list", "--count", only, *revisions.split()], cwd=repo, capture_output=True, text=True)
    if counted.returncode != 0:
        out(f"FAIL ({kind} commits): git refused the range {revisions!r}: {counted.stderr.strip()[:200]}")
        return False
    expected = int(counted.stdout)
    out(f"Scanning {expected} {kind} commits reachable from {revisions}")
    common = subprocess.run(["git", "rev-parse", "--git-common-dir"], cwd=repo, capture_output=True, text=True).stdout.strip()
    git_dir = (repo / common).resolve()  # an absolute answer (linked worktree) replaces repo
    report.unlink(missing_ok=True)
    cmd = ["docker", "run", "--rm", "--network", "none",
           "-e", "GIT_CONFIG_COUNT=1", "-e", "GIT_CONFIG_KEY_0=safe.directory", "-e", "GIT_CONFIG_VALUE_0=*",
           "-e", "GIT_DIR=/git", "-v", f"{git_dir}:/git:ro",
           "-v", f"{repo}:/repo:ro", "-v", f"{report.parent}:/out",
           IMAGE, "git", "/repo", f"--log-opts={revisions} {only}{log_opts}", "--redact", "--no-banner", "--no-color",
           "--report-format", "json", "--report-path", f"/out/{report.name}", "--exit-code", "3"]
    if (repo / ".gitleaks.toml").exists():
        cmd += ["--config", "/repo/.gitleaks.toml"]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=400)
    text = (r.stdout + r.stderr).strip()
    out(text[-2500:])
    problem = scan_verdict(expected, r.returncode, text)
    if problem == "findings":
        try:
            findings = json.loads(report.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            findings = []
        out(f"FAIL ({kind} commits): {len(findings)} finding(s) (secrets redacted):")
        for f in findings[:50]:
            out(f"  {f.get('RuleID')} {f.get('File')}:{f.get('StartLine')} commit {str(f.get('Commit'))[:7]}")
    elif problem:
        out(f"FAIL ({kind} commits): {problem}")
    return not problem


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--revisions", default="--all", help="what git log should cover (default: every ref)")
    ap.add_argument("--repo", type=Path, default=ROOT)
    a = ap.parse_args()
    out_path = Path(a.out).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True, timeout=30).returncode != 0:
        out(f"BLOCKED: {IMAGE} not present locally")
        return BLOCKED
    # The merge report goes beside the first one, e.g. gitleaks.json and gitleaks-merges.json.
    good = [scan("regular", a.revisions, a.repo.resolve(), out_path),
            scan("merge", a.revisions, a.repo.resolve(), out_path.with_name(f"{out_path.stem}-merges{out_path.suffix}"))]
    if all(good):
        out("Gitleaks PASS: no secrets in the reachable history, merge commits included")
        return PASS
    return FAIL


if __name__ == "__main__":
    raise SystemExit(main())
