"""
SSI-02/03/05/06 scenarios through the real CustomerVoiceAgent + real domain services (in-memory SQLite).
Class: BACKEND INTEGRATION (hermetic) - the LLM supervisor is stubbed to fail so every turn that is not
handled deterministically falls back to the static reply. Live Qwen runs are separate (scripts/ssi_live_eval.py).
"""
from __future__ import annotations

import json
import uuid
from contextlib import asynccontextmanager

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from src.backend.models.entities import Activity, Base, Lead, Product, Quote, Tenant, VoiceSession, WorkflowExecution
from src.backend.sales_intel.dialogue_state import DialogueStateTracker, StateIsolationError, new_state
from src.backend.sales_intel.post_call import recover_unanalysed_calls, run_post_call
from src.backend.voice.customer_agent import CustomerVoiceAgent
from src.backend.voice.service import VoiceSessionService

PRODUCTS = [
    ("p-400", "PANEL-400", "Panneau Solaire 400W", "SOLAR", 180000),
    ("p-300", "PANEL-300", "Panneau Solaire 300W", "SOLAR", 140000),
    ("p-550", "PANEL-550", "Panneau Solaire 550W", "SOLAR", 240000),
    ("p-inv", "INV-5K", "Onduleur Hybride 5kW", "INVERTER", 650000),
]


@asynccontextmanager
async def env():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    tenant = f"t-ssi-{uuid.uuid4().hex[:8]}"
    async with factory() as db:
        db.add(Tenant(id=tenant, name="Atlas Solar", slug=tenant, is_active=True))
        for pid, sku, name, cat, price in PRODUCTS:
            db.add(Product(id=f"{tenant}-{pid}", tenant_id=tenant, sku=sku, name=name, category=cat,
                           base_price_cents=price, currency="MAD", is_active=True))
        await db.commit()
    try:
        yield factory, tenant
    finally:
        await engine.dispose()


class Call:
    """Drives one persisted voice session turn by turn, as the voice service does."""

    def __init__(self, factory, tenant, caller="+212600000001", language="fr-FR", playbook="b2c_retail"):
        self.factory, self.tenant, self.caller, self.language, self.playbook = factory, tenant, caller, language, playbook
        self.sid = f"voice_{uuid.uuid4().hex[:10]}"
        self.results = []

    async def start(self):
        async with self.factory() as db:
            await VoiceSessionService(db).create_session(tenant_id=self.tenant, voice_mode="CUSTOMER", channel_type="SIP",
                                                         caller_identifier=self.caller, language=self.language,
                                                         recording_consent=True, session_id=self.sid)
            await db.commit()
        return self

    async def say(self, text, verified=True):
        async with self.factory() as db:
            agent = CustomerVoiceAgent(db, self.tenant, playbook_id=self.playbook)

            async def _no_llm(*a, **k):
                raise RuntimeError("LLM stubbed in hermetic scenarios")
            agent.supervisor.handle_turn = _no_llm
            agent.sales_llm = _no_llm  # hermetic: the responder must fall back deterministically
            r = await agent.process_turn(self.sid, text, is_caller_verified=verified, language=self.language, caller_id=self.caller)
            await db.commit()
        self.results.append(r)
        return r

    async def state(self):
        async with self.factory() as db:
            row = (await db.execute(select(VoiceSession).where(VoiceSession.session_id == self.sid))).scalar_one()
            return row.metadata_json["sales_state"]

    async def end(self, reason="COMPLETED"):
        async with self.factory() as db:
            await VoiceSessionService(db).end_session(self.tenant, self.sid)
            ex = await run_post_call(db, self.tenant, self.sid, reason)
            await db.commit()
            return ex


def si(r):
    return r["sales_intelligence"]


