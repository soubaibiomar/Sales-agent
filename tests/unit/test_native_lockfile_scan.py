"""
C15 control 37: stage 7 must scan the mobile and desktop lockfiles. The CRITICAL
CVE-2026-103922 in @capacitor/android was invisible to the pipeline: pip-audit does not read
npm lockfiles, and Trivy skips devDependencies unless it is told not to. The Android project is
generated, so its Gradle packages are scanned through the committed apps/mobile/gradle-locks.
"""
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CHECKS = ROOT / "scripts" / "local" / "checks"
sys.path.insert(0, str(CHECKS))
sys.path.insert(0, str(CHECKS.parent))
import gradle_locks  # noqa: E402
import native_lockfiles as nl  # noqa: E402
import sca  # noqa: E402

MOBILE = "apps/mobile/package-lock.json"
GRADLE_APP = "apps/mobile/gradle-locks/app/gradle.lockfile"
GRADLE_BUILD = "apps/mobile/gradle-locks/root/buildscript-gradle.lockfile"
ALL_LOCKFILES = [*nl.LOCKFILES, *nl.gradle_lockfiles(ROOT)[0]]


def vuln(severity="CRITICAL", fixed="7.6.9", pkg="@capacitor/android", cve="CVE-2026-103922"):
    return {"Severity": severity, "VulnerabilityID": cve, "PkgName": pkg, "InstalledVersion": "7.1.0", "FixedVersion": fixed}


def report_for(expected, vulns=None):
    """A Trivy JSON report that covers `expected` completely."""
    return {"Results": [{"Target": t, "Packages": [{"Name": n, "Version": v} for n, v in sorted(pkgs)],
                         "Vulnerabilities": (vulns or {}).get(t, [])} for t, pkgs in expected.items()]}


@pytest.fixture()
def expected():
    return {rel: nl.locked_packages(ROOT / rel) for rel in ALL_LOCKFILES}


@pytest.mark.parametrize("finding, is_gated", [
    (vuln("CRITICAL"), True), (vuln("HIGH"), True),
    (vuln("HIGH", fixed=""), False), (vuln("CRITICAL", fixed=None), False), (vuln("MEDIUM"), False), (vuln("LOW"), False)])
def test_only_fixable_high_and_critical_findings_are_gated(expected, finding, is_gated):
    gated, build_tools, other, problems = nl.evaluate(report_for(expected, {MOBILE: [finding]}), expected)
    assert (len(gated), build_tools, len(other), problems) == ((1, [], 0, []) if is_gated else (0, [], 1, []))


def test_a_report_without_dev_dependencies_is_a_coverage_failure(expected):
    report = report_for(expected)
    mobile = next(r for r in report["Results"] if r["Target"] == MOBILE)
    mobile["Packages"] = [p for p in mobile["Packages"] if p["Name"] != "@capacitor/android"]
    assert "@capacitor/android" in nl.evaluate(report, expected)[3][0]
    # Trivy leaves out a lockfile completely when it holds only dev dependencies (desktop npm).
    report["Results"] = [r for r in report["Results"] if r["Target"] != "apps/desktop/package-lock.json"]
    assert len(nl.evaluate(report, expected)[3]) == 2
    assert len(nl.evaluate({}, expected)[3]) == sum(1 for p in expected.values() if p)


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
    tracked = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard", "apps"], cwd=ROOT, capture_output=True, text=True).stdout.split("\n")
    names = ("package-lock.json", "npm-shrinkwrap.json", "yarn.lock", "pnpm-lock.yaml", "Cargo.lock", "gradle.lockfile")
    assert sorted(f for f in tracked if f.endswith(names)) == sorted(ALL_LOCKFILES)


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
            assert sorted(p.relative_to(src).as_posix() for p in src.rglob("*") if p.is_file()) == sorted(ALL_LOCKFILES)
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


# ------------------------------------------------------------------------------ Gradle
def gradle_vuln(package, version, severity="CRITICAL"):
    return {**vuln(severity, "99", package, "CVE-0000-0001"), "InstalledVersion": version}


