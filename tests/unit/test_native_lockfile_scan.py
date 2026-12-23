"""
C15 control 37: stage 7 must scan the mobile and desktop lockfiles. The CRITICAL
CVE-2026-103922 in @capacitor/android was invisible to the pipeline: pip-audit does not read
npm lockfiles, and Trivy skips devDependencies unless it is told not to.
"""
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CHECKS = ROOT / "scripts" / "local" / "checks"
sys.path.insert(0, str(CHECKS))
sys.path.insert(0, str(CHECKS.parent))
import native_lockfiles as nl  # noqa: E402
import sca  # noqa: E402

MOBILE = "apps/mobile/package-lock.json"


def vuln(severity="CRITICAL", fixed="7.6.9", pkg="@capacitor/android", cve="CVE-2026-103922"):
    return {"Severity": severity, "VulnerabilityID": cve, "PkgName": pkg, "InstalledVersion": "7.1.0", "FixedVersion": fixed}


def report_for(expected, vulns=None):
    """A Trivy JSON report that covers `expected` completely."""
    return {"Results": [{"Target": t, "Packages": [{"Name": n, "Version": v} for n, v in sorted(pkgs)],
                         "Vulnerabilities": (vulns or {}).get(t, [])} for t, pkgs in expected.items()]}


@pytest.fixture()
def expected():
    return {rel: nl.locked_packages(ROOT / rel) for rel in nl.LOCKFILES}


@pytest.mark.parametrize("finding, is_gated", [
    (vuln("CRITICAL"), True), (vuln("HIGH"), True),
    (vuln("HIGH", fixed=""), False), (vuln("CRITICAL", fixed=None), False), (vuln("MEDIUM"), False), (vuln("LOW"), False)])
def test_only_fixable_high_and_critical_findings_are_gated(expected, finding, is_gated):
    gated, other, problems = nl.evaluate(report_for(expected, {MOBILE: [finding]}), expected)
    assert (len(gated), len(other), problems) == ((1, 0, []) if is_gated else (0, 1, []))


def test_a_report_without_dev_dependencies_is_a_coverage_failure(expected):
    report = report_for(expected)
    mobile = next(r for r in report["Results"] if r["Target"] == MOBILE)
    mobile["Packages"] = [p for p in mobile["Packages"] if p["Name"] != "@capacitor/android"]
    assert "@capacitor/android" in nl.evaluate(report, expected)[2][0]
    # Trivy leaves out a lockfile completely when it holds only dev dependencies (desktop npm).
    report["Results"] = [r for r in report["Results"] if r["Target"] != "apps/desktop/package-lock.json"]
    assert len(nl.evaluate(report, expected)[2]) == 2
    assert len(nl.evaluate({}, expected)[2]) == len(nl.LOCKFILES)


def test_lockfile_parsing_keeps_dev_nested_and_scoped_packages(tmp_path):
    lock = tmp_path / "package-lock.json"
    lock.write_text(json.dumps({"packages": {
        "": {"name": "app", "version": "0.1.0"},
        "node_modules/@s/a": {"version": "1.0.0", "dev": True},
        "node_modules/@s/a/node_modules/b": {"version": "2.0.0"},
        "node_modules/alias": {"name": "real", "version": "3.0.0"},
        "node_modules/local": {"link": True, "resolved": "../local"}}}), encoding="utf-8")
    assert nl.locked_packages(lock) == {("@s/a", "1.0.0"), ("b", "2.0.0"), ("real", "3.0.0")}
    cargo = nl.locked_packages(ROOT / "apps/desktop/src-tauri/Cargo.lock")
    assert any(name == "tauri" for name, _ in cargo) and len(cargo) > 400


def test_every_native_lockfile_in_the_repository_is_scanned():
    tracked = subprocess.run(["git", "ls-files", "apps"], cwd=ROOT, capture_output=True, text=True).stdout.split("\n")
    names = ("package-lock.json", "npm-shrinkwrap.json", "yarn.lock", "pnpm-lock.yaml", "Cargo.lock")
    assert sorted(f for f in tracked if f.endswith(names)) == sorted(nl.LOCKFILES)