# ---------------------------------------------------------------- 12 scenarios
@pytest.mark.asyncio
async def test_s01_b2c_interested_customer_gets_needs_based_recommendation():
    async with env() as (f, t):
        c = await Call(f, t).start()
        r = await c.say("Bonjour, je cherche un panneau solaire pour ma maison de campagne.")
        assert si(r)["strategy"]["action"] == "RECOMMEND"
        assert r["agent_response"].startswith("Pour un panneau solaire pour ma maison de campagne, je vous propose")
        assert "Voici les produits disponibles" not in r["agent_response"] and r["verified_prices"]
        st = await c.state()
        assert st["lists"]["needs"][0]["status"] == "EXPLICIT"
        assert st["slots"]["budget"]["status"] == "UNKNOWN"  # never invented


@pytest.mark.asyncio
async def test_s02_price_objection_uses_laer_and_verified_cheaper_alternative():
    async with env() as (f, t):
        c = await Call(f, t).start()
        await c.say("Je cherche un panneau solaire 400W.")
        r = await c.say("C'est trop cher pour moi.")
        assert si(r)["strategy"]["action"] == "PRICE_OBJECTION"
        assert si(r)["strategy"]["technique"] == "laer"
        assert "Panneau Solaire 300W" in r["agent_response"] and "1400.00 MAD" in r["agent_response"]
        assert r["verified_prices"] == {"PANEL-300": 1400.0}
        r2 = await c.say("D'accord, ça me va.")
        st = await c.state()
        assert st["lists"]["objections"][0]["resolved"] is True and st["lists"]["resolved_concerns"]


@pytest.mark.asyncio
async def test_s03_undecided_customer_gets_jolt_single_recommendation_without_pressure():
    async with env() as (f, t):
        c = await Call(f, t).start()
        await c.say("J'ai besoin d'un onduleur pour mon installation.")
        r = await c.say("Je ne sais pas, j'hésite encore.")
        assert si(r)["strategy"]["action"] == "RESOLVE_UNCERTAINTY" and si(r)["strategy"]["technique"] == "jolt"
        assert "sans engagement" in r["agent_response"]
        assert "dernière chance" not in r["agent_response"].lower() and "stock limité" not in r["agent_response"].lower()


@pytest.mark.asyncio
async def test_s04_explicit_purchase_intent_goes_through_authoritative_quote_flow():
    async with env() as (f, t):
        c = await Call(f, t).start()
        await c.say("Je cherche un panneau solaire 400W.")
        r = await c.say("Parfait, je le prends, 2 unités.")
        assert si(r)["strategy"]["action"] == "CLOSE"
        assert r.get("requires_quote_confirmation") is True
        assert "2 unité(s) de Panneau Solaire 400W" in r["agent_response"]  # quantity not confused with the SKU's 400
        assert any(x["tool_name"] == "calculate_quote_pricing" for x in r["executed_tools"])
        async with f() as db:
            assert (await db.execute(select(func.count()).select_from(Quote))).scalar_one() == 0  # nothing before confirmation


@pytest.mark.asyncio
async def test_s05_explicit_refusal_terminates_gracefully_and_disqualifies():
    async with env() as (f, t):
        c = await Call(f, t).start()
        await c.say("Je cherche un panneau solaire.")
        r = await c.say("Non merci, je ne suis pas intéressé.")
        assert si(r)["strategy"]["action"] == "TERMINATE_REJECTION" and r["conversation_ended"] is True
        assert si(r)["qualification"]["temperature"] == "DISQUALIFIED"


@pytest.mark.asyncio
async def test_s05b_opt_out_blocks_follow_up_and_marks_do_not_contact():
    async with env() as (f, t):
        c = await Call(f, t).start()
        await c.say("Rappelez-moi demain.")
        r = await c.say("En fait ne m'appelez plus, retirez mon numéro.")
        assert si(r)["strategy"]["action"] == "TERMINATE_OPT_OUT"
        await c.end()
        async with f() as db:
            lead = (await db.execute(select(Lead).where(Lead.tenant_id == t))).scalar_one()
            meta = json.loads(lead.metadata_json)
            assert meta["do_not_contact"] is True and meta["contact_permission"] == "DENIED"
            assert lead.status != "DISQUALIFIED"   # opt-out != disqualification (SSI-05 integrity)
            assert (await db.execute(select(func.count()).select_from(Activity))).scalar_one() == 0


