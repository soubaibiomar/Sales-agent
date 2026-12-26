"""
Stage 7, second half: vulnerability scan of the mobile (Capacitor), Android (Gradle) and desktop
(Tauri) lockfiles with the pinned local Trivy image. pip-audit only sees requirements.txt, and the
stage 18 image scan never sees these files, because the image does not contain apps/.

FAIL on a HIGH/CRITICAL vulnerability that has a fix (same gate as trivy_scan.py); anything
else is listed but does not fail. Two rules keep a clean result honest:
  * --include-dev-deps: Trivy skips npm devDependencies by default, and @capacitor/android
    and the Capacitor CLI are devDependencies although their code ships in (or builds) the app;
  * every package of every lockfile must be in the Trivy report, otherwise FAIL.
The Gradle lockfiles come from scripts/local/gradle_locks.py, because the Android project itself is
generated and not committed. Missing, empty or outdated Gradle lockfiles are a FAIL, never a skip.
For Gradle the gate covers the packages that are packed into the release app. Fixable findings that
exist only in Android build or test tools are counted and printed as BUILD-TOOL and do not fail:
Google pins those versions inside the Android Gradle Plugin, and they never reach a phone.
Only the lockfiles are mounted (read-only copies), never node_modules or build output.
"""
import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import tomllib
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import BLOCKED, FAIL, PASS, ROOT, out
from gradle_locks import source_versions
from trivy_scan import IMAGE

LOCKFILES = ("apps/mobile/package-lock.json", "apps/desktop/package-lock.json",
             "apps/desktop/src-tauri/Cargo.lock")
GRADLE_DIR = "apps/mobile/gradle-locks"
SHIPPED_IN_APP = "releaseRuntimeClasspath"      # the Gradle configuration that is packed into the release app
GATED = ("HIGH", "CRITICAL")
REPORT = "trivy-native-lockfiles.json"


def gradle_entries(path: Path) -> dict:
    """{(group:artifact, version): {configurations}} of a Gradle lockfile."""
    lines = (line.strip() for line in path.read_text(encoding="utf-8").splitlines())
    rows = (line.partition("=") for line in lines if line and not line.startswith(("#", "empty=")))
    return {tuple(package.rsplit(":", 1)): set(configurations.split(",")) for package, _, configurations in rows}


def gradle_lockfiles(root: Path) -> tuple:
    """Returns (relative paths, problems)."""
    folder = root / GRADLE_DIR
    try:
        source = json.loads((folder / "source.json").read_text(encoding="utf-8"))
        npm = source_versions(root / LOCKFILES[0])
    except (OSError, ValueError, KeyError) as exc:
        return [], [f"{GRADLE_DIR}: no usable Gradle lockfiles ({type(exc).__name__})"]
    on_disk = sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*gradle.lockfile"))
    problems = []
    if on_disk != sorted(source.get("lockfiles", [])):
        problems.append(f"{GRADLE_DIR}: the lockfiles are not the generated set")
    if source.get("npm") != npm:
        problems.append(f"{GRADLE_DIR}: outdated, package-lock.json changed since (run scripts/local/gradle_locks.py)")
    app = folder / "app" / "gradle.lockfile"
    if not app.is_file() or not any(SHIPPED_IN_APP in c for c in gradle_entries(app).values()):
        problems.append(f"{GRADLE_DIR}: no package of the release app is locked")
    return [f"{GRADLE_DIR}/{rel}" for rel in on_disk], problems


def locked_packages(path: Path) -> set:
    """(name, version) of every third-party or workspace package that the lockfile pins."""
    if path.name.endswith("gradle.lockfile"):
        return set(gradle_entries(path))
    if path.name == "Cargo.lock":
        return {(p["name"], p["version"]) for p in tomllib.loads(path.read_text(encoding="utf-8"))["package"]}
    entries = json.loads(path.read_text(encoding="utf-8"))["packages"]
    return {(e.get("name") or key.rsplit("node_modules/", 1)[-1], e["version"])
            for key, e in entries.items() if key and not e.get("link")}


def shipped_packages(root: Path, lockfiles: list) -> set:
    """Every Gradle package that some module puts into the release app."""
    return {package for rel in lockfiles for package, configurations in gradle_entries(root / rel).items()
            if SHIPPED_IN_APP in configurations}


