"""
Stage 12: real Ollama integration on the local GPU.
  1. the regression run's model tests passed (tests/ai, model governance, local AI limits);
  2. live: qwen3.5:4b generates (measured TTFT / tok/s);
  3. VRAM mutual exclusion (AGENTS.md section 1.9): 4B is evicted (keep_alive 0) before 9B
     is loaded, /api/ps never lists both, 9B generates, is evicted, and 4B is restored;
  4. GPU memory before/after each phase (nvidia-smi inside the Ollama container).
Numbers are MEASURED values for this run, not targets.
"""
import argparse
import json
import subprocess
import time
import urllib.request

from common import BLOCKED, FAIL, OLLAMA, PASS, check_junit_subset, out, write_json

M4, M9 = "qwen3.5:4b", "qwen3.5:9b-q4_K_M"


def post(path, body, timeout=360):  # > the product's 300 s 9B cold-start budget
    req = urllib.request.Request(f"{OLLAMA}{path}", data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    return urllib.request.urlopen(req, timeout=timeout)  # noqa: S310 - local Ollama (caller closes)


def loaded():
    with urllib.request.urlopen(f"{OLLAMA}/api/ps", timeout=10) as r:  # noqa: S310
        return [m["name"] for m in json.loads(r.read()).get("models", [])]


def vram_mib():
    r = subprocess.run(["docker", "exec", "ollama", "nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                       capture_output=True, text=True, timeout=20)
    return int(r.stdout.strip().splitlines()[0]) if r.returncode == 0 and r.stdout.strip() else None


def evict(model, deadline=30):
    with post("/api/generate", {"model": model, "keep_alive": 0}, timeout=60) as r:
        r.read()
    end = time.monotonic() + deadline
    while time.monotonic() < end:
        if model not in loaded():
            return True
        time.sleep(1)
    return False


def placement(model):
    """Fraction of the model's bytes in VRAM, from Ollama's own /api/ps (None = not resident)."""
    with urllib.request.urlopen(f"{OLLAMA}/api/ps", timeout=10) as r:  # noqa: S310
        for m in json.loads(r.read()).get("models", []):
            if m["name"] == model:
                size, vram = int(m.get("size") or 0), int(m.get("size_vram") or 0)
                return round(vram / size, 3) if size else None
    return None


def load(model, keep_alive="5m"):
    """Explicit model preparation (empty prompt), timed on its own."""
    t0 = time.monotonic()
    with post("/api/generate", {"model": model, "prompt": "", "keep_alive": keep_alive}) as r:
        r.read()
    return round((time.monotonic() - t0) * 1000)


def generate(model, prompt, keep_alive="5m"):
    """Load (if not resident) then a short streamed generation. Load and generation are timed
    separately, and Ollama's placement of the model (GPU fraction) is recorded."""
    cold = model not in loaded()
    load_ms = load(model, "5m") if cold else 0
    gpu = placement(model)
    t0 = time.monotonic()
    ttft, chunks, final = None, [], {}
    with post("/api/generate", {"model": model, "prompt": prompt, "stream": True, "think": False, "keep_alive": keep_alive,
                                "options": {"num_predict": 48, "temperature": 0}}) as r:
        for line in r:
            obj = json.loads(line)
            if obj.get("response") and ttft is None:
                ttft = time.monotonic() - t0
            chunks.append(obj.get("response", ""))
            if obj.get("done"):
                final = obj
                break
    ev, ed = final.get("eval_count", 0), final.get("eval_duration", 0)
    return {"model": model, "cold": cold, "load_ms": load_ms, "gpu_fraction": gpu,
            "gen_ttft_ms": round((ttft or 0) * 1000), "gen_total_ms": round((time.monotonic() - t0) * 1000),
            "eval_tokens": ev,
            "tok_per_s": round(ev / (ed / 1e9), 1) if ed else None, "text_chars": len("".join(chunks).strip())}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--junit", required=True)
    ap.add_argument("--report")
    a = ap.parse_args()
    junit_code = check_junit_subset(a.junit, r"tests/ai/|test_ai_model_governance|test_local_ai_constraints|test_model_gateway",
                                    "model tests from the regression run")
    try:
        loaded()
    except Exception as exc:  # noqa: BLE001
        out(f"BLOCKED: Ollama unreachable at {OLLAMA}: {exc}")
        return BLOCKED
    steps, problems, coexist = [], [], []

    def snapshot(label):
        names = loaded()
        if M4 in names and M9 in names:
            coexist.append(label)
        steps.append({"phase": label, "loaded": names, "vram_used_mib": vram_mib()})
        out(f"  {label}: loaded={names} vram_used={steps[-1]['vram_used_mib']} MiB")

    for m in (M9, M4):
        evict(m)
    snapshot("baseline (nothing resident)")
    r4 = generate(M4, "Réponds en une phrase: quelle est la capitale du Maroc ?")
    out(f"  4B cold: {r4}")
    r4w = generate(M4, "Cite une ville du Maroc.")
    out(f"  4B warm: {r4w}")
    snapshot("after 4B generation")
    if not evict(M4):
        problems.append("4B was not evicted before loading 9B")
    snapshot("4B evicted")
    r9 = generate(M9, "In one sentence: why must a refund be approved by a second person?", keep_alive=0)
    out(f"  9B cold: {r9}")
    snapshot("after 9B generation (keep_alive 0)")
    evict(M9)
    r4b = generate(M4, "Dis bonjour.")
    out(f"  4B restored: {r4b}")
    snapshot("4B restored")
    for r in (r4, r4w, r9, r4b):
        if r["eval_tokens"] <= 0 or r["text_chars"] == 0:
            problems.append(f"{r['model']} produced no tokens")
    if coexist:
        problems.append(f"4B and 9B resident simultaneously at: {coexist}")
    if M4 not in loaded():
        problems.append("4B not restored after the 9B task")
    # The interactive model must run entirely on the GPU (a CPU split breaks voice latency).
    # 9B is background-only: a split is recorded and reported, never described as "on the GPU".
    warnings = []
    for r in (r4, r4w, r4b):
        if r["gpu_fraction"] is not None and r["gpu_fraction"] < 1.0:
            problems.append(f"interactive 4B only {r['gpu_fraction']:.0%} on the GPU")
    if r9["gpu_fraction"] is not None and r9["gpu_fraction"] < 1.0:
        warnings.append(f"9B only {r9['gpu_fraction']:.0%} on the GPU ({r9['tok_per_s']} tok/s): VRAM is held "
                        "outside Selia's Ollama (see preflight); background reasoning is CPU-bound on this host")
    for w in warnings:
        out("WARNING: " + w)
    write_json(a.report, {"measured": [r4, r4w, r9, r4b], "phases": steps, "violations": problems, "warnings": warnings,
                          "note": "Measured on this host for this run (RTX 4060 Laptop 8 GB); not SLO targets."})
    for p in problems:
        out("FAIL: " + p)
    if problems or junit_code != PASS:
        return FAIL if junit_code != BLOCKED else BLOCKED
    out("Ollama PASS: 4B fully on the GPU, 4B and 9B never co-resident, 4B restored; 9B GPU fraction "
        f"{r9['gpu_fraction']}" + (" (DEGRADED, see warning)" if warnings else ""))
    return PASS


if __name__ == "__main__":
    raise SystemExit(main())
