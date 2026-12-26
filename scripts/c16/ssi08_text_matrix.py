"""
C16 / SSI-08 TEXT matcher matrix, before (418d675) and after, on the same phrases. No audio, no model, no database.

Writes evidence/commercial/c16_ssi08_multilingual/text_matrix.json. The spoken (ASR + matcher) score is separate.
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
import types
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.backend.sales_intel.sales_analytics import classify  # noqa: E402
from tests.sales_intel import ssi08_corpus as C  # noqa: E402

BASE = "418d675"
OUT = ROOT / "evidence" / "commercial" / "c16_ssi08_multilingual"


def base_classifier():
    src = subprocess.check_output(["git", "show", f"{BASE}:src/backend/sales_intel/sales_analytics.py"], cwd=ROOT).decode("utf-8")
    mod = types.ModuleType("sales_analytics_base")
    exec(compile(src, f"{BASE}:sales_analytics.py", "exec"), mod.__dict__)
    return mod.classify


def main() -> int:
    before = base_classifier()

    def score(rows):
        rows = list(rows)
        return {"total": len(rows), "before": sum(before(t) == i for i, t in rows), "after": sum(classify(t) == i for i, t in rows),
                "after_misses": [{"expected": i, "got": classify(t), "text": t} for i, t in rows if classify(t) != i]}

    labelled, c14 = list(C.labelled()), C.c14_rows()
    probes = {n: json.loads((ROOT / f"tests/sales_intel/ssi08_probe{n}.json").read_text(encoding="utf-8")) for n in (1, 2, 3)}
    negatives = C.NEGATIVE + [t for p in probes.values() for t in p["negative"]]
    texts = [t for *_, t in labelled] + negatives
    for t in texts:
        classify(t)
    us = []
    for _ in range(30):
        for t in texts:
            a = time.perf_counter()
            classify(t)
            us.append((time.perf_counter() - a) * 1e6)
    us.sort()
    ev = {
        "generated_at": datetime.now(timezone.utc).isoformat(), "base_commit": BASE,
        "what": "Deterministic TEXT matcher only. This is NOT spoken accuracy.",
        "phrase_origin": "Written by the author of the rules. No native speaker or real manager phrase.",
        "ssi08_11_intents": {l: score((r["expected_intent"], r["scripted_text"]) for r in c14 if r["language"] == l) for l in C.LANGS},
        "c14_whisper_transcripts_replayed": {
            "note": "Transcripts recorded in C14 re-scored by the new matcher; the rules were tuned on these. No new audio. "
                    "ary-Latn was read by a French voice and is not a valid Darija sample.",
            **{l: score((r["expected_intent"], r["transcript"]) for r in c14 if r["language"] == l) for l in C.LANGS}},
        "development_phrases": {l: score((i, t) for s, lg, i, t in labelled if s != "c14_scripted" and lg == l) for l in C.LANGS},
        "code_switched": score(C.CODE_SWITCHED), "collisions": score(C.COLLISIONS),
        "negatives": {"total": len(negatives), "refused_before": sum(before(t) is None for t in negatives),
                      "refused_after": sum(classify(t) is None for t in negatives),
                      "captured_after": [t for t in negatives if classify(t)]},
        "fresh_probes_first_pass": {
            str(n): {k: json.loads((OUT / f"probe{n}_first_pass.json").read_text(encoding="utf-8"))[k]
                     for k in ("note", "matched", "total", "wrong_intent", "by_language", "negatives_refused", "negatives_total")}
            for n in (1, 2, 3)},
        "latency_us": {"samples": len(us), "p50": round(us[len(us) // 2]), "p95": round(us[int(.95 * len(us))]),
                       "p99": round(us[int(.99 * len(us))]), "max": round(us[-1])},
    }
    (OUT / "text_matrix.json").write_text(json.dumps(ev, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    for k in ("ssi08_11_intents", "c14_whisper_transcripts_replayed", "development_phrases"):
        print(k, {l: f"{v['before']}->{v['after']}/{v['total']}" for l, v in ev[k].items() if l != "note"})
    for k in ("code_switched", "collisions"):
        print(k, f"{ev[k]['before']}->{ev[k]['after']}/{ev[k]['total']}")
    print("negatives refused", ev["negatives"]["refused_before"], "->", ev["negatives"]["refused_after"], "/", len(negatives))
    print("latency_us", ev["latency_us"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
