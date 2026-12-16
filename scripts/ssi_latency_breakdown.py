"""
SSI conversational latency breakdown (measured, per stage, on this host).

For each case the customer utterance is synthesized by Piper and recognised by faster-whisper (ASR stage), then
processed by the real CustomerVoiceAgent (sales layer + live local Ollama qwen3.5:4b for deferred turns), the reply
is checked by the OutputGuard ClaimVerifier and synthesized by Piper (whole reply and first sentence).

Ollama reports server-side phases (model load, prompt processing, generation); the responder call is not
streamed, so "first token" is reported as load + prompt processing (server-side estimate), not a client TTFT.
Telephone-only stages (RTP/AudioSocket transport, first audible audio, barge-in) are read from the genuine SIP
acceptance evidence instead of being simulated here.

Usage: python -m scripts.ssi_latency_breakdown [--reps 2]
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import statistics
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from scripts.ssi_benchmark import PRODUCTS, gpu  # noqa: E402
from src.ai.output_guard import ClaimVerifier  # noqa: E402
from src.backend.models.entities import Base, Product, Tenant  # noqa: E402
from src.backend.voice.customer_agent import CustomerVoiceAgent  # noqa: E402
from src.backend.voice.service import VoiceSessionService  # noqa: E402
from src.backend.voice.speech_engines import SpeechToTextEngine, TextToSpeechEngine  # noqa: E402

# (language, turns): the last turn of each case is the measured one; earlier turns set up the state.
CASES = [
    ("fr-FR", "deterministic", ["Je cherche le panneau solaire 400W pour ma maison."]),
    ("fr-FR", "llm_fallthrough", ["Je cherche un panneau solaire.", "Est-ce que l'installation abîme la toiture ?"]),
    ("en-US", "deterministic", ["I'm looking for the 400W solar panel."]),
    ("en-US", "llm_fallthrough", ["I need a solar panel.", "How long does the installation usually take?"]),
    ("ary-Latn", "llm_fallthrough", ["bghit panneau solaire", "wach l installation katkhser saqf?"]),
]


def _stats(xs: List[float]) -> Dict[str, Any]:
    xs = [x for x in xs if x is not None]
    if not xs:
        return {"n": 0}
    xs = sorted(xs)
    return {"n": len(xs), "p50": round(statistics.median(xs), 1), "min": round(xs[0], 1), "max": round(xs[-1], 1)}


async def run_case(lang: str, kind: str, turns: List[str]) -> Dict[str, Any]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    f = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    async with engine.begin() as c:
        await c.run_sync(Base.metadata.create_all)
    tenant, sid = f"t-lat-{uuid.uuid4().hex[:8]}", f"voice_{uuid.uuid4().hex[:10]}"
    async with f() as db:
        db.add(Tenant(id=tenant, name="Atlas Solar", slug=tenant, is_active=True))
        for pid, sku, name, cat, price in PRODUCTS:
            db.add(Product(id=f"{tenant}-{pid}", tenant_id=tenant, sku=sku, name=name, category=cat, base_price_cents=price,
                           currency="MAD", is_active=True))
        await db.commit()
    async with f() as db:
        await VoiceSessionService(db).create_session(tenant_id=tenant, voice_mode="CUSTOMER", channel_type="SIP",
                                                     caller_identifier="+212600001111", language=lang, recording_consent=True, session_id=sid)
        await db.commit()
    out: Dict[str, Any] = {"language": lang, "kind": kind}
    for i, text in enumerate(turns):
        last = i == len(turns) - 1
        if last:  # ASR on a synthetic recording of the measured utterance
            pcm, rate, _ = TextToSpeechEngine.synthesize(text, lang)
            t = time.perf_counter()
            tr = await asyncio.to_thread(SpeechToTextEngine.transcribe, pcm, rate, lang)
            out["asr_ms"] = round((time.perf_counter() - t) * 1000, 1)
            out["asr_text"] = tr.text
        async with f() as db:
            agent = CustomerVoiceAgent(db, tenant)
            t = time.perf_counter()
            r = await agent.process_turn(sid, text, is_caller_verified=True, language=lang, caller_id="+212600001111")
            await db.commit()
            wall = (time.perf_counter() - t) * 1000
    reply = r.get("agent_response") or ""
    resp = r.get("responder") or {}
    m = resp.get("llm_metrics") or {}
    si = r.get("sales_intelligence") or {}
    out.update({"reply": reply, "action": (si.get("strategy") or {}).get("action"), "agent_turn_ms": round(wall, 1),
                "ssi_overhead_ms": round(sum(v for k, v in (si.get("overhead_ms") or {}).items() if k != "core_ms"), 2),
                "llm_used": bool(resp.get("llm_status")), "llm_status": resp.get("llm_status"),
                "llm_call_ms": resp.get("llm_latency_ms"), "ollama_load_ms": m.get("ollama_load_ms"),
                "prompt_eval_ms": m.get("prompt_eval_ms"), "prompt_tokens": m.get("prompt_eval_count"),
                "eval_ms": m.get("eval_ms"), "generated_tokens": m.get("eval_count"),
                "fallback": resp.get("fallback"), "problems": resp.get("problems")})
    if m.get("eval_ms") and m.get("eval_count"):
        out["tokens_per_s"] = round(m["eval_count"] / (m["eval_ms"] / 1000), 1)
    if m.get("prompt_eval_ms") is not None:
        out["server_first_token_estimate_ms"] = round((m.get("ollama_load_ms") or 0) + m["prompt_eval_ms"], 1)
    t = time.perf_counter()
    ClaimVerifier.verify(reply, None)
    out["claim_verification_ms"] = round((time.perf_counter() - t) * 1000, 3)
    tool_ms = [x.get("latency_ms") for x in r.get("executed_tools") or [] if x.get("latency_ms") is not None]
    out["tool_execution_ms"] = round(sum(tool_ms), 1) if tool_ms else None
    t = time.perf_counter()
    TextToSpeechEngine.synthesize(reply, lang)
    out["tts_full_reply_ms"] = round((time.perf_counter() - t) * 1000, 1)
    first = re.split(r"(?<=[.!?؟])\s+", reply.strip())[0] if reply.strip() else ""
    t = time.perf_counter()
    TextToSpeechEngine.synthesize(first, lang)
    out["tts_first_sentence_ms"] = round((time.perf_counter() - t) * 1000, 1)
    await engine.dispose()
    return out


async def main(reps: int) -> None:
    TextToSpeechEngine.synthesize("Initialisation.", "fr-FR"); SpeechToTextEngine._load()
    rows = []
    for _ in range(reps):
        for lang, kind, turns in CASES:
            rows.append(await run_case(lang, kind, turns))
            print(json.dumps({k: rows[-1].get(k) for k in ("language", "kind", "agent_turn_ms", "llm_call_ms", "tts_first_sentence_ms")}), flush=True)
    sip = {}
    p = Path("evidence/commercial/ssi_sip_acceptance.json")
    if p.exists():
        d = json.loads(p.read_text(encoding="utf-8"))
        firsts = [t["first_audio_ms_after_speech_end"] for s in d["scenarios"] for t in (s.get("call") or {}).get("turns", [])
                  if t.get("first_audio_ms_after_speech_end") is not None]
        sip = {"source": str(p).replace("\\", "/"), "first_audible_ms_after_customer_speech_end": _stats(firsts),
               "sip_setup_ms": _stats([s["call"].get("sip_setup_ms") for s in d["scenarios"] if s.get("call")])}
    groups: Dict[str, Dict[str, Any]] = {}
    for kind in ("deterministic", "llm_fallthrough"):
        rs = [r for r in rows if r["kind"] == kind]
        groups[kind] = {k: _stats([r.get(k) for r in rs]) for k in (
            "asr_ms", "agent_turn_ms", "ssi_overhead_ms", "llm_call_ms", "ollama_load_ms", "prompt_eval_ms",
            "server_first_token_estimate_ms", "eval_ms", "tokens_per_s", "tool_execution_ms", "claim_verification_ms",
            "tts_first_sentence_ms", "tts_full_reply_ms")}
        groups[kind]["llm_used_turns"] = sum(1 for r in rs if r.get("llm_used"))
    report = {"suite": "SSI latency breakdown", "generated_at": datetime.now(timezone.utc).isoformat(), "gpu_before": gpu(),
              "class": "MEASURED on the shared development laptop (other projects' containers running); not a production SLO",
              "stages": groups,
              "telephone_stages_from_genuine_sip": sip or "NOT AVAILABLE (run scripts/ssi_sip_acceptance.py first)",
              "configured_not_measured": {"vad_end_of_turn_silence_ms": "15 frames x 20 ms = 300 ms (AudioSocket bridge setting)",
                                          "rtp_packetization_ms": 20},
              "interruption_latency": "see evidence/commercial/c05_c07_live_qualification.json (barge-in stop interval); not re-measured here",
              "notes": ["Ollama non-streamed JSON call: first token = load + prompt processing reported by the server.",
                        "ASR input is Piper speech (optimistic vs real callers)."],
              "cases": rows}
    Path("evidence/commercial/ssi_latency_breakdown.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(groups, indent=1))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--reps", type=int, default=2)
    asyncio.run(main(ap.parse_args().reps))
