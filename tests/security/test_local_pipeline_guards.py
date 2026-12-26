"""
Guards for the owner's fully local CI/CD decision (2026-11-30) and the defects the local
pipeline found on its first runs.
"""
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def test_hosted_workflow_is_manual_only():
    ci = read(".github/workflows/ci.yml")
    on_block = ci.split("\non:", 1)[1].split("\njobs:", 1)[0]
    assert "workflow_dispatch" in on_block
    assert not re.search(r"^\s+(push|pull_request|schedule)\s*:", on_block, re.M)


def test_local_pipeline_stages_have_timeouts_and_run_the_whole_suite():
    import importlib.util
    spec = importlib.util.spec_from_file_location("selia_local", ROOT / "scripts" / "local" / "selia_local.py")
    mod = importlib.util.module_from_spec(spec)
    import sys
    sys.modules["selia_local"] = mod   # dataclasses resolve their module through sys.modules
    spec.loader.exec_module(mod)
    nums = [s.num for s in mod.STAGES]
    assert nums == list(range(1, 21))                      # 20 executed stages + the final report (21)
    assert all(0 < s.timeout <= 3600 for s in mod.STAGES)
    keys = {s.key for s in mod.STAGES}
    assert {"regression", "ollama", "rag", "voice", "gitleaks", "trivy", "sbom", "staging", "exploits"} <= keys
    runner = read("scripts/local/checks/run_pytest.py")
    cmd = runner[runner.index("cmd = ["):runner.index("]", runner.index("cmd = ["))]
    pytest_args = cmd.split('"pytest",', 1)[1]          # `python -m pytest` itself is fine
    for forbidden in ('"-k"', '"-m"', "--deselect", "--ignore", "skip"):
        assert forbidden not in pytest_args, forbidden
    # a skipped mandatory test is not evidence
    assert 'outcome != "passed"' in read("scripts/local/checks/common.py") or "c[1] != \"passed\"" in read("scripts/local/checks/common.py")


def test_environments_are_isolated():
    test = read("infra/docker-compose.test.yml")
    assert "selia_test_internal" in test and test.count("tmpfs:") == 3
    assert set(re.findall(r'"(\d+\.\d+\.\d+\.\d+):\d+:\d+"', test)) == {"127.0.0.1"}
    prod = read("infra/docker-compose.prod.yml")
    assert "selia_prod_internal" in prod and "selia_prod_pg:/var/lib/postgresql/data" in prod
    for svc in ("sales-ai-postgres", "sales-ai-redis", "sales-ai-minio"):
        block = prod.split(f"  {svc}:", 1)[1].split("\n  sales-ai-", 1)[0]
        assert "ports: !reset []" in block, svc
    assert re.findall(r'- "([\d.]+):\d+:\d+"', prod) == ["127.0.0.1", "127.0.0.1"]
    staging = read("infra/docker-compose.staging.yml")
    assert "selia_staging_internal" in staging and "127.0.0.1:18443:443" in staging
    ignored = subprocess.run(["git", "check-ignore", "-q", "infra/selia-prod.env"], cwd=ROOT).returncode == 0
    assert ignored, "production secrets file must be gitignored"


def test_test_database_target_is_configurable_and_defaults_to_dev():
    src = read("tests/pg_target.py")
    assert 'os.environ.get("SELIA_TEST_PG_PORT", "5432")' in src and 'os.environ.get("SELIA_TEST_PG_DB", "sales_ai_db")' in src
    # every real-database test goes through tests/pg_target.py (which documents the default)
    hits = subprocess.run(["git", "grep", "-l", "127.0.0.1:5432/sales_ai_db", "--", "tests",
                           ":!tests/pg_target.py", ":!tests/security/test_local_pipeline_guards.py"], cwd=ROOT,
                          capture_output=True, text=True).stdout.split()
    assert hits == [], hits


def test_embeddings_run_on_cpu():
    """AGENTS.md 1.9: auxiliary models (embeddings) must not take GPU VRAM from the LLM."""
    for rel in ("src/ai/rag/service.py", "src/ai/providers/ollama_provider.py"):
        src = read(rel)
        call = src[src.index("/api/embed"):src.index("/api/embed") + 400]
        assert '"num_gpu": 0' in call, rel


