"""Freeze the first-pass score of a fresh SSI-08 probe set, with the hashes of the rules it was scored against.

Usage: python scripts/c16/probe_first_pass.py 1|2   (refuses to overwrite an existing record)
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.backend.sales_intel.sales_analytics import classify  # noqa: E402

n = sys.argv[1]
probe = json.loads((ROOT / f"tests/sales_intel/ssi08_probe{n}.json").read_text(encoding="utf-8"))
out = ROOT / f"evidence/commercial/c16_ssi08_multilingual/probe{n}_first_pass.json"
if out.exists():
    sys.exit(f"{out.name} already recorded")
langs, misses, wrong = {}, [], 0
for intent, by_lang in probe["positive"].items():
    for lang, texts in by_lang.items():
        for t in texts:
            got = classify(t)
            s = langs.setdefault(lang, {"matched": 0, "total": 0})
            s["total"] += 1
            s["matched"] += got == intent
            wrong += got not in (None, intent)
            if got != intent:
                misses.append({"language": lang, "expected": intent, "got": got, "text": t})
hijacked = [{"text": t, "got": classify(t)} for t in probe["negative"] if classify(t)]
rec = {"note": probe["note"], "rules_sha256": {
           f: hashlib.sha256((ROOT / "src/backend/sales_intel" / f).read_bytes().replace(b"\r\n", b"\n")).hexdigest()
           for f in ("intent_patterns.py", "text_normalizer.py", "sales_analytics.py")},
       "matched": sum(s["matched"] for s in langs.values()), "total": sum(s["total"] for s in langs.values()),
       "wrong_intent": wrong, "by_language": langs,
       "negatives_refused": len(probe["negative"]) - len(hijacked), "negatives_total": len(probe["negative"]),
       "negatives_hijacked": hijacked, "misses": misses}
out.write_text(json.dumps(rec, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
print({k: rec[k] for k in ("matched", "total", "wrong_intent", "by_language", "negatives_refused", "negatives_total")}, hijacked)
for m in misses:
    print(m)
