"""
Stage 8: Git secret scan of the COMPLETE reachable history (all refs), with the pinned
Gitleaks image, offline. The hosted gitleaks-action scanned the pushed commit range, which
broke after the owner-approved history rewrite (its "before" commit no longer existed);
scanning --all every time has no range to go stale. Findings are redacted in the report.
"""
import argparse
import json
import os
import subprocess
from pathlib import Path

from common import BLOCKED, FAIL, PASS, ROOT, out

IMAGE = "zricethezav/gitleaks:v8.30.1"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    out_path = Path(a.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True, timeout=30).returncode != 0:
        out(f"BLOCKED: {IMAGE} not present locally")
        return BLOCKED
    commits = subprocess.run(["git", "rev-list", "--all", "--count"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    out(f"Scanning {commits} commits reachable from all refs")
    cmd = ["docker", "run", "--rm", "--network", "none",
           "-e", "GIT_CONFIG_COUNT=1", "-e", "GIT_CONFIG_KEY_0=safe.directory", "-e", "GIT_CONFIG_VALUE_0=*",
           "-v", f"{ROOT}:/repo:ro", "-v", f"{out_path.parent}:/out",
           IMAGE, "git", "/repo", "--log-opts=--all", "--redact", "--no-banner",
           "--report-format", "json", "--report-path", f"/out/{out_path.name}", "--exit-code", "3"]
    if (ROOT / ".gitleaks.toml").exists():
        cmd += ["--config", "/repo/.gitleaks.toml"]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=800)
    text = (r.stdout + r.stderr).strip()
    out(text[-2500:])
    if r.returncode == 0:
        out("Gitleaks PASS: no secrets in the reachable history")
        return PASS
    if r.returncode == 3:
        try:
            findings = json.loads(out_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            findings = []
        out(f"FAIL: {len(findings)} finding(s) (secrets redacted):")
        for f in findings[:50]:
            out(f"  {f.get('RuleID')} {f.get('File')}:{f.get('StartLine')} commit {str(f.get('Commit'))[:7]}")
        return FAIL
    out(f"FAIL: gitleaks exited {r.returncode}")
    return FAIL


if __name__ == "__main__":
    raise SystemExit(main())