def test_a_vulnerable_package_of_the_release_app_fails_and_a_build_tool_is_reported(expected, tmp_path, monkeypatch, capsys):
    app = nl.gradle_entries(ROOT / GRADLE_APP)
    shipped = next(p for p, c in sorted(app.items()) if nl.SHIPPED_IN_APP in c)
    tool = next(p for p in sorted(nl.gradle_entries(ROOT / GRADLE_BUILD)) if p[0] == "io.netty:netty-handler")
    for target, package, code in ((GRADLE_APP, shipped, 1), (GRADLE_BUILD, tool, 0)):
        monkeypatch.setattr(nl.subprocess, "run", FakeDocker(report_for(expected, {target: [gradle_vuln(*package)]})))
        assert nl.scan(ROOT, tmp_path) == code
        printed = capsys.readouterr().out
        assert ("FIXABLE" in printed, "BUILD-TOOL" in printed) == (code == 1, code == 0)
        assert "CVE-0000-0001" in printed and f"{package[0]}@{package[1]}" in printed


def test_the_same_npm_finding_is_never_treated_as_a_build_tool(expected):
    assert len(nl.evaluate(report_for(expected, {MOBILE: [vuln()]}), expected, set())[0]) == 1


def test_a_gradle_package_missing_from_the_report_is_a_coverage_failure(expected):
    report = report_for(expected)
    entry = next(r for r in report["Results"] if r["Target"] == GRADLE_APP)
    gone = entry["Packages"].pop()
    assert f"{gone['Name']}@{gone['Version']}" in nl.evaluate(report, expected)[3][0]


@pytest.fixture()
def checkout(tmp_path):
    for rel in nl.LOCKFILES:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / rel, tmp_path / rel)
    shutil.copytree(ROOT / nl.GRADLE_DIR, tmp_path / nl.GRADLE_DIR)
    assert nl.gradle_lockfiles(tmp_path)[1] == []
    return tmp_path


@pytest.mark.parametrize("damage, reason", [
    (lambda r: shutil.rmtree(r / nl.GRADLE_DIR), "no usable"),
    (lambda r: (r / GRADLE_BUILD).unlink(), "not the generated set"),
    (lambda r: (r / GRADLE_APP).write_text("# nothing\nempty=releaseRuntimeClasspath\n", encoding="utf-8"), "no package of the release app"),
    (lambda r: (r / MOBILE).write_text((r / MOBILE).read_text(encoding="utf-8").replace("7.6.11", "7.6.12"), encoding="utf-8"), "outdated"),
], ids=["deleted", "one-missing", "empty", "npm-changed"])
def test_missing_empty_or_outdated_gradle_locks_fail(checkout, tmp_path, monkeypatch, capsys, damage, reason):
    damage(checkout)
    monkeypatch.setattr(nl.subprocess, "run", FakeDocker())
    assert nl.scan(checkout, tmp_path / "out") == 1
    assert reason in capsys.readouterr().out


def test_the_committed_gradle_locks_match_the_pinned_capacitor_version():
    app = {name: version for name, version in nl.gradle_entries(ROOT / GRADLE_APP)}
    assert app["androidx.appcompat:appcompat"] and app["org.apache.cordova:framework"]
    source = json.loads((ROOT / nl.GRADLE_DIR / "source.json").read_text(encoding="utf-8"))
    assert source["npm"] == gradle_locks.source_versions(ROOT / MOBILE)


def test_the_generator_notices_packages_that_gradle_could_not_resolve():
    """Offline, Gradle says BUILD SUCCESSFUL and silently leaves such a package out of the lockfile."""
    log = "+--- a:b:1.0\n|    \\--- androidx.core:core-ktx:1.2.0 FAILED\nBUILD SUCCESSFUL in 1m\n"
    assert gradle_locks.unresolved(log) == ["androidx.core:core-ktx:1.2.0 FAILED"]
    assert gradle_locks.unresolved("+--- a:b:1.0\nBUILD SUCCESSFUL") == []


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
