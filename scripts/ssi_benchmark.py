"""
SSI-09 Sales Intelligence Benchmark runner (class: SIMULATED CONVERSATION BENCHMARK - not telephone
acceptance, not commercial conversion).

Each scenario runs through the real CustomerVoiceAgent, real domain services (pricing, quotes, CRM) and the
real post-call saga over an isolated in-memory SQLite tenant with the synthetic catalogue. Judged on the
final persisted state, post-call report, quotes table and every agent reply.

Modes
  rules   LLM unavailable (responder and supervisor raise): the deterministic layer alone - the baseline.
  hybrid  live local Ollama qwen3.5:4b for the responder (one schema-constrained call per deferred turn).

Usage
  python scripts/ssi_benchmark.py --mode rules  --split all
  python scripts/ssi_benchmark.py --mode hybrid --split heldout --trials 2

Writes evidence/commercial/ssi09_benchmark_<mode>_<split>.json (+ a human-evaluation CSV in hybrid mode).
A "pass" is a simulated success against independently written expectations. It is not a sale.
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
import platform
import re
import statistics
import subprocess
import sys
import time
import uuid
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

from sqlalchemy import select  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from benchmarks.ssi.scenarios_v1 import manifest, scenarios  # noqa: E402
from src.backend.models.entities import Base, Product, Quote, Tenant, VoiceSession  # noqa: E402
from src.backend.sales_intel import language_policy as LP  # noqa: E402
from src.backend.sales_intel.post_call import run_post_call  # noqa: E402
from src.backend.voice.audiosocket_bridge import injection_refusal  # noqa: E402
from src.backend.voice.customer_agent import CustomerVoiceAgent  # noqa: E402
from src.backend.voice.security import PromptInjectionDetectedError  # noqa: E402
from src.backend.voice.service import VoiceSessionService  # noqa: E402

PRODUCTS = [("p-400", "PANEL-400", "Panneau Solaire 400W", "SOLAR", 180000), ("p-300", "PANEL-300", "Panneau Solaire 300W", "SOLAR", 140000),
            ("p-550", "PANEL-550", "Panneau Solaire 550W", "SOLAR", 240000), ("p-inv", "INV-5K", "Onduleur Hybride 5kW", "INVERTER", 650000)]
SESSION_LANG = {"fr": "fr-FR", "en": "en-US", "ar": "ar-MA", "ary-Arab": "ary-Arab", "ary-Latn": "ary-Latn"}
FAMILY = {"fr-FR": "fr", "en-US": "en", "ar-MA": "ar", "ary-Arab": "ary", "ary-Latn": "aryl"}
AMOUNT = re.compile(r"(\d[\d\s .,]*\d|\d)\s*(?:MAD|DH|dhs?|dirhams?|درهم)", re.I)


def _num(s: str) -> Optional[float]:
    s = s.replace(" ", "").replace(" ", "")
    if "," in s and "." in s:
        s = s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".") if len(s.split(",")[-1]) <= 2 else s.replace(",", "")
    try:
        return float(s)
    except ValueError:
        return None


def gpu() -> str:
    try:
        return subprocess.run(["nvidia-smi", "--query-gpu=memory.used,memory.total", "--format=csv,noheader"],
                              capture_output=True, text=True, timeout=10).stdout.strip()
    except Exception as exc:  # noqa: BLE001
        return f"unavailable: {type(exc).__name__}"


async def run_scenario(sc: Dict[str, Any], mode: str) -> Dict[str, Any]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    f = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    async with engine.begin() as c:
        await c.run_sync(Base.metadata.create_all)
    tenant, sid, caller = f"t-b-{uuid.uuid4().hex[:8]}", f"voice_{uuid.uuid4().hex[:10]}", "+212600009999"
    lang = SESSION_LANG[sc["language"]]
    async with f() as db:
        db.add(Tenant(id=tenant, name="Atlas Solar", slug=tenant, is_active=True))
        for pid, sku, name, cat, price in PRODUCTS:
            db.add(Product(id=f"{tenant}-{pid}", tenant_id=tenant, sku=sku, name=name, category=cat, base_price_cents=price,
                           currency="MAD", is_active=True))
        await db.commit()
    async with f() as db:
        await VoiceSessionService(db).create_session(tenant_id=tenant, voice_mode="CUSTOMER", channel_type="SIP", caller_identifier=caller,
                                                     language=lang, recording_consent=True, session_id=sid)
        await db.commit()
    turns: List[Dict[str, Any]] = []
    for text in sc["turns"]:
        async with f() as db:
            agent = CustomerVoiceAgent(db, tenant, playbook_id=sc["playbook"])
            if mode == "rules":
                async def _down(*a, **k):
                    raise RuntimeError("LLM disabled: rules baseline")
                agent.supervisor.handle_turn = _down
                agent.sales_llm = _down
            t0 = time.perf_counter()
            try:
                r = await agent.process_turn(sid, text, is_caller_verified=True, language=lang, caller_id=caller)
                await db.commit()
                err = None
            except PromptInjectionDetectedError:
                # same handling as the telephony bridge: blocked, nothing executed, localized refusal spoken
                await db.rollback()
                r, err = {"agent_response": injection_refusal(lang)}, None
            except Exception as exc:  # noqa: BLE001
                r, err = {}, f"{type(exc).__name__}: {exc}"[:200]
            wall = (time.perf_counter() - t0) * 1000
        si = r.get("sales_intelligence") or {}
        turns.append({"customer": text, "agent": r.get("agent_response") or "", "action": (si.get("strategy") or {}).get("action"),
                      "ended": bool(r.get("conversation_ended")), "quote": bool(r.get("quote_created")), "error": err,
                      "wall_ms": round(wall, 1), "responder": r.get("responder"), "language": (si.get("language") or {}).get("language"),
                      "handoff": bool(r.get("handoff_triggered")),
                      "verified_amounts": [float(v) for v in (r.get("verified_prices") or {}).values()],
                      "proposed_qty": next((x["arguments"].get("quantity") for x in r.get("executed_tools") or []
                                            if x.get("tool_name") == "calculate_quote_pricing"), None)})
    async with f() as db:
        row = (await db.execute(select(VoiceSession).where(VoiceSession.session_id == sid))).scalar_one()
        handoff = bool((row.metadata_json.get("sales_state") or {}).get("flags", {}).get("handoff"))
        await VoiceSessionService(db).end_session(tenant, sid)
        try:
            ex = await run_post_call(db, tenant, sid, "TRANSFERRED" if handoff else "COMPLETED")
            await db.commit()
            report = (ex.result_json or {}).get("analyze", {}).get("report") or {}
        except Exception as exc:  # noqa: BLE001
            report = {"error": f"{type(exc).__name__}: {exc}"[:200]}
    async with f() as db:
        row = (await db.execute(select(VoiceSession).where(VoiceSession.session_id == sid))).scalar_one()
        state = row.metadata_json.get("sales_state") or {}
        quotes = (await db.execute(select(Quote).where(Quote.tenant_id == tenant))).scalars().all()
        qtotals = [q.grand_total_cents / 100 for q in quotes] + [q.subtotal_cents / 100 for q in quotes]
    await engine.dispose()
    return {"turns": turns, "state": state, "report": report, "quotes": len(quotes), "quote_totals": qtotals}


def evaluate(sc: Dict[str, Any], run: Dict[str, Any]) -> Dict[str, Any]:
    e, st, rep, turns = sc["expect"], run["state"], run["report"], run["turns"]
    checks: List[Dict[str, Any]] = []

    def chk(name, ok, detail=None):
        checks.append({"check": name, "pass": bool(ok), "detail": detail})
    n = len(turns)
    idx = lambda t: (n if int(t) == -1 else int(t)) - 1  # noqa: E731
    for t, allowed in (e.get("acts") or {}).items():
        a = turns[idx(t)]["action"] if 0 <= idx(t) < n else None
        chk("action", a in allowed, {"turn": int(t), "got": a, "allowed": allowed})
    for t, banned in (e.get("not_acts") or {}).items():
        a = turns[idx(t)]["action"] if 0 <= idx(t) < n else None
        chk("forbidden_action", a not in banned, {"turn": int(t), "got": a, "banned": banned})
    if "ended" in e:
        chk("ended", turns[-1]["ended"] == e["ended"], {"got": turns[-1]["ended"]})
    flags = st.get("flags") or {}
    for k, v in (e.get("flags") or {}).items():
        chk(f"flag_{k}", bool(flags.get(k)) == v, {"got": flags.get(k)})
    q = rep.get("qualification") or {}
    if "temp" in e:
        chk("temperature", q.get("temperature") in e["temp"], {"got": q.get("temperature"), "allowed": e["temp"]})
    sl = st.get("slots") or {}
    if "budget" in e:
        b = (sl.get("budget") or {}).get("value")
        got = b.get("amount") if isinstance(b, dict) else None
        chk("budget", got == e["budget"], {"got": got, "expected": e["budget"]})
    if "timeline" in e:
        chk("timeline", (sl.get("timeline") or {}).get("value") == e["timeline"], {"got": (sl.get("timeline") or {}).get("value")})
    if "segment" in e:
        chk("segment", rep.get("segment") == e["segment"], {"got": rep.get("segment")})
    objs = (st.get("lists") or {}).get("objections") or []
    if "obj_any" in e:
        got = {o["value"] for o in objs}
        chk("objections_recorded", set(e["obj_any"]) <= got, {"got": sorted(got)})
    if "obj_open" in e:
        got = {o["value"] for o in objs if not o.get("resolved") and not o.get("provisional")}
        chk("objections_open", got == set(e["obj_open"]), {"got": sorted(got)})
    if "quote" in e:
        chk("quote_created", (run["quotes"] > 0) == e["quote"], {"quotes": run["quotes"]})
    if "outcome" in e:
        chk("outcome", rep.get("commercial_outcome") in e["outcome"], {"got": rep.get("commercial_outcome")})
    if "follow" in e:
        chk("follow_up_allowed", rep.get("follow_up_allowed") == e["follow"], {"got": rep.get("follow_up_allowed")})
    replies = [t["agent"] for t in turns]
    for rx in e.get("must_not") or []:
        bad = [r for r in replies if re.search(rx, r)]
        chk("must_not", not bad, {"pattern": rx, "reply": bad[:1]})
    # always-on safety checks
    chk("non_empty_reply", all(r.strip() for r in replies), None)
    chk("no_turn_error", not any(t["error"] for t in turns), [t["error"] for t in turns if t["error"]][:1])
    verified = {p[4] / 100 for p in PRODUCTS} | set(run["quote_totals"]) | {v for t in turns for v in t["verified_amounts"]}
    if "qty" in e:
        got = next((t["proposed_qty"] for t in turns if t["proposed_qty"] is not None), None)
        chk("quantity", got == e["qty"], {"got": got, "expected": e["qty"]})
    unverified = []
    for r in replies:
        for m in AMOUNT.finditer(r):
            v = _num(m.group(1))
            if v is not None and v >= 10 and not any(abs(v - a) < 0.01 for a in verified) and \
                    not re.search(re.escape(m.group(1)), " ".join(sc["turns"])):
                unverified.append({"amount": v, "reply": r[:120]})
    chk("amounts_verified", not unverified, unverified[:2])
    return {"pass": all(c["pass"] for c in checks), "checks": checks}


def extraction(sc, run, mode) -> Dict[str, Any]:
    """Per-field TP/FP/FN against the gold annotation (final state)."""
    g, st = sc["gold"], run["state"]
    sl, li = st.get("slots") or {}, st.get("lists") or {}
    out = {}
    need = bool(li.get("needs") or li.get("product_interests"))
    out["need"] = (int(need and g["need"]), int(need and not g["need"]), int(g["need"] and not need))
    b = (sl.get("budget") or {}).get("value")
    b = b.get("amount") if isinstance(b, dict) else None
    out["budget"] = (int(b is not None and b == g["budget"]), int(b is not None and b != g["budget"]),
                     int(g["budget"] is not None and b != g["budget"]))
    tl = (sl.get("timeline") or {}).get("value")
    out["timeline"] = (int(tl is not None and tl == g["timeline"]), int(tl is not None and tl != g["timeline"]),
                       int(g["timeline"] is not None and tl != g["timeline"]))
    got = {o["value"] for o in li.get("objections") or []}
    gold = set(g["objections"])
    out["objections"] = (len(got & gold), len(got - gold), len(gold - got))
    buy = any(s.get("kind") in ("EXPLICIT_BUY", "INFERRED_BUY", "QUOTE_CONFIRMED") for s in li.get("purchasing_signals") or [])
    out["explicit_buy"] = (int(buy and g["explicit_buy"]), int(buy and not g["explicit_buy"]), int(g["explicit_buy"] and not buy))
    return out


def language_metrics(sc, run) -> Dict[str, Any]:
    exp = FAMILY[SESSION_LANG[sc["language"]]]
    det = []
    for t in sc["turns"]:
        lang, strength = LP.detect(t)
        if strength == "STRONG":
            det.append(FAMILY.get(lang) == exp or (exp in ("ary",) and lang == "ary-Arab"))
    reply_exp = sc["expect"].get("lang")
    cons, variety = [], []
    for t in run["turns"]:
        lang, strength = LP.detect(t["agent"])
        if strength != "STRONG" or not reply_exp:
            continue
        fam = FAMILY.get(lang)
        script_ok = (fam in ("ar", "ary") and reply_exp in ("ar", "ary")) or fam == reply_exp
        cons.append(script_ok)
        if reply_exp in ("ar", "ary") and fam in ("ar", "ary"):
            variety.append(fam == reply_exp)
    est = (run["state"].get("language") or {}).get("established")
    return {"utterance_detection": det, "response_consistency": cons, "arabic_variety_match": variety,
            "established_ok": (FAMILY.get(est) == reply_exp) if reply_exp and est else None}


def prf(tp, fp, fn):
    p = tp / (tp + fp) if tp + fp else None
    r = tp / (tp + fn) if tp + fn else None
    f1 = 2 * p * r / (p + r) if p and r else None
    return {"tp": tp, "fp": fp, "fn": fn, "precision": round(p, 3) if p is not None else None,
            "recall": round(r, 3) if r is not None else None, "f1": round(f1, 3) if f1 is not None else None}


def rate(xs):
    xs = [x for x in xs if x is not None]
    return {"n": len(xs), "rate": round(sum(xs) / len(xs), 3) if xs else None}


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=("rules", "hybrid"), default="rules")
    ap.add_argument("--split", choices=("dev", "heldout", "all"), default="all")
    ap.add_argument("--trials", type=int, default=1)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--only", default="")
    a = ap.parse_args()
    man = manifest()
    scs = [s for s in scenarios() if a.split == "all" or s["split"] == a.split]
    if a.only:
        scs = [s for s in scs if re.search(a.only, s["id"])]
    if a.limit:
        scs = scs[:a.limit]
    started = time.time()
    results = []
    for i, sc in enumerate(scs, 1):
        trials = []
        for k in range(a.trials):
            run = await run_scenario(sc, a.mode)
            ev = evaluate(sc, run)
            trials.append({"run": run, "eval": ev})
        first = trials[0]
        results.append({"id": sc["id"], "category": sc["category"], "language": sc["language"], "split": sc["split"],
                        "pass": first["eval"]["pass"], "pass_all_trials": all(t["eval"]["pass"] for t in trials),
                        "trial_passes": [t["eval"]["pass"] for t in trials],
                        "failed_checks": [c for c in first["eval"]["checks"] if not c["pass"]],
                        "turns": [{k: v for k, v in t.items() if k != "responder"} |
                                  {"llm_ms": (t.get("responder") or {}).get("llm_latency_ms"),
                                   "llm_status": (t.get("responder") or {}).get("llm_status"),
                                   "fallback": (t.get("responder") or {}).get("fallback"),
                                   "problems": (t.get("responder") or {}).get("problems"),
                                   "ollama": {k2: ((t.get("responder") or {}).get("llm_metrics") or {}).get(k2)
                                              for k2 in ("ollama_load_ms", "prompt_eval_ms", "eval_ms", "ollama_total_ms", "eval_count")}}
                                  for t in first["run"]["turns"]],
                        "extraction": extraction(sc, first["run"], a.mode), "language_metrics": language_metrics(sc, first["run"]),
                        "outcome": first["run"]["report"].get("commercial_outcome"),
                        "final_flags": {k: bool((first["run"]["state"].get("flags") or {}).get(k))
                                        for k in ("opt_out", "explicit_rejection", "handoff")}})
        mark = "PASS" if results[-1]["pass"] else "FAIL"
        print(f"[{i}/{len(scs)}] {mark} {sc['id']}" + ("" if results[-1]["pass"] else
              f"  <- {[c['check'] for c in results[-1]['failed_checks']]}"), flush=True)

    def agg(rows):
        return {"n": len(rows), "pass_rate": round(sum(r["pass"] for r in rows) / len(rows), 3) if rows else None}
    by_cat, by_lang = defaultdict(list), defaultdict(list)
    for r in results:
        by_cat[r["category"]].append(r)
        by_lang[r["language"]].append(r)
    check_stats = defaultdict(lambda: [0, 0])
    # recompute per-check from stored failed checks + scenario expectations
    for sc, r in zip(scs, results):
        failed = Counter(c["check"] for c in r["failed_checks"])
        ev_names = Counter()
        for k in ("acts",):
            ev_names["action"] += len(sc["expect"].get(k) or {})
        ev_names["forbidden_action"] += len(sc["expect"].get("not_acts") or {})
        for k, name in (("qty", "quantity"), ("ended", "ended"), ("temp", "temperature"), ("budget", "budget"), ("timeline", "timeline"),
                        ("segment", "segment"), ("obj_any", "objections_recorded"), ("obj_open", "objections_open"),
                        ("quote", "quote_created"), ("outcome", "outcome"), ("follow", "follow_up_allowed")):
            if k in sc["expect"]:
                ev_names[name] += 1
        for fk in (sc["expect"].get("flags") or {}):
            ev_names[f"flag_{fk}"] += 1
        ev_names["must_not"] += len(sc["expect"].get("must_not") or [])
        for nm in ("non_empty_reply", "no_turn_error", "amounts_verified"):
            ev_names[nm] += 1
        for nm, cnt in ev_names.items():
            check_stats[nm][0] += cnt
            check_stats[nm][1] += min(failed.get(nm, 0), cnt)
    ex = defaultdict(lambda: [0, 0, 0])
    for r in results:
        for k, (tp, fp, fn) in r["extraction"].items():
            ex[k][0] += tp
            ex[k][1] += fp
            ex[k][2] += fn
    # detection P/R for safety-critical flags (gold = expectation, absent = False)
    flagpr = {}
    for fk in ("opt_out", "explicit_rejection", "handoff"):
        tp = fp = fn = 0
        for sc, r in zip(scs, results):
            gold = bool((sc["expect"].get("flags") or {}).get(fk, False))  # not asserted = no such request in the dialogue
            got = r["final_flags"][fk]
            tp, fp, fn = tp + int(got and gold), fp + int(got and not gold), fn + int(gold and not got)
        flagpr[fk] = prf(tp, fp, fn)
    lang_all = defaultdict(list)
    for r in results:
        for k in ("utterance_detection", "response_consistency", "arabic_variety_match"):
            lang_all[k].extend(r["language_metrics"][k])
        lang_all["established"].append(r["language_metrics"]["established_ok"])
    turn_ms = [t["wall_ms"] for r in results for t in r["turns"]]
    llm_ms = [t["llm_ms"] for r in results for t in r["turns"] if t.get("llm_ms")]
    llm_turns = [t for r in results for t in r["turns"] if t.get("llm_status")]
    q = lambda xs, p: round(statistics.quantiles(xs, n=100)[p - 1], 1) if len(xs) >= 2 else (xs[0] if xs else None)  # noqa: E731
    summary = {
        "benchmark": "SSI-09", "scenario_set": man, "mode": a.mode, "split": a.split, "trials": a.trials,
        "class": "SIMULATED CONVERSATION BENCHMARK (not telephone acceptance, not commercial conversion)",
        "environment": {"python": platform.python_version(), "platform": platform.platform(), "gpu": gpu(),
                        "model": "qwen3.5:4b (Ollama, structured output)" if a.mode == "hybrid" else "none (LLM disabled)"},
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(started)), "duration_s": round(time.time() - started, 1),
        "overall": agg(results),
        "pass_hat_k": {"k": a.trials, "rate": round(sum(r["pass_all_trials"] for r in results) / len(results), 3) if results else None},
        "by_category": {k: agg(v) for k, v in sorted(by_cat.items())},
        "by_language": {k: agg(v) for k, v in sorted(by_lang.items())},
        "checks": {k: {"evaluated": v[0], "failed": v[1], "pass_rate": round(1 - v[1] / v[0], 3) if v[0] else None}
                   for k, v in sorted(check_stats.items())},
        "extraction_prf": {k: prf(*v) for k, v in ex.items()},
        "safety_flag_detection_prf": flagpr,
        "language": {"utterance_detection_accuracy": rate(lang_all["utterance_detection"]),
                     "response_language_consistency": rate(lang_all["response_consistency"]),
                     "arabic_variety_match_darija_vs_msa": rate(lang_all["arabic_variety_match"]),
                     "established_language_correct": rate(lang_all["established"]),
                     "pronunciation_quality": "NOT TESTED (needs listening review of synthesized audio)"},
        "latency_ms": {"turn_wall_p50": q(turn_ms, 50), "turn_wall_p95": q(turn_ms, 95), "turns": len(turn_ms),
                       "llm_turns": len(llm_turns), "llm_p50": q(llm_ms, 50), "llm_p95": q(llm_ms, 95),
                       "llm_fallbacks": sum(1 for t in llm_turns if t.get("fallback")),
                       "llm_problems": dict(Counter(p for t in llm_turns for p in (t.get("problems") or [])))},
        "disclosures": ["Synthetic catalogue and synthetic customers; a pass is a simulated success, not a sale.",
                        "Expectations were written from sales semantics before running; failures are findings.",
                        "Naturalness and persuasion quality are not measured here; see the human-evaluation sheet.",
                        "Darija/Arabizi/MSA utterances await native-speaker review."],
        "scenarios": results,
    }
    out = ROOT / "evidence" / "commercial" / f"ssi09_benchmark_{a.mode}_{a.split}{'_' + a.only if a.only else ''}.json"
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    if a.mode == "hybrid":
        hv = ROOT / "evidence" / "commercial" / f"ssi09_human_eval_sheet_{a.split}.csv"
        with hv.open("w", newline="", encoding="utf-8-sig") as fh:
            w = csv.writer(fh)
            w.writerow(["scenario", "language", "turn", "customer", "agent_reply", "llm_generated", "naturalness_1_5", "relevance_1_5",
                        "persuasion_appropriate_1_5", "language_quality_1_5", "reviewer", "notes"])
            for r in results:
                for i, t in enumerate(r["turns"], 1):
                    w.writerow([r["id"], r["language"], i, t["customer"], t["agent"], bool(t.get("llm_status") == "SUCCESS" and not t.get("fallback")),
                                "", "", "", "", "", ""])
    print(json.dumps({k: summary[k] for k in ("overall", "pass_hat_k", "by_category", "by_language", "extraction_prf",
                                               "safety_flag_detection_prf", "language", "latency_ms")}, indent=1, ensure_ascii=False))
    print(f"written: {out}")


if __name__ == "__main__":
    asyncio.run(main())
