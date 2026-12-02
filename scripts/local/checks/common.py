"""Shared helpers for the local pipeline check scripts (exit 0 PASS, 1 FAIL, 2 BLOCKED)."""
import json
import os
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
PASS, FAIL, BLOCKED = 0, 1, 2

# Logs carry French/Arabic text: never crash on a legacy Windows console code page.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
OLLAMA = os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")


def out(msg: str) -> None:
    print(msg, flush=True)


def junit_cases(path: str):
    """Yields (nodeid, outcome, message) from a pytest junit XML file."""
    tree = ET.parse(path)
    for case in tree.iter("testcase"):
        classname, name = case.get("classname", ""), case.get("name", "")
        nodeid = classname.replace(".", "/") + ".py::" + name
        outcome, msg = "passed", ""
        for child in case:
            if child.tag in ("failure", "error"):
                outcome, msg = ("failed" if child.tag == "failure" else "error"), (child.get("message") or "")[:300]
            elif child.tag == "skipped":
                outcome, msg = "skipped", (child.get("message") or "")[:300]
        yield nodeid, outcome, msg


def check_junit_subset(junit: str, select: str, label: str) -> int:
    """PASS when >= 1 selected test ran and every selected test passed. Skips count as FAIL:
    a mandatory test that did not execute is not evidence."""
    if not junit or not Path(junit).exists():
        out(f"BLOCKED: regression results {junit} not found (stage 9 did not produce them).")
        return BLOCKED
    pat = re.compile(select)
    cases = [c for c in junit_cases(junit) if pat.search(c[0])]
    if not cases:
        out(f"FAIL: no test matched {select!r}: the {label} evidence is missing.")
        return FAIL
    bad = [c for c in cases if c[1] != "passed"]
    out(f"{label}: {len(cases)} selected tests, {len(cases) - len(bad)} passed, {len(bad)} not passed")
    for nodeid, outcome, msg in bad:
        out(f"  {outcome.upper():7} {nodeid}  {msg}")
    for nodeid, outcome, _ in cases[:400]:
        if outcome == "passed":
            out(f"  passed  {nodeid}")
    return PASS if not bad else FAIL


def write_json(path, data) -> None:
    if path:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")


def finish(code: int) -> None:
    sys.exit(code)


def generate_stack_env(template: Path) -> dict:
    """Values for a stack env file from a template: empty secrets get fresh random values,
    host model directories get the local paths. Values are never printed."""
    import secrets as _secrets
    values = {}
    for line in template.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        if v == "":
            if k == "PIPER_VOICES_HOST_DIR":
                v = str(Path(os.environ.get("LOCALAPPDATA", Path.home() / ".local" / "share")) / "sales-ai" / "piper-voices")
            elif k == "HF_CACHE_HOST_DIR":
                v = str(Path(os.environ.get("HF_HOME", Path.home() / ".cache" / "huggingface")) / "hub")
            elif k == "BACKUP_ENCRYPTION_KEY":
                v = _secrets.token_hex(32)
            else:
                v = _secrets.token_urlsafe(48)
        values[k] = v
    return values


def sync_models_volume(volume: str, image: str, values: dict, in_use: bool = False) -> tuple:
    """Fills a stack's speech-model volume from the host, verified against the pinned SHA-256
    manifest and switched atomically (see model_volume.py). Returns (ok, detail)."""
    from model_volume import sync_volume
    return sync_volume(volume, image, values, in_use=in_use)
