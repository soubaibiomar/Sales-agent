"""
Stage 3: dependency verification. The interpreter that runs the tests must have exactly the
pinned versions of requirements.txt / requirements-dev.txt, a consistent dependency graph
(pip check) and the scanning tools. Missing tools are BLOCKED (owner installs them once:
`python -m pip install -r requirements-dev.txt`); version drift is FAIL.
"""
import re
import subprocess
import sys
from importlib import metadata

from common import BLOCKED, FAIL, PASS, ROOT, out

TOOL_IMAGES = ["zricethezav/gitleaks:v8.30.1", "aquasec/trivy:0.76.2"]


def pins(path):
    for line in (ROOT / path).read_text(encoding="utf-8").splitlines():
        line = line.split("#")[0].strip()
        m = re.match(r"^([A-Za-z0-9_.\-\[\]]+)==([^\s;]+)", line)
        if m:
            yield re.sub(r"\[.*\]", "", m.group(1)), m.group(2)


def main() -> int:
    out(f"Python {sys.version.split()[0]} at {sys.executable}")
    drift, missing = [], []
    for req in ("requirements.txt", "requirements-dev.txt"):
        for name, want in pins(req):
            try:
                have = metadata.version(name)
            except metadata.PackageNotFoundError:
                missing.append(f"{name}=={want} ({req})")
                continue
            if have != want:
                drift.append(f"{name}: installed {have}, pinned {want} ({req})")
    blocked = []
    for mod, pkg in (("bandit", "bandit"), ("pip_audit", "pip-audit"), ("pytest_timeout", "pytest-timeout")):
        try:
            __import__(mod)
        except ImportError:
            blocked.append(f"tool {pkg} is not installed (python -m pip install {pkg})")
    for img in TOOL_IMAGES:
        r = subprocess.run(["docker", "image", "inspect", img], capture_output=True, timeout=30)
        if r.returncode != 0:
            blocked.append(f"Docker image {img} not present locally (docker pull {img})")
    r = subprocess.run([sys.executable, "-m", "pip", "check"], capture_output=True, text=True, timeout=120)
    pip_check_ok = r.returncode == 0
    out("pip check: " + ("OK" if pip_check_ok else "PROBLEMS"))
    if not pip_check_ok:
        out(r.stdout.strip()[:2000])
    for d in drift:
        out("  DRIFT   " + d)
    for m in missing:
        out("  MISSING " + m)
    for b in blocked:
        out("  BLOCKED " + b)
    if blocked or missing:
        return BLOCKED
    if drift or not pip_check_ok:
        return FAIL
    out("Dependencies PASS: every pinned package matches and pip check is clean")
    return PASS


if __name__ == "__main__":
    raise SystemExit(main())