def test_trivy_command_is_pinned_read_only_and_includes_dev_dependencies(tmp_path):
    cmd = nl.trivy_command(tmp_path, tmp_path, "n")
    assert "aquasec/trivy:0.77.0" in cmd and "--include-dev-deps" in cmd
    assert f"{tmp_path}:/src:ro" in cmd and not any("docker.sock" in c for c in cmd)


class FakeDocker:
    """Stands in for the docker CLI: `docker run` writes the given report into /out."""
    def __init__(self, report=None, image=0, run=0, hang=False):
        self.report, self.image, self.run_code, self.hang, self.calls = report, image, run, hang, []

    def __call__(self, cmd, **kwargs):
        self.calls.append(cmd)
        if cmd[1] == "image":
            return subprocess.CompletedProcess(cmd, self.image)
        if cmd[1] == "run":
            if self.hang:
                raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])
            mounts = [c for c in cmd if c.endswith((":/out", ":/src:ro"))]
            src = Path(next(m for m in mounts if m.endswith(":/src:ro"))[:-len(":/src:ro")])
            assert sorted(p.relative_to(src).as_posix() for p in src.rglob("*") if p.is_file()) == sorted(nl.LOCKFILES)
            if self.report is not None:
                out_dir = Path(next(m for m in mounts if m.endswith(":/out"))[:-len(":/out")])
                (out_dir / nl.REPORT).write_text(json.dumps(self.report), encoding="utf-8")
        return subprocess.CompletedProcess(cmd, self.run_code if cmd[1] == "run" else 0, "", "")


@pytest.mark.parametrize("case, code", [("clean", 0), ("vulnerable", 1), ("uncovered", 1), ("no_image", 2),
                                        ("no_report", 2), ("trivy_error", 2), ("timeout", 2)])
def test_scan_exit_codes(expected, tmp_path, monkeypatch, case, code):
    docker = {"clean": FakeDocker(report_for(expected, {MOBILE: [vuln("MEDIUM")]})),
              "vulnerable": FakeDocker(report_for(expected, {MOBILE: [vuln()]})),
              "uncovered": FakeDocker({"Results": []}), "no_image": FakeDocker(image=1), "no_report": FakeDocker(),
              "trivy_error": FakeDocker(report_for(expected), run=1), "timeout": FakeDocker(hang=True)}[case]
    # A clean report left over from an earlier run must never be read as this run's result.
    (tmp_path / nl.REPORT).write_text(json.dumps(report_for(expected)), encoding="utf-8")
    monkeypatch.setattr(nl.subprocess, "run", docker)
    assert nl.scan(ROOT, tmp_path) == code
    if case == "timeout":
        assert docker.calls[-1][:3] == ["docker", "rm", "-f"]


def test_a_missing_lockfile_fails(tmp_path):
    assert nl.scan(tmp_path, tmp_path / "out") == 1


@pytest.mark.parametrize("codes, result", [((0, 0), 0), ((0, 1), 1), ((1, 0), 1), ((2, 0), 2), ((0, 2), 2),
                                           ((2, 1), 1), ((-9, 0), 1)])
def test_stage_7_reports_the_worst_result(codes, result):
    assert sca.worst(codes) == result


def test_stage_7_runs_both_scans_and_blocks_the_image_build(tmp_path):
    import selia_local
    stages = {s.key: s for s in selia_local.STAGES}
    run = type("R", (), {"dir": tmp_path})()
    assert stages["sca"].cmd(run)[1:] == [str(CHECKS / "sca.py"), "--out", str(tmp_path)]
    assert "sca" in stages["build"].requires
    src = (CHECKS / "sca.py").read_text(encoding="utf-8")
    assert '"pip_audit"' in src and '"native_lockfiles.py"' in src


def test_native_npm_dependencies_are_pinned_exactly():
    for app in ("mobile", "desktop"):
        pkg = json.loads((ROOT / "apps" / app / "package.json").read_text(encoding="utf-8"))
        for group in ("dependencies", "devDependencies", "overrides"):
            for name, version in pkg.get(group, {}).items():
                assert re.fullmatch(r"\d+\.\d+\.\d+", version), f"{app}: {name} {version}"
