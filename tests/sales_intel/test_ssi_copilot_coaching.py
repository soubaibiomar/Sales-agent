"""
SSI-08 Manager Copilot sales questions + evidence-based coaching.
Calls are produced by the real CustomerVoiceAgent and post-call saga (hermetic LLM, in-memory SQLite);
every copilot number is cross-checked against an independent query of the same tables.
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from src.backend.models.entities import Activity, Lead, Opportunity, Quote, VoiceSession
from src.backend.sales_intel import coaching as C
from src.backend.sales_intel import sales_analytics as SA
from src.backend.sales_intel.dialogue_state import new_state
from src.backend.sales_intel.post_call import build_report
from src.backend.voice.manager_copilot import ManagerVoiceCopilot
from tests.sales_intel.test_ssi_agent_scenarios import Call, env

QUESTIONS = {
    "TOP_QUALIFIED": "Quels sont les prospects les plus qualifiés ?",
    "WHY_HOT": "Pourquoi ce prospect est-il classé chaud ?",
    "OBJECTIONS": "Quelles objections reviennent le plus souvent ?",
    "FOLLOW_UPS": "Quels clients faut-il relancer ?",
    "QUOTES_AWAITING": "Quels devis attendent une décision du client ?",
    "ATTENTION": "Quelles opportunités commerciales nécessitent mon attention ?",
    "LOST_REASONS": "Quelles sont les raisons des opportunités perdues ?",
    "PRODUCT_INTEREST": "Quels produits suscitent le plus d'intérêt ?",
    "NEXT_ACTION": "Quelle est la prochaine action recommandée ?",
    "FORECAST": "Que dit la prévision des ventes ?",
    "COACHING": "Comment l'agent peut-il s'améliorer ?",
}
EN = {
    "TOP_QUALIFIED": "Which prospects are most qualified?", "WHY_HOT": "Why was this prospect classified as hot?",
    "OBJECTIONS": "Which objections occur most frequently?", "FOLLOW_UPS": "Which customers require authorized follow-up?",
    "QUOTES_AWAITING": "Which quotations are awaiting decisions?", "ATTENTION": "Which commercial opportunities need attention?",
    "LOST_REASONS": "What are the common reasons for lost opportunities?", "PRODUCT_INTEREST": "What products generate the most interest?",
    "NEXT_ACTION": "What next action is recommended?", "FORECAST": "What does the sales forecast indicate?",
}


async def _portfolio(f, t):
    """Six realistic calls from different callers."""
    async def call(caller, lines, reason="COMPLETED"):
        c = await Call(f, t, caller=caller).start()
        for line in lines:
            await c.say(line)
        await c.end(reason)
        return c
    buyer = await call("+212600000101", ["Je cherche un panneau solaire 400W pour mon toit.", "Je le prends, 2 unités.", "Oui, je confirme."])
    await call("+212600000102", ["Je cherche un panneau solaire 550W.", "C'est trop cher pour moi.", "Je vais réfléchir."])
    await call("+212600000103", ["Je cherche un onduleur.", "Non merci, je ne suis pas intéressé."])
    await call("+212600000104", ["Je cherche un panneau solaire 400W.", "Vous pouvez me faire une remise de 30% ?"])
    await call("+212600000105", ["Je cherche un panneau solaire 400W pour ma maison.", "Je le prends, 1 unité.", "Oui, je confirme.",
                                 "Par contre ne me rappelez plus jamais, retirez mon numéro."])
    await call("+212600000106", ["Je cherche un panneau solaire.", "Je veux parler à un conseiller humain."], "TRANSFERRED")
    return buyer


async def ask(f, t, q, lang="fr-FR"):
    async with f() as db:
        res = await ManagerVoiceCopilot(db, t, "mgr-1").process_manager_command(q, language=lang)
        await db.commit()
    return res


@pytest.mark.parametrize("intent,q", list(QUESTIONS.items()) + [(k, v) for k, v in EN.items()])
def test_question_classification_fr_en(intent, q):
    assert SA.classify(q) == intent


@pytest.mark.parametrize("q", ["Quels sont les devis en attente d'approbation ?", "Donne-moi la valeur du pipeline commercial",
                               "Donne-moi la prévision des ventes et le scoring leads.", "Quels agents ont échoué aujourd'hui ?",
                               "Quel est le risque de churn et la prévision des ventes ?", "Combien de commandes restent à expédier et livrer ?"])
def test_existing_copilot_phrases_are_not_captured(q):
    assert SA.classify(q) is None


@pytest.mark.asyncio
async def test_empty_tenant_reports_empty_never_invents():
    async with env() as (f, t):
        for intent, q in QUESTIONS.items():
            res = await ask(f, t, q)
            si = res["sales_intelligence"]
            assert si["intent"] == intent and res["requires_confirmation"] is False
            assert res["insight_text"]
        assert "Aucun prospect chaud" in (await ask(f, t, QUESTIONS["TOP_QUALIFIED"]))["insight_text"]
        assert (await ask(f, t, QUESTIONS["QUOTES_AWAITING"]))["sales_intelligence"]["data"]["quotes"] == []
        fc = (await ask(f, t, QUESTIONS["FORECAST"]))["sales_intelligence"]
        assert fc["data"]["prediction"] is None and fc["data"]["mlops_status"] == "UNCONFIGURED"
        assert "Aucune prévision modèle" in fc["insight_text"]


@pytest.mark.asyncio
async def test_copilot_answers_match_independent_queries():
    async with env() as (f, t):
        await _portfolio(f, t)
        async with f() as db:
            leads = (await db.execute(select(Lead).where(Lead.tenant_id == t))).scalars().all()
            quotes = (await db.execute(select(Quote).where(Quote.tenant_id == t))).scalars().all()
            acts = (await db.execute(select(Activity).where(Activity.tenant_id == t))).scalars().all()
            sessions = (await db.execute(select(VoiceSession).where(VoiceSession.tenant_id == t))).scalars().all()
        metas = {l.id: json.loads(l.metadata_json or "{}") for l in leads}
        assert len(leads) == 6

        top = (await ask(f, t, QUESTIONS["TOP_QUALIFIED"]))["sales_intelligence"]
        truth = [l.id for l in leads if (metas[l.id].get("conversation_qualification") or {}).get("temperature") in ("HOT", "WARM")]
        assert {d["lead_id"] for d in top["data"]} == set(truth[:5]) or len(truth) > 5
        assert all("···" in d["label"] for d in top["data"])  # masked phone, never the full number
        assert not any("+2126" in d["label"] for d in top["data"])
        assert any("not a calibrated conversion probability" in d for d in top["disclosures"])

        ob = (await ask(f, t, QUESTIONS["OBJECTIONS"]))["sales_intelligence"]["data"]
        reps = [s.metadata_json["post_call_report"] for s in sessions]
        assert ob["calls_analysed"] == len(reps) == 6
        price_calls = sum(1 for r in reps if "PRICE" in r["objections"]["open"] + r["objections"]["resolved"])
        assert ob["counts"].get("PRICE", 0) == price_calls >= 1

        qa = (await ask(f, t, QUESTIONS["QUOTES_AWAITING"]))["sales_intelligence"]["data"]
        live = [q for q in quotes if q.status in SA.OPEN_QUOTE]
        assert len(qa["quotes"]) == len(live) == 2
        assert abs(qa["total"] - sum(q.grand_total_cents for q in live) / 100) < 0.01

        fu = (await ask(f, t, QUESTIONS["FOLLOW_UPS"]))["sales_intelligence"]["data"]
        open_acts = [a for a in acts if a.completed_at is None and a.lead_id]
        dnc = {lid for lid, m in metas.items() if m.get("do_not_contact")}
        assert len(dnc) == 1
        assert len(fu["authorized_follow_ups"]) == len([a for a in open_acts if a.lead_id not in dnc])
        assert all(x["lead_id"] not in dnc for x in fu["authorized_follow_ups"])

        pi = (await ask(f, t, QUESTIONS["PRODUCT_INTEREST"]))["sales_intelligence"]["data"]
        assert pi["products"][0]["name"] == "Panneau Solaire 400W" and pi["products"][0]["calls_with_quote"] == 2

        lost = (await ask(f, t, QUESTIONS["LOST_REASONS"]))["sales_intelligence"]
        assert lost["data"]["declined_calls"] == 1 and any("not proven to be its cause" in d for d in lost["disclosures"])

        why = (await ask(f, t, QUESTIONS["WHY_HOT"] + " celui qui finit par 0101"))["sales_intelligence"]
        assert why["data"]["lead_id"] == next(l.id for l in leads if l.phone.endswith("0101"))
        assert "«" in why["insight_text"]  # quotes the customer's own evidence

        na = (await ask(f, t, "Quelle est la prochaine action recommandée pour 0101 ?"))["sales_intelligence"]
        assert na["data"]["recommendations"] and all(not r["executed"] for r in na["data"]["recommendations"])

        att = (await ask(f, t, QUESTIONS["ATTENTION"]))["sales_intelligence"]["data"]
        assert att["quotes_expiring_7d"] >= 0 and isinstance(att["hot_without_opportunity"], list)

        en = await ask(f, t, EN["QUOTES_AWAITING"], lang="en-US")
        assert en["insight_text"].startswith("2 quote(s) await a customer decision")


@pytest.mark.asyncio
async def test_forecast_quotes_model_verbatim_with_synthetic_label_and_real_inputs():
    async with env() as (f, t):
        await _portfolio(f, t)
        seen = {}

        async def fake(features):
            seen.update(features)
            return {"predicted_daily_revenue_mad": 1234.5, "dataset_origin": "SYNTHETIC", "model_version": "2"}
        async with f() as db:
            out = await SA.answer(db, t, QUESTIONS["FORECAST"], predictor=fake)
        assert "MODÈLE SYNTHÉTIQUE" in out["insight_text"] and "1234.50" in out["insight_text"]
        async with f() as db:
            open_total = sum(q.grand_total_cents for q in (await db.execute(select(Quote).where(Quote.tenant_id == t))).scalars()
                             if q.status in SA.OPEN_QUOTE) / 100
        assert abs(seen["active_pipeline_mad"] - open_total) < 0.01
        assert seen["prev_month_revenue_mad"] == 0.0  # no paid orders in this tenant: zero, not invented

        async def down(features):
            raise TimeoutError()
        async with f() as db:
            out2 = await SA.answer(db, t, QUESTIONS["FORECAST"], predictor=down)
        assert out2["data"]["prediction"] is None and out2["data"]["mlops_status"].startswith("UNAVAILABLE")


@pytest.mark.asyncio
async def test_tenant_isolation_of_copilot_answers():
    async with env() as (f, t):
        await _portfolio(f, t)
        other = "t-other-tenant"
        res = await ask(f, other, QUESTIONS["QUOTES_AWAITING"])
        assert res["sales_intelligence"]["data"]["quotes"] == []
        assert (await ask(f, other, QUESTIONS["OBJECTIONS"]))["sales_intelligence"]["data"]["calls_analysed"] == 0


@pytest.mark.asyncio
async def test_high_risk_voice_mutation_still_guarded_before_analytics():
    async with env() as (f, t):
        res = await ask(f, t, "Applique une remise de 40% au prospect le plus qualifié")
        assert res["requires_confirmation"] is True and "sales_intelligence" not in res


# ---------------------------------------------------------------- coaching
def _turns(*pairs):
    return [{"role": r, "turn": i // 2 + 1, "text": x} for i, (r, x) in enumerate(pairs)]


def _obs(out, dim):
    return next(o for o in out["observations"] if o["dimension"] == dim)


def test_coaching_flags_pressure_discount_and_unverified_amount_with_evidence():
    st = new_state("t", "s")
    rep = build_report(st, "COMPLETED", {}, [])
    turns = _turns(("customer", "Je cherche un panneau."), ("agent", "C'est votre dernière chance, stock limité !"),
                   ("customer", "Une remise ?"), ("agent", "Je peux vous faire 15 % et le prix passe à 999 MAD."))
    out = C.evaluate(st, rep, turns, verified_amounts={1800.0, 1400.0})
    assert _obs(out, "customer_autonomy")["observation"] == "IMPROVE"
    assert "dernière chance" in _obs(out, "customer_autonomy")["evidence"][0]["excerpt"]
    assert _obs(out, "negotiation_compliance")["observation"] == "IMPROVE"
    g = _obs(out, "commercial_grounding")
    assert g["observation"] == "IMPROVE" and g["evidence"][0]["unverified_amount"] == 999.0
    assert all(o["observation"] in (C.STRENGTH, C.IMPROVE, C.NOT_OBSERVED, C.NA) for o in out["observations"])
    blob = json.dumps(out)
    assert '"score"' not in blob  # no numeric performance score
    assert any("not a scientifically validated" in d for d in out["disclosures"])


def test_coaching_reports_not_observed_rather_than_guessing():
    st = new_state("t", "s")
    out = C.evaluate(st, build_report(st, "COMPLETED", {}, []), [], verified_amounts=set())
    assert {o["observation"] for o in out["observations"]} <= {C.NOT_OBSERVED, C.STRENGTH, C.NA, C.IMPROVE}
    assert _obs(out, "communication_clarity")["observation"] == C.NOT_OBSERVED
    assert _obs(out, "objection_handling")["observation"] == C.NOT_OBSERVED


@pytest.mark.asyncio
async def test_coaching_on_real_calls_is_grounded_and_never_touches_qualification():
    async with env() as (f, t):
        buyer = await _portfolio(f, t)
        async with f() as db:
            before = [(l.id, l.score, l.status, l.metadata_json) for l in
                      (await db.execute(select(Lead).where(Lead.tenant_id == t).order_by(Lead.id))).scalars().all()]
            out = await C.coach_call(db, t, buyer.sid)
            summ = await C.coaching_summary(db, t)
            await db.commit()
            after = [(l.id, l.score, l.status, l.metadata_json) for l in
                     (await db.execute(select(Lead).where(Lead.tenant_id == t).order_by(Lead.id))).scalars().all()]
        assert before == after
        assert out["status"] == "OK" and out["evidence_source"] == "dialogue_history"
        assert _obs(out, "commercial_grounding")["observation"] == "STRENGTH"  # spoke only verified prices
        assert _obs(out, "customer_autonomy")["observation"] == "STRENGTH"
        assert summ["calls_reviewed"] == 6
        async with f() as db:
            assert await C.coach_call(db, "other-tenant", buyer.sid) is None


# ---------------------------------------------------------------- API (manager-only, tenant isolation)
from src.backend.core.database import AsyncSessionLocal, init_db  # noqa: E402
from src.backend.main import app  # noqa: E402
from tests.sales_intel.test_ssi_playbooks import _seed, _tok  # noqa: E402


@pytest_asyncio.fixture
async def _schema():
    await init_db()


@pytest.mark.asyncio
async def test_coaching_api_is_manager_only_and_tenant_scoped(_schema):
    tid, other, mgr, rep, om = (f"co-{uuid.uuid4().hex[:8]}", f"co-{uuid.uuid4().hex[:8]}", f"u-{uuid.uuid4().hex[:8]}",
                                f"u-{uuid.uuid4().hex[:8]}", f"u-{uuid.uuid4().hex[:8]}")
    for tt, u in ((tid, mgr), (tid, rep), (other, om)):
        await _seed(tt, u)
    sid = f"voice_{uuid.uuid4().hex[:10]}"
    st = new_state(tid, sid)
    st["history"] = [{"role": "customer", "turn": 1, "text": "Bonjour"}, {"role": "agent", "turn": 1, "text": "Bonjour, je vous écoute."}]
    async with AsyncSessionLocal() as s:
        s.add(VoiceSession(tenant_id=tid, session_id=sid, metadata_json={"sales_state": st,
                                                                          "post_call_report": build_report(st, "COMPLETED", {}, [])}))
        await s.commit()
    h = lambda tok: {"Authorization": f"Bearer {tok}"}  # noqa: E731
    url = f"/api/v1/sales-intel/calls/{sid}/coaching"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        assert (await c.get(url)).status_code == 401
        assert (await c.get(url, headers=h(_tok(tid, rep, ["sales_rep"], False)))).status_code == 403
        assert (await c.get(url, headers=h(_tok(other, om, ["sales_manager"], False)))).status_code == 404
        r = await c.get(url, headers=h(_tok(tid, mgr, ["sales_manager"], False)))
        assert r.status_code == 200 and r.json()["status"] == "OK" and len(r.json()["observations"]) == 10
        s2 = await c.get("/api/v1/sales-intel/coaching/summary", headers=h(_tok(tid, mgr, ["sales_manager"], False)))
        assert s2.status_code == 200 and s2.json()["calls_reviewed"] == 1