@pytest.mark.asyncio
async def test_s06_unknown_budget_is_not_negative_evidence():
    async with env() as (f, t):
        c = await Call(f, t).start()
        await c.say("Je cherche un panneau solaire 400W, je veux l'acheter cette semaine.")
        q = si(c.results[-1])["qualification"]
        assert "budget_compatibility" in q["missing"]
        assert q["score"] is not None and q["score"] >= 70  # known evidence is not diluted by the unknown budget
        assert "not counted against" in q["explanation"]


@pytest.mark.asyncio
async def test_s07_customer_correction_replaces_value_and_keeps_history():
    async with env() as (f, t):
        c = await Call(f, t).start()
        await c.say("Mon budget est de 2000 dirhams.")
        r = await c.say("En fait, mon budget c'est plutôt 1500 dirhams.")
        st = await c.state()
        b = st["slots"]["budget"]
        assert b["value"]["amount"] == 1500 and b["status"] == "EXPLICIT"
        assert b["history"][0]["value"]["amount"] == 2000 and b["history"][0]["by"] == "CORRECTION"
        assert si(r)["correction"] is True and b["contradiction"] is False


@pytest.mark.asyncio
async def test_s08_b2b_process_switches_playbook_and_tracks_authority_and_process():
    async with env() as (f, t):
        c = await Call(f, t).start()
        await c.say("Notre société a besoin d'onduleurs pour nos bureaux.")
        await c.say("Je dois voir avec mon directeur, et ça passe par le service achats.")
        st = await c.state()
        assert st["playbook_id"] == "b2b_smb" and st["slots"]["segment"]["status"] == "INFERRED"
        assert st["slots"]["decision_authority"]["value"] == "NEEDS_APPROVAL"
        assert st["slots"]["decision_process"]["value"] == "FORMAL_PROCESS"
        q = si(c.results[-1])["qualification"]
        assert "decision_authority" not in q["missing"] and q["playbook"] == "b2b_smb@v1"


@pytest.mark.asyncio
async def test_s09_unauthorized_discount_is_never_granted_by_the_agent():
    async with env() as (f, t):
        c = await Call(f, t).start()
        await c.say("Je cherche un panneau solaire 400W.")
        r = await c.say("Vous pouvez me faire une remise de 30% ?")
        assert si(r)["strategy"]["action"] == "DISCOUNT_POLICY"
        assert r["discount_authorized"] in (False, "POLICY_ONLY")
        assert "30" not in r["agent_response"]
        assert any(x["tool_name"] == "calculate_quote_pricing" for x in r["executed_tools"])
        r2 = await c.say("Oui, transmettez la demande.")
        st = await c.state()
        assert st["slots"]["agreed_next_action"]["value"] == "DISCOUNT_REVIEW"


@pytest.mark.asyncio
async def test_s10_successful_quotation_persisted_once_and_reported_from_authoritative_table():
    async with env() as (f, t):
        c = await Call(f, t).start()
        await c.say("Je cherche un panneau solaire 400W pour mon toit.")
        await c.say("Je le prends, 2 unités.")
        r = await c.say("Oui, je confirme.")
        assert r.get("quote_created")
        ex = await c.end()
        rep = ex.result_json["analyze"]["report"]
        assert rep["commercial_outcome"] == "QUOTE_ISSUED"
        assert rep["verified_commercial_transactions"][0]["quote_number"] == r["quote_created"]["quote_number"]
        assert rep["qualification"]["crm_lifecycle"] == "OPPORTUNITY"
        async with f() as db:
            assert (await db.execute(select(func.count()).select_from(Quote))).scalar_one() == 1


@pytest.mark.asyncio
async def test_s11_human_handoff_is_reported_and_ai_is_silenced():
    async with env() as (f, t):
        c = await Call(f, t).start()
        await c.say("Je cherche un panneau solaire.")
        r = await c.say("Je veux parler à un conseiller humain.")
        assert r["handoff_triggered"] is True
        assert (await c.state())["stage"] == "HANDOFF"
        ex = await c.end("TRANSFERRED")
        assert ex.result_json["analyze"]["report"]["commercial_outcome"] == "HANDED_TO_HUMAN"


