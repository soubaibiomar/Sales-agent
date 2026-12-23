"""
Stage 7, second half: vulnerability scan of the mobile (Capacitor) and desktop (Tauri)
lockfiles with the pinned local Trivy image. pip-audit only sees requirements.txt, and the
stage 18 image scan never sees these files, because the image does not contain apps/.

FAIL on a HIGH/CRITICAL vulnerability that has a fix (same gate as trivy_scan.py); anything
else is listed but does not fail. Two rules keep a clean result honest:
  * --include-dev-deps: Trivy skips npm devDependencies by default, and @capacitor/android
    and the Capacitor CLI are devDependencies although their code ships in (or builds) the app;
  * every package of every lockfile must be in the Trivy report, otherwise FAIL.
Only the lockfiles are mounted (read-only copies), never node_modules or build output.
"""
import argparse
import json
import shutil
import subprocess
import tempfile
import tomllib
import uuid
from pathlib import Path

from common import BLOCKED, FAIL, PASS, ROOT, out
from trivy_scan import IMAGE

LOCKFILES = ("apps/mobile/package-lock.json", "apps/desktop/package-lock.json",
             "apps/desktop/src-tauri/Cargo.lock")
GATED = ("HIGH", "CRITICAL")
REPORT = "trivy-native-lockfiles.json"


def locked_packages(path: Path) -> set:
    """(name, version) of every third-party or workspace package that the lockfile pins."""
    if path.name == "Cargo.lock":
        return {(p["name"], p["version"]) for p in tomllib.loads(path.read_text(encoding="utf-8"))["package"]}
    entries = json.loads(path.read_text(encoding="utf-8"))["packages"]
    return {(e.get("name") or key.rsplit("node_modules/", 1)[-1], e["version"])
            for key, e in entries.items() if key and not e.get("link")}


def evaluate(report: dict, expected: dict) -> tuple:
    """Returns (gated, other, problems): fixable HIGH/CRITICAL, all other findings, coverage gaps."""
    results = {r["Target"]: r for r in report.get("Results") or []}
    gated, other, problems = [], [], []
    for target, packages in expected.items():
        res = results.get(target)
        if res is None:
            problems.append(f"{target}: not in the Trivy report")
            continue
        missing = packages - {(p.get("Name"), p.get("Version")) for p in res.get("Packages") or []}
        if missing:
            sample = ", ".join(f"{n}@{v}" for n, v in sorted(missing)[:5])
            problems.append(f"{target}: {len(missing)} of {len(packages)} locked packages were not scanned ({sample})")
    for target, res in results.items():
        for v in res.get("Vulnerabilities") or []:
            row = (v["Severity"], v["VulnerabilityID"], f"{v['PkgName']}@{v.get('InstalledVersion')}",
                   f"fixed: {v.get('FixedVersion') or 'none'}", target)
            (gated if v["Severity"] in GATED and v.get("FixedVersion") else other).append(row)
    return gated, other, problems


def trivy_command(src: Path, out_dir: Path, name: str) -> list:
    return ["docker", "run", "--rm", "--name", name, "-v", "selia-trivy-cache:/root/.cache/",
            "-v", f"{src}:/src:ro", "-v", f"{out_dir}:/out", IMAGE, "fs", "--quiet", "--scanners", "vuln",
            "--include-dev-deps", "--format", "json", "--output", f"/out/{REPORT}", "/src"]


def scan(root: Path, out_dir: Path, timeout: int = 420) -> int:
    missing = [rel for rel in LOCKFILES if not (root / rel).is_file()]
    if missing:
        out(f"FAIL: lockfile(s) missing: {', '.join(missing)}")
        return FAIL
    if subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True, timeout=30).returncode != 0:
        out(f"BLOCKED: {IMAGE} not present locally")
        return BLOCKED
    out_dir.mkdir(parents=True, exist_ok=True)
    report_path = out_dir / REPORT
    report_path.unlink(missing_ok=True)     # an old report must never stand in for this scan
    name = f"selia-native-lockfiles-{uuid.uuid4().hex[:8]}"
    with tempfile.TemporaryDirectory(prefix="selia-lockfiles-") as tmp:
        for rel in LOCKFILES:
            (Path(tmp) / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(root / rel, Path(tmp) / rel)
        try:
            r = subprocess.run(trivy_command(Path(tmp), out_dir, name), capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=60)
            out(f"BLOCKED: Trivy did not finish within {timeout}s")
            return BLOCKED
    if r.returncode != 0 or not report_path.exists():
        out((r.stdout + r.stderr)[-2000:])
        out(f"BLOCKED: Trivy exited {r.returncode} without a usable report (vulnerability database or Docker problem)")
        return BLOCKED
    expected = {rel: locked_packages(root / rel) for rel in LOCKFILES}
    gated, other, problems = evaluate(json.loads(report_path.read_text(encoding="utf-8")), expected)
    for rel, packages in expected.items():
        out(f"  {rel}: {len(packages)} locked packages")
    for row in gated[:60]:
        out("  FIXABLE  " + " ".join(row))
    for row in other[:60]:
        out("  info     " + " ".join(row))
    for p in problems:
        out("  COVERAGE " + p)
    if gated or problems:
        out(f"FAIL: {len(gated)} fixable HIGH/CRITICAL vulnerabilities, {len(problems)} coverage problems -> {REPORT}")
        return FAIL
    out(f"Native lockfiles PASS: no fixable HIGH/CRITICAL in {len(LOCKFILES)} lockfiles "
        f"({len(other)} other findings) -> {REPORT}")
    return PASS


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True, help="directory for the full JSON report")
    ap.add_argument("--root", default=str(ROOT), help="checkout whose lockfiles are scanned")
    a = ap.parse_args()
    return scan(Path(a.root).resolve(), Path(a.out).resolve())


if __name__ == "__main__":
    raise SystemExit(main())
