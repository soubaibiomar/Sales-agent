"""
Stage 13: RAG integration.
  1. the regression run's RAG tests passed (ingestion, chunking, tenant isolation, ACL roles,
     tombstoning, cross-tenant exfiltration, real-PostgreSQL RAG service);
  2. live: embeddinggemma returns real vectors on the CPU (size_vram == 0, AGENTS.md 1.9),
     identical text -> cosine 1, a related sentence scores above an unrelated one.
"""
import argparse
import json
import math
import urllib.request

from common import BLOCKED, FAIL, OLLAMA, PASS, check_junit_subset, out

MODEL = "embeddinggemma:latest"


def embed(texts):
    req = urllib.request.Request(f"{OLLAMA}/api/embed", data=json.dumps(
        {"model": MODEL, "input": texts, "options": {"num_gpu": 0}}).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:  # noqa: S310 - local Ollama
        return json.loads(r.read())["embeddings"]


def cos(a, b):
    return sum(x * y for x, y in zip(a, b)) / (math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b)))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--junit", required=True)
    a = ap.parse_args()
    code = check_junit_subset(a.junit, r"rag|adversarial_ai|test_step08_real_postgres|knowledge", "RAG tests from the regression run")
    try:
        q, same, related, unrelated = embed(["Quel est le délai de livraison pour Casablanca ?",
                                             "Quel est le délai de livraison pour Casablanca ?",
                                             "Combien de jours faut-il pour être livré à Casablanca ?",
                                             "La recette du tajine au poulet et aux olives."])
    except Exception as exc:  # noqa: BLE001
        out(f"BLOCKED: embedding model unavailable: {exc}")
        return BLOCKED
    with urllib.request.urlopen(f"{OLLAMA}/api/ps", timeout=10) as r:  # noqa: S310
        vram = {m["name"]: m.get("size_vram", 0) for m in json.loads(r.read())["models"]}
    s_same, s_rel, s_unrel = cos(q, same), cos(q, related), cos(q, unrelated)
    out(f"  dims={len(q)} cos(same)={s_same:.4f} cos(related)={s_rel:.4f} cos(unrelated)={s_unrel:.4f} "
        f"embedding size_vram={vram.get(MODEL)}")
    problems = []
    if len(q) < 256:
        problems.append(f"unexpected embedding size {len(q)}")
    if s_same < 0.999:
        problems.append("identical texts do not embed identically")
    if not s_rel > s_unrel:
        problems.append("related sentence does not score above unrelated")
    if vram.get(MODEL, 0) != 0:
        problems.append(f"embedding model is using {vram.get(MODEL)} bytes of VRAM (must run on CPU)")
    for p in problems:
        out("FAIL: " + p)
    if code != PASS:
        return code
    return FAIL if problems else PASS


if __name__ == "__main__":
    raise SystemExit(main())
