"""
Stage 9: the COMPLETE regression suite, nothing deselected or skipped by the pipeline,
against the isolated TEST stack (SELIA_TEST_PG_* set by the orchestrator) with the real
local Ollama models, embeddings, Piper voices and faster-whisper.
  * per-test timeout 600 s (a hang fails with its traceback instead of stalling);
  * JUnit XML for stages 10-16;
  * the voice tests rewrite tracked evidence files (TRACKED_REWRITTEN). Their exact bytes are put
    back afterwards, uncommitted edits included. Any other change under evidence/ fails the stage.
"""
import argparse
import hashlib
import os
import subprocess
import sys

from common import FAIL, PASS, ROOT, out

TRACKED_REWRITTEN = [
    "evidence/commercial/c05_voice_quotation_e2e.json",
    "evidence/commercial/c06_manager_copilot_spoken_e2e.json",
    "evidence/commercial/c06_manager_mfa_action_executed.json",
    "evidence/commercial/c11_native_voice_ws_e2e.json",
    "evidence/step-10/multilingual_voice_evaluation.json",
]


def snapshot(root=ROOT) -> dict:
    return {rel: (root / rel).read_bytes() for rel in TRACKED_REWRITTEN if (root / rel).is_file()}


def restore(saved: dict, root=ROOT) -> None:
    for rel, data in saved.items():
        path = root / rel
        if not path.is_file() or path.read_bytes() != data:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)


def evidence_state(root=ROOT) -> set:
    """Tracked evidence files that differ from the index, with their content hash (empty without git)."""
    r = subprocess.run(["git", "ls-files", "-m", "--", "evidence"], cwd=root, capture_output=True, text=True)
    return {(rel, hashlib.sha256((root / rel).read_bytes()).hexdigest() if (root / rel).is_file() else "deleted")
            for rel in r.stdout.splitlines()}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--junit", required=True)
    a = ap.parse_args()
    out(f"PostgreSQL target: {os.environ.get('SELIA_TEST_PG_HOST')}:{os.environ.get('SELIA_TEST_PG_PORT')}/"
        f"{os.environ.get('SELIA_TEST_PG_DB')} (isolated TEST stack)")
    cmd = [sys.executable, "-m", "pytest", "tests", "-p", "no:cacheprovider", "-q", "-rfE",
           "--timeout=600", f"--junitxml={a.junit}", "-o", "junit_family=xunit2"]
    saved, before = snapshot(), evidence_state()
    try:
        r = subprocess.run(cmd, cwd=ROOT)
        code = r.returncode
    finally:
        restore(saved)
    changed = sorted(rel for rel, _ in evidence_state() - before)
    if changed:
        out(f"FAIL: the suite changed tracked evidence files that are not in TRACKED_REWRITTEN: {', '.join(changed)}")
        return FAIL
    if code == 0:
        out("Regression suite PASS")
        return PASS
    out(f"Regression suite FAIL (pytest exit {code})")
    return FAIL


if __name__ == "__main__":
    raise SystemExit(main())