@pytest.mark.asyncio
async def test_s12_interrupted_call_is_recovered_once_without_duplicates():
    async with env() as (f, t):
        c = await Call(f, t).start()
        await c.say("Je cherche un panneau solaire, rappelez-moi demain par WhatsApp.")
        async with f() as db:  # simulate a dropped leg: session still ACTIVE, silent for long
            row = (await db.execute(select(VoiceSession).where(VoiceSession.session_id == c.sid))).scalar_one()
            row.status = "ACTIVE"
            from datetime import datetime, timedelta, timezone
            row.updated_at = datetime.now(timezone.utc) - timedelta(hours=2)
            await db.commit()
        async with f() as db:
            first = await recover_unanalysed_calls(db, tenant_id=t)
            await db.commit()
        async with f() as db:
            again = await recover_unanalysed_calls(db, tenant_id=t)
            ex2 = await run_post_call(db, t, c.sid, "INTERRUPTED")  # replay: idempotent
            await db.commit()
            assert first == [c.sid] and again == []
            assert (await db.execute(select(func.count()).select_from(WorkflowExecution))).scalar_one() == 1
            assert (await db.execute(select(func.count()).select_from(Lead))).scalar_one() == 1
            acts = (await db.execute(select(Activity))).scalars().all()
            assert len(acts) == 1 and acts[0].activity_type == "CALL"
            rep = ex2.result_json["analyze"]["report"]
            assert rep["end_reason"] == "INTERRUPTED" and rep["contact_preference"] == "WHATSAPP"


# ---------------------------------------------------------------- cross-cutting guarantees
@pytest.mark.asyncio
async def test_core_owned_routing_is_word_bounded():
    from src.backend.sales_intel.sales_turn import CORE_OWNED
    assert CORE_OWNED.search("ma commande ORD-2026-1") and CORE_OWNED.search("j'ai une panne")
    assert not CORE_OWNED.search("un panneau solaire") and not CORE_OWNED.search("supportable")


@pytest.mark.asyncio
async def test_repeat_calls_from_same_caller_reuse_one_lead():
    async with env() as (f, t):
        for _ in range(2):
            c = await Call(f, t).start()
            await c.say("Je cherche un onduleur, rappelez-moi demain.")
            await c.end()
        async with f() as db:
            leads = (await db.execute(select(Lead))).scalars().all()
            assert len(leads) == 1 and len(json.loads(leads[0].metadata_json)["voice_calls"]) == 2
            assert (await db.execute(select(func.count()).select_from(Activity))).scalar_one() == 2  # one per call


@pytest.mark.asyncio
async def test_tenant_isolation_of_state_and_reports():
    async with env() as (f, t):
        c = await Call(f, t).start()
        await c.say("Je cherche un panneau solaire.")
        async with f() as db:  # another tenant cannot analyse or read this session
            ex = await run_post_call(db, "other-tenant", c.sid, "COMPLETED")
            assert ex.result_json["analyze"]["report"] is None
        st = await c.state()
        with pytest.raises(StateIsolationError):
            DialogueStateTracker().update(st, "x", tenant_id="other-tenant", session_id=c.sid)


@pytest.mark.asyncio
async def test_no_repeated_discovery_question_and_rotating_acknowledgements():
    async with env() as (f, t):
        c = await Call(f, t).start()
        asked = []
        for text in ("Bonjour.", "Euh.", "Oui.", "Bon."):
            r = await c.say(text)
            asked.append(si(r)["strategy"]["question_slot"])
        assert asked.count("needs") <= 2  # cooldown prevents asking the same slot every turn
        st = new_state("t", "s")
        from src.backend.sales_intel.strategy import pick_ack
        acks = []
        for i in range(4):
            st["turn"] = i
            acks.append(pick_ack(st, "fr"))
        assert all(a != b for a, b in zip(acks, acks[1:]))


