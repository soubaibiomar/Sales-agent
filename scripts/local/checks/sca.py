"""
Stage 7: known vulnerabilities in every dependency set that Selia ships.
  1. pip-audit over requirements.txt (backend);
  2. Trivy over the mobile and desktop lockfiles, npm and cargo (native_lockfiles.py).
Both always run, so one log shows every finding. The worst result wins: FAIL, then BLOCKED.
"""
import argparse
import subprocess
import sys
from pathlib import Path

from common import BLOCKED, FAIL, PASS, ROOT, out

CHECKS = Path(__file__).resolve().parent


def worst(codes) -> int:
    if any(c not in (PASS, BLOCKED) for c in codes):
        return FAIL
    return BLOCKED if BLOCKED in codes else PASS


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    codes = []
    for title, cmd in (
        ("pip-audit (requirements.txt)",
         [sys.executable, "-m", "pip_audit", "-r", "requirements.txt", "--progress-spinner", "off"]),
        ("Trivy (mobile and desktop lockfiles)",
         [sys.executable, str(CHECKS / "native_lockfiles.py"), "--out", a.out]),
    ):
        out(f"== {title}")
        codes.append(subprocess.run(cmd, cwd=ROOT).returncode)
        out(f"== {title}: exit {codes[-1]}")
    return worst(codes)


if __name__ == "__main__":
    raise SystemExit(main())
