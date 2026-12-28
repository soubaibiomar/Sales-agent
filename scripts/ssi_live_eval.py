"""
SSI live evaluation (class: LIVE MODEL EVALUATION, not telephone acceptance).
Runs representative multi-turn conversations through the real CustomerVoiceAgent with the real
ConversationSupervisor -> local Ollama qwen3.5:4b for turns that are not handled deterministically,
over an in-memory SQLite catalogue. Also micro-benchmarks the SSI layer (tracker + strategy + qualification).
Writes evidence/commercial/ssi_live_qwen_eval.json. Synthetic data only.
"""
import asyncio
import json
import statistics
import subprocess
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from src.backend.models.entities import Base, Product, Tenant  # noqa: E402
from src.backend.sales_intel.dialogue_state import DialogueStateTracker, new_state  # noqa: E402
from src.backend.sales_intel.sales_turn import provisional_qualification  # noqa: E402
from src.backend.sales_intel.strategy import SalesStrategyEngine  # noqa: E402
from src.backend.voice.customer_agent import CustomerVoiceAgent  # noqa: E402
from src.backend.voice.service import VoiceSessionService  # noqa: E402

CATALOG = [("PANEL-400", "Panneau Solaire 400W", "SOLAR", 180000), ("PANEL-300", "Panneau Solaire 300W", "SOLAR", 140000),
           ("INV-5K", "Onduleur Hybride 5kW", "INVERTER", 650000)]
CONVERSATIONS = {
    "b2c_discovery_then_need": ["Bonjour.", "Quels sont vos délais de livraison en général ?", "Je cherche un panneau solaire pour ma maison."],
    "b2c_objection_then_close": ["Je cherche un panneau solaire 400W.", "C'est trop cher.", "D'accord, je le prends, 2 unités.", "Oui, je confirme."],
    "b2b_process": ["Notre société cherche des onduleurs pour nos bureaux.", "Comment fonctionne votre service après-vente ?",
                    "Je dois voir avec mon directeur, ça passe par le service achats."],
    "darija_refusal": ["سلام، بغيت نعرف على الطاقة الشمسية", "ما بغيتش، شكراً"],
}


def gpu():
    try:
        return subprocess.run(["nvidia-smi", "--query-gpu=memory.used,memory.total", "--format=csv,noheader"],
                              capture_output=True, text=True, timeout=10).stdout.strip()
    except Exception as exc:  # noqa: BLE001
        return f"unavailable: {type(exc).__name__}"


async def run():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    f = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    async with engine.begin() as c:
        await c.run_sync(Base.metadata.create_all)
    tenant = "t-ssi-live"
    async with f() as db:
        db.add(Tenant(id=tenant, name="Atlas Solar", slug=tenant, is_active=True))
        for sku, name, cat, price in CATALOG:
            db.add(Product(id=f"{tenant}-{sku}", tenant_id=tenant, sku=sku, name=name, category=cat, base_price_cents=price,
                           currency="MAD", is_active=True))
        await db.commit()
    out = {"gpu_before": gpu(), "conversations": {}}
    for name, turns in CONVERSATIONS.items():
        lang = "ary-Arab" if name.startswith("darija") else "fr-FR"
        sid = f"live_{uuid.uuid4().hex[:8]}"
        async with f() as db:
            await VoiceSessionService(db).create_session(tenant_id=tenant, voice_mode="CUSTOMER", channel_type="SIP",
                                                         caller_identifier="+212600000099", language=lang,
                                                         recording_consent=True, session_id=sid)
            await db.commit()
        rows = []
        for text in turns:
            async with f() as db:
                agent = CustomerVoiceAgent(db, tenant)
                t0 = time.perf_counter()
                r = await agent.process_turn(sid, text, is_caller_verified=True, language=lang, caller_id="+212600000099")
                total = (time.perf_counter() - t0) * 1000
                await db.commit()
            si = r["sales_intelligence"]
            rows.append({"customer": text, "agent": r["agent_response"][:400], "action": si["strategy"]["action"],
                         "technique": si["strategy"]["technique"], "stage": si["stage"],
                         "llm_used": si["strategy"]["action"] in ("DEFER", "DEFERRED_WITH_QUESTION") and not r.get("executed_tools"),
                         "tools": [t.get("tool_name") for t in r.get("executed_tools", [])],
                         "temperature": si["qualification"]["temperature"], "score": si["qualification"]["score"],
                         "coverage": si["qualification"]["coverage"], "turn_total_ms": round(total, 1),
                         "ssi_overhead_ms": si["overhead_ms"]})
            print(name, "|", rows[-1]["action"], "|", rows[-1]["turn_total_ms"], "ms |", rows[-1]["agent"][:110])
        out["conversations"][name] = rows
    out["gpu_after"] = gpu()
    await engine.dispose()

    # micro-benchmark: deterministic SSI layer only (no DB, no LLM)
    catalog = [{"id": s, "sku": s, "name": n, "price_cents": p, "currency": "MAD", "category": c} for s, n, c, p in CATALOG]
    utterances = ["Je cherche un panneau solaire 400W pour ma maison.", "C'est trop cher, mon budget est de 1500 dirhams.",
                  "En fait plutôt 2000 dirhams, je veux l'acheter cette semaine.", "Rappelez-moi demain par WhatsApp."]
    samples = []
    for i in range(400):
        st = new_state("t", "s")
        tr = DialogueStateTracker(catalog)
        for u in utterances:
            t0 = time.perf_counter()
            tr.update(st, u, tenant_id="t", session_id="s")
            SalesStrategyEngine(st["playbook_id"]).select(st)
            provisional_qualification(st, catalog)
            samples.append((time.perf_counter() - t0) * 1000)
    samples.sort()
    q = lambda p: round(samples[int(p * (len(samples) - 1))], 3)  # noqa: E731
    out["ssi_layer_microbenchmark_ms"] = {"n": len(samples), "p50": q(.5), "p95": q(.95), "p99": q(.99), "max": round(samples[-1], 3),
                                         "scope": "tracker.update + strategy.select + qualification (CPU, no DB/LLM)"}
    out["notes"] = ["Live qwen3.5:4b via local Ollama under host contention (other projects' containers hold VRAM; see gpu_before).",
                    "turn_total_ms includes LLM time on DEFER turns; not telephone end-to-end latency.",
                    "Synthetic catalogue and customers; no conversion claims."]
    out["generated_at_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    Path(ROOT / "evidence/commercial/ssi_live_qwen_eval.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print("microbenchmark", out["ssi_layer_microbenchmark_ms"])


if __name__ == "__main__":
    asyncio.run(run())
