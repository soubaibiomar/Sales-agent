"""
Stage 9: the COMPLETE regression suite, nothing deselected or skipped by the pipeline,
against the isolated TEST stack (SELIA_TEST_PG_* set by the orchestrator) with the real
local Ollama models, embeddings, Piper voices and faster-whisper.
  * per-test timeout 600 s (a hang fails with its traceback instead of stalling);
  * JUnit XML for stages 10-16;
  * the suite rewrites one tracked evidence file (step-10 voice matrix); it is restored
    afterwards so a run never leaves the working tree dirty.
"""
import argparse
import os
import subprocess
import sys

from common import FAIL, PASS, ROOT, out

TRACKED_REWRITTEN = ["evidence/step-10/multilingual_voice_evaluation.json"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--junit", required=True)
    a = ap.parse_args()
    out(f"PostgreSQL target: {os.environ.get('SELIA_TEST_PG_HOST')}:{os.environ.get('SELIA_TEST_PG_PORT')}/"
        f"{os.environ.get('SELIA_TEST_PG_DB')} (isolated TEST stack)")
    cmd = [sys.executable, "-m", "pytest", "tests", "-p", "no:cacheprovider", "-q", "-rfE",
           "--timeout=600", f"--junitxml={a.junit}", "-o", "junit_family=xunit2"]
    try:
        r = subprocess.run(cmd, cwd=ROOT)
        code = r.returncode
    finally:
        subprocess.run(["git", "checkout", "--", *TRACKED_REWRITTEN], cwd=ROOT, capture_output=True)
    if code == 0:
        out("Regression suite PASS")
        return PASS
    out(f"Regression suite FAIL (pytest exit {code})")
    return FAIL


if __name__ == "__main__":
    raise SystemExit(main())