def evaluate(report: dict, expected: dict, shipped: set = frozenset()) -> tuple:
    """Returns (gated, build_tools, other, problems): fixable HIGH/CRITICAL, the same but only in Android
    build tools, all other findings, coverage gaps."""
    results = {r["Target"]: r for r in report.get("Results") or []}
    gated, build_tools, other, problems = [], [], [], []
    for target, packages in expected.items():
        if not packages:        # a Gradle module without packages of its own: Trivy leaves it out
            continue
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
            if v["Severity"] not in GATED or not v.get("FixedVersion"):
                other.append(row)
            elif target.endswith("gradle.lockfile") and (v["PkgName"], v.get("InstalledVersion")) not in shipped:
                build_tools.append(row)
            else:
                gated.append(row)
    return gated, build_tools, other, problems


def trivy_command(src: Path, out_dir: Path, name: str) -> list:
    return ["docker", "run", "--rm", "--name", name, "-v", "selia-trivy-cache:/root/.cache/",
            "-v", f"{src}:/src:ro", "-v", f"{out_dir}:/out", IMAGE, "fs", "--quiet", "--scanners", "vuln",
            "--include-dev-deps", "--format", "json", "--output", f"/out/{REPORT}", "/src"]


def scan(root: Path, out_dir: Path, timeout: int = 420) -> int:
    missing = [rel for rel in LOCKFILES if not (root / rel).is_file()]
    if missing:
        out(f"FAIL: lockfile(s) missing: {', '.join(missing)}")
        return FAIL
    gradle, gradle_problems = gradle_lockfiles(root)
    if gradle_problems:
        out("FAIL: " + "; ".join(gradle_problems))
        return FAIL
    lockfiles = [*LOCKFILES, *gradle]
    if subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True, timeout=30).returncode != 0:
        out(f"BLOCKED: {IMAGE} not present locally")
        return BLOCKED
    out_dir.mkdir(parents=True, exist_ok=True)
    report_path = out_dir / REPORT
    report_path.unlink(missing_ok=True)     # an old report must never stand in for this scan
    name = f"selia-native-lockfiles-{uuid.uuid4().hex[:8]}"
    with tempfile.TemporaryDirectory(prefix="selia-lockfiles-") as tmp:
        for rel in lockfiles:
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
    expected = {rel: locked_packages(root / rel) for rel in lockfiles}
    shipped = shipped_packages(root, gradle)
    gated, build_tools, other, problems = evaluate(json.loads(report_path.read_text(encoding="utf-8")), expected, shipped)
    for rel, packages in expected.items():
        out(f"  {rel}: {len(packages)} locked packages")
    out(f"  Gradle: {len(set().union(*(expected[rel] for rel in gradle)))} distinct packages, {len(shipped)} of them in the release app")
    for row in gated[:60]:
        out("  FIXABLE  " + " ".join(row))
    tools = {}      # the same tool is locked in several modules: one line per package
    for severity, cve, package, _, _ in build_tools:
        tools.setdefault(package, set()).add((severity, cve))
    for package, cves in sorted(tools.items()):
        out(f"  BUILD-TOOL {package}: " + ", ".join(f"{severity} {cve}" for severity, cve in sorted(cves)))
    tool_note = f"{sum(map(len, tools.values()))} fixable HIGH/CRITICAL in {len(tools)} Android build tools (not in the app)"
    for row in other[:60]:
        out("  info     " + " ".join(row))
    for p in problems:
        out("  COVERAGE " + p)
    if gated or problems:
        out(f"FAIL: {len(gated)} fixable HIGH/CRITICAL vulnerabilities, {len(problems)} coverage problems, "
            f"{tool_note} -> {REPORT}")
        return FAIL
    out(f"Native lockfiles PASS: no fixable HIGH/CRITICAL in {len(lockfiles)} lockfiles "
        f"({len(other)} other findings; {tool_note}) -> {REPORT}")
    return PASS


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True, help="directory for the full JSON report")
    ap.add_argument("--root", default=str(ROOT), help="checkout whose lockfiles are scanned")
    a = ap.parse_args()
    return scan(Path(a.root).resolve(), Path(a.out).resolve())


if __name__ == "__main__":
    raise SystemExit(main())