def gitleaks_stage(monkeypatch, tmp_path, scanned, exit_code=0, revisions="--all", in_range=("170", "16")):
    """Runs stage 8 with a stand-in for docker and git. `scanned`: commits gitleaks says it read, per scan."""
    monkeypatch.syspath_prepend(str(ROOT / "scripts/local/checks"))
    import gitleaks_scan
    commands, scanned = [], iter(scanned)

    def fake_run(cmd, **_kw):
        code, text = 0, ""
        if cmd[:2] == ["git", "rev-parse"]:
            text = str(tmp_path / "shared.git")  # what a linked worktree, where the pipeline runs, answers
        elif cmd[0] == "git":
            text = in_range["--merges" in cmd]
            code = 0 if text else 128
        elif cmd[1] == "run":
            commands.append(cmd)
            code, text = exit_code, f"INF {next(scanned)} commits scanned."
        return subprocess.CompletedProcess(cmd, code, text, "")
    monkeypatch.setattr(gitleaks_scan.subprocess, "run", fake_run)
    monkeypatch.setattr(sys, "argv", ["gitleaks_scan.py", "--out", str(tmp_path / "gitleaks.json"), f"--revisions={revisions}"])
    return gitleaks_scan.main(), commands


def test_gitleaks_scans_regular_and_merge_commits_of_every_ref(monkeypatch, tmp_path):
    code, (regular, merges) = gitleaks_stage(monkeypatch, tmp_path, ["169", "16"])  # an empty commit is not counted
    assert code == 0
    assert "--log-opts=--all --no-merges" in regular
    assert "--log-opts=--all --merges --diff-merges=first-parent" in merges
    for cmd in (regular, merges):
        assert f"{(tmp_path / 'shared.git').resolve()}:/git:ro" in cmd and "GIT_DIR=/git" in cmd
        assert "--redact" in cmd and cmd[cmd.index("--network") + 1] == "none"
    assert len({cmd[cmd.index("--report-path") + 1] for cmd in (regular, merges)}) == 2


def test_gitleaks_stage_fails_when_a_scan_proves_nothing(monkeypatch, tmp_path):
    for scanned in (["0", "16"], ["169", "0"], ["?", "16"]):
        assert gitleaks_stage(monkeypatch, tmp_path, scanned)[0] == 1, scanned
    assert gitleaks_stage(monkeypatch, tmp_path, ["169", "16"], exit_code=3)[0] == 1
    assert gitleaks_stage(monkeypatch, tmp_path, ["169", "16"], exit_code=1)[0] == 1
    code, commands = gitleaks_stage(monkeypatch, tmp_path, [], revisions="no-such-ref..HEAD", in_range=("", ""))
    assert code == 1 and not commands  # git refuses the range: nothing to scan is a failure, not a pass
    assert gitleaks_stage(monkeypatch, tmp_path, ["169", "0"], in_range=("169", "0"))[0] == 0  # truly no merge there


def test_gitleaks_ignores_only_exact_fingerprints():
    ignore = read(".gitleaksignore")
    entries = [l for l in ignore.splitlines() if l.strip() and not l.startswith("#")]
    assert all(re.fullmatch(r"[0-9a-f]{40}:[^:]+:[a-z-]+:\d+", e) for e in entries), "only exact fingerprints"


def test_trivy_pin_is_the_same_everywhere():
    pins = {rel: set(re.findall(r"aquasec/trivy:([\w.]+)", read(rel))) for rel in (
        "scripts/local/selia_local.py", "scripts/local/checks/deps.py", "scripts/local/checks/trivy_scan.py")}
    assert len({v for found in pins.values() for v in found}) == 1 and all(pins.values()), pins
    assert "latest" not in str(pins)


def test_stack_passes_every_provider_mode_and_defaults_to_disabled():
    """C15: the application default for payments is the simulator, which production refuses. A mode that compose does
    not pass is silently ignored, so the env file alone could never disable (or enable) a channel."""
    from src.backend.core.config import PROVIDER_CHANNELS
    stack = read("infra/docker-compose.stack.yml")
    app_env = stack.split("x-app-env: &app-env", 1)[1].split("\nx-hardening", 1)[0]
    for ch in PROVIDER_CHANNELS:
        assert f"{ch.upper()}_PROVIDER_MODE: ${{{ch.upper()}_PROVIDER_MODE:-disabled}}" in app_env, ch
        assert f"{ch.upper()}_OWNER_ACTIVATED: ${{{ch.upper()}_OWNER_ACTIVATED:-false}}" in app_env, ch
    for rel in ("infra/selia-prod.env.example", "infra/stack.env.example"):
        assert re.search(r"^PAYMENT_PROVIDER_MODE=disabled$", read(rel), re.M), rel
