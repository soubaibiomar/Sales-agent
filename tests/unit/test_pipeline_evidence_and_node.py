"""Local pipeline hygiene: a test run leaves tracked evidence untouched, and old Node versions are refused."""
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "local" / "checks"))
import preflight  # noqa: E402
import run_pytest  # noqa: E402


def git(root, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.test", "-c", "core.autocrlf=false", *args],
                   cwd=root, check=True, capture_output=True)


@pytest.fixture()
def checkout(tmp_path):
    for rel in [*run_pytest.TRACKED_REWRITTEN, "evidence/other.json"]:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_bytes(b"committed\n")
    git(tmp_path, "init", "-q")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "x")
    return tmp_path


def test_rewritten_evidence_gets_its_exact_bytes_back(checkout):
    first, second = (checkout / rel for rel in run_pytest.TRACKED_REWRITTEN[:2])
    first.write_bytes(b"uncommitted edit\r\n")
    saved, before = run_pytest.snapshot(checkout), run_pytest.evidence_state(checkout)
    for rel in run_pytest.TRACKED_REWRITTEN:
        (checkout / rel).write_bytes(b"rewritten by the suite")
    second.unlink()
    run_pytest.restore(saved, checkout)
    assert first.read_bytes() == b"uncommitted edit\r\n" and second.read_bytes() == b"committed\n"
    assert run_pytest.evidence_state(checkout) == before


def test_an_unlisted_evidence_change_is_detected(checkout):
    before = run_pytest.evidence_state(checkout)
    (checkout / "evidence/other.json").write_bytes(b"changed")
    assert [rel for rel, _ in run_pytest.evidence_state(checkout) - before] == ["evidence/other.json"]


def test_every_tracked_evidence_file_written_by_a_test_is_restored():
    tracked = set(subprocess.run(["git", "ls-files", "evidence"], cwd=ROOT, capture_output=True, text=True).stdout.splitlines())
    written = set()
    for path in (ROOT / "tests").rglob("test_*.py"):
        src = path.read_text(encoding="utf-8")
        written |= set(re.findall(r'Path\("(evidence/[^"]+)"\)\.write_text', src))
        written |= set(re.findall(r'out_path = "(evidence/[^"]+)"', src))
    assert len(written) >= 5
    assert written & tracked <= set(run_pytest.TRACKED_REWRITTEN) <= tracked


@pytest.mark.parametrize("version, ok", [("v22.0.0", True), ("v24.18.0\n", True), ("v21.7.3", False), ("v18.20.4", False),
                                         ("node not found", False), ("", False)])
def test_node_22_is_the_minimum(version, ok):
    assert preflight.node_ok(version) is ok


def test_the_mobile_package_declares_the_same_minimum():
    engines = {name: json.loads((ROOT / "apps/mobile" / name).read_text(encoding="utf-8")) for name in ("package.json", "package-lock.json")}
    want = {"node": f">={preflight.MIN_NODE_MAJOR}"}
    assert engines["package.json"]["engines"] == want and engines["package-lock.json"]["packages"][""]["engines"] == want
