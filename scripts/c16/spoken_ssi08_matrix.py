"""
C16 / SSI-08 SPOKEN matrix: the unchanged C14 harness (Piper audio -> real HTTP -> CPU Whisper -> copilot) run on
the C16 matcher, with the C14 score next to the new one.

Gate: refuses to load Whisper below 2 GB of free RAM and records the refusal as NOT TESTED. Whisper lives in this
process only, so its memory is released on exit. Needs the dev PostgreSQL on 127.0.0.1:5432.

Voices: fr/en are native Piper voices. ar-MA and ary-Arab are read by a Jordanian voice (ar_JO-kareem), so the
Darija figure says nothing about Moroccan speakers. Arabizi has no voice and is text-only.

Each language runs in its own process (fresh login token, memory released, a failure keeps the other results).
On a slow host the harness waits longer; the recorded latency then describes the host and is flagged as such.

Usage: python scripts/c16/spoken_ssi08_matrix.py [--langs fr-FR,en-US,ar-MA,ary-Arab]
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import psutil

os.environ["HF_HUB_OFFLINE"] = "1"  # use the cached Whisper weights, never contact the model hub

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
OUT = ROOT / "evidence" / "commercial" / "c16_ssi08_multilingual"
C14 = ROOT / "evidence" / "commercial" / "c14_engineering_acceptance" / "spoken_copilot_ssi08.json"
MIN_FREE_MB = 2048


def main() -> int:
    free = psutil.virtual_memory().available // 2**20
    gate = {"checked_at": datetime.now(timezone.utc).isoformat(), "free_ram_mb": free, "required_mb": MIN_FREE_MB,
            "status": "OPEN" if free >= MIN_FREE_MB else "NOT TESTED: not enough free RAM, Whisper was not loaded"}
    (OUT / "spoken_gate.json").write_text(json.dumps(gate, indent=1) + "\n", encoding="utf-8")
    print(gate)
    if free < MIN_FREE_MB:
        return 3
    langs = sys.argv[sys.argv.index("--langs") + 1] if "--langs" in sys.argv else "fr-FR,en-US,ar-MA,ary-Arab"
    before = json.loads(C14.read_text(encoding="utf-8"))["summary"]
    merged, failed = None, []
    with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
        for lang in langs.split(","):
            part = Path(tmp) / f"{lang}.json"
            subprocess.run([sys.executable, "-u", __file__, "--one", lang, str(part)], cwd=ROOT)
            if not part.exists():
                failed.append(lang)
                continue
            ev = json.loads(part.read_text(encoding="utf-8"))
            if merged is None:
                merged = ev
            else:
                merged["results"] += ev["results"]
                merged["summary"].update(ev["summary"])
                merged["language_notes"].update(ev["language_notes"])
    if merged is None:
        return 1
    merged["what"] = "End-to-end SPOKEN score (ASR + matcher) on synthetic audio. Real Moroccan speakers: NOT VERIFIED."
    merged["not_blind"] = ("Same 11 sentences and voices per language as C14, and the rules were tuned on the C14 transcripts: "
                           "this is a development-set score, not a blind one (see probe*_first_pass.json).")
    merged["free_ram_mb_before_load"] = free
    merged["languages_failed"] = failed
    merged["c14_vs_c16"] = {l: {"c14": before[l]["intent_matches"], "c16": s["intent_matches"], "of": s["commands"]}
                            for l, s in merged["summary"].items()}
    merged["latency_valid"] = all(s["latency_ms_p50"] <= 2 * before[l]["latency_ms_p50"] for l, s in merged["summary"].items())
    (OUT / "spoken_matrix.json").write_text(json.dumps(merged, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(merged["c14_vs_c16"], indent=1), "failed:", failed, "latency_valid:", merged["latency_valid"])
    return 1 if failed else 0


def run_one(lang: str, out: str) -> int:
    from scripts.c14 import spoken_manager_copilot_ssi08 as harness
    client = harness.httpx.Client
    harness.httpx.Client = lambda **kw: client(**{**kw, "timeout": 600})
    harness.OUT = Path(out)
    sys.argv = [sys.argv[0], "--langs", lang]
    return harness.main()


if __name__ == "__main__" and "--one" in sys.argv:
    sys.exit(run_one(*sys.argv[sys.argv.index("--one") + 1:][:2]))
if __name__ == "__main__":
    sys.exit(main())
