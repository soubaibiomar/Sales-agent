"""
C16 / SSI-08 SPOKEN matrix: the unchanged C14 harness (Piper audio -> real HTTP -> CPU Whisper -> copilot) run on
the C16 matcher, with the C14 score next to the new one.

Gate: refuses to load Whisper below 2 GB of free RAM and records the refusal as NOT TESTED. Whisper lives in this
process only, so its memory is released on exit. Needs the dev PostgreSQL on 127.0.0.1:5432.

Voices: fr/en are native Piper voices. ar-MA and ary-Arab are read by a Jordanian voice (ar_JO-kareem), so the
Darija figure says nothing about Moroccan speakers. Arabizi has no voice and is text-only.

Usage: python scripts/c16/spoken_ssi08_matrix.py [--langs fr-FR,en-US,ar-MA,ary-Arab]
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import psutil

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
    if "--langs" not in sys.argv:
        sys.argv += ["--langs", "fr-FR,en-US,ar-MA,ary-Arab"]
    from scripts.c14 import spoken_manager_copilot_ssi08 as harness
    harness.OUT = OUT / "spoken_matrix.json"
    code = harness.main()
    if code:
        return code
    ev = json.loads(harness.OUT.read_text(encoding="utf-8"))
    before = json.loads(C14.read_text(encoding="utf-8"))["summary"]
    ev["what"] = "End-to-end SPOKEN score (ASR + matcher) on synthetic audio. Real Moroccan speakers: NOT VERIFIED."
    ev["free_ram_mb_before_load"] = free
    ev["c14_vs_c16"] = {l: {"c14": before[l]["intent_matches"], "c16": s["intent_matches"], "of": s["commands"]}
                        for l, s in ev["summary"].items()}
    harness.OUT.write_text(json.dumps(ev, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(ev["c14_vs_c16"], indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