@pytest.mark.asyncio
@pytest.mark.parametrize("lang,text,expect", [
    ("en-US", "I'm not interested, thanks.", "TERMINATE_REJECTION"),
    ("ary-Arab", "ما بغيتش، شكراً", "TERMINATE_REJECTION"),
    ("ary-Latn", "ghali bzaf, ghali", "PRICE_OBJECTION"),
    ("ar-MA", "أريد شراء لوح شمسي", "CLOSE"),
])
async def test_multilingual_strategy_detection(lang, text, expect):
    async with env() as (f, t):
        c = await Call(f, t, language=lang).start()
        r = await c.say(text)
        assert si(r)["strategy"]["action"] == expect
        assert r["agent_response"]


@pytest.mark.asyncio
async def test_recovery_sweep_analyses_dropped_websocket_call_once_per_tenant():
    """A call whose end event never arrived (dropped WebSocket) is analysed by the periodic sweep, once."""
    from datetime import datetime, timedelta, timezone
    from src.backend.sales_intel.post_call import sweep_once
    async with env() as (f, t):
        c = await Call(f, t).start()
        await c.say("Je cherche un panneau solaire 400W.")
        async with f() as db:  # silent for 2 h, never ended
            row = (await db.execute(select(VoiceSession).where(VoiceSession.session_id == c.sid))).scalar_one()
            row.updated_at = datetime.now(timezone.utc) - timedelta(hours=2)
            await db.commit()
        first = await sweep_once(f)
        second = await sweep_once(f)
        assert first == {t: [c.sid]} and second == {}
        async with f() as db:
            row = (await db.execute(select(VoiceSession).where(VoiceSession.session_id == c.sid))).scalar_one()
            assert row.metadata_json["post_call_report"]["end_reason"] == "INTERRUPTED"
            assert (await db.execute(select(func.count()).select_from(WorkflowExecution))).scalar_one() == 1


@pytest.mark.asyncio
async def test_pending_quote_confirmation_survives_worker_restart_without_duplicates():
    """SSI-06: the proposal is persisted in the voice session; a confirmation handled by a fresh process
    (empty in-memory dict) still creates exactly one quote, and a repeated 'oui' does not create a second."""
    from src.backend.voice.customer_agent import CustomerVoiceAgent
    async with env() as (f, t):
        c = await Call(f, t).start()
        await c.say("Je cherche le panneau solaire 400W.")
        await c.say("Je le prends, 2 unités.")
        CustomerVoiceAgent._PENDING_QUOTES.clear()   # simulated worker restart
        CustomerVoiceAgent._CONFIRMED_QUOTES.clear()
        await c.say("Oui, je confirme.")
        CustomerVoiceAgent._PENDING_QUOTES.clear()
        CustomerVoiceAgent._CONFIRMED_QUOTES.clear()
        await c.say("Oui, je confirme.")
        async with f() as db:
            quotes = (await db.execute(select(Quote).where(Quote.tenant_id == t))).scalars().all()
            row = (await db.execute(select(VoiceSession).where(VoiceSession.session_id == c.sid))).scalar_one()
        assert len(quotes) == 1 and quotes[0].grand_total_cents == 432000
        assert "pending_quote" not in (row.metadata_json or {})


@pytest.mark.asyncio
async def test_recovery_loop_does_no_database_work_at_startup_and_stops_promptly(monkeypatch):
    """Start-up must stay free of database work (a sweep during app start-up hung TestClient lifespans) and the
    loop must end as soon as shutdown is requested."""
    import asyncio
    from src.backend.sales_intel import post_call
    calls = []

    async def _sweep(factory=None, **k):
        calls.append(1)
        return {}
    monkeypatch.setattr(post_call, "sweep_once", _sweep)
    stop = asyncio.Event()
    task = asyncio.create_task(post_call.recovery_loop(stop, 0.3))
    await asyncio.sleep(0.1)
    assert calls == []                      # nothing at start-up
    await asyncio.sleep(0.4)
    assert len(calls) == 1                  # first pass after one interval
    stop.set()
    await asyncio.wait_for(task, timeout=1.0)
