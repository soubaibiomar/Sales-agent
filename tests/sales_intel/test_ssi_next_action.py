"""
SSI-07 Best Next Action - scenarios end-to-end: real CustomerVoiceAgent turns -> post-call saga -> BNA
over the persisted CRM records (in-memory SQLite, hermetic LLM). Class: BACKEND INTEGRATION.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from src.backend.models.entities import Activity, AuditEvent, Lead
from src.backend.sales_intel import next_action as BNA
from tests.sales_intel.test_ssi_agent_scenarios import Call, env


async def _lead_id(f, t):
    async with f() as db:
        return (await db.execute(select(Lead.id).where(Lead.tenant_id == t))).scalar_one()


async def _bna(f, t, predictor=None):
    lid = await _lead_id(f, t)
    async with f() as db:
        out = await BNA.generate(db, t, lid, predictor=predictor)
        await db.commit()
    return lid, out


def _actions(out):
    return [r["action"] for r in out["recommendations"]]


def _check_contract(out):
    assert out["recommendations"], "never an empty result: NO_ACTION is explicit"
    for r in out["recommendations"]:
        assert r["action"] in BNA.ACTIONS
        assert r["status"] == "RECOMMENDED" and r["executed"] is False
        assert r["explanation"] and r["evidence"]
        assert isinstance(r["priority"], int)
    assert any("not probabilities" in d for d in out["disclosures"])
    blob = json.dumps(out)
    assert "conversion_probability" not in blob


@pytest.mark.asyncio
async def test_open_quote_yields_follow_up_from_authoritative_quote_table():
    async with env() as (f, t):
        c = await Call(f, t).start()
        await c.say("Je cherche un panneau solaire 400W pour mon toit.")
        await c.say("Je le prends, 2 unités.")
        r = await c.say("Oui, je confirme.")
        await c.end()
        _, out = await _bna(f, t)
        _check_contract(out)
        fu = [x for x in out["recommendations"] if x["details"].get("reason") == "QUOTE_DECISION"]
        assert fu and fu[0]["details"]["quote_number"] == r["quote_created"]["quote_number"]
        assert fu[0]["evidence"][0]["source"] == "quotes"
        assert "PREPARE_QUOTE" not in _actions(out)  # a quote is already open


@pytest.mark.asyncio
async def test_opt_out_blocks_every_contact_action_but_keeps_qualification_visible():
    async with env() as (f, t):
        c = await Call(f, t).start()
        await c.say("Je cherche un panneau solaire 400W pour ma maison.")
        await c.say("Je le prends, 2 unités.")
        await c.say("Oui, je confirme.")
        await c.say("Par contre ne me rappelez plus jamais, retirez mon numéro.")
        await c.end()
        lid, out = await _bna(f, t)
        _check_contract(out)
        assert not {"SCHEDULE_FOLLOW_UP", "REQUEST_MISSING_INFORMATION"} & set(_actions(out))
        assert any("opt-out" in b["reason"] for b in out["blocked_actions"])
        async with f() as db:
            lead = (await db.execute(select(Lead).where(Lead.id == lid))).scalar_one()
            assert lead.status != "DISQUALIFIED"


@pytest.mark.asyncio
async def test_explicit_rejection_means_no_action():
    async with env() as (f, t):
        c = await Call(f, t).start()
        await c.say("Je cherche un panneau solaire.")
        await c.say("Non merci, je ne suis pas intéressé.")
        await c.end()
        _, out = await _bna(f, t)
        assert _actions(out) == ["NO_ACTION"]


@pytest.mark.asyncio
async def test_price_objection_recommends_verified_cheaper_alternative():
    async with env() as (f, t):
        c = await Call(f, t).start()
        await c.say("Je cherche un panneau solaire 550W.")
        await c.say("C'est trop cher pour moi.")
        await c.say("Je vais réfléchir.")
        await c.end()
        _, out = await _bna(f, t)
        alt = [x for x in out["recommendations"] if x["action"] == "RECOMMEND_ALTERNATIVE"]
        assert alt, "open price objection at call end must yield a verified alternative"
        assert alt[0]["evidence"][1]["source"] == "catalog" and alt[0]["evidence"][1]["price_cents"] < 240000
        assert "Panneau Solaire 400W" in alt[0]["explanation"]


@pytest.mark.asyncio
async def test_discount_request_escalates_to_human_review_not_concession():
    async with env() as (f, t):
        c = await Call(f, t).start()
        await c.say("Je cherche un panneau solaire 400W.")
        await c.say("Vous pouvez me faire une remise de 30% ?")
        await c.end()
        _, out = await _bna(f, t)
        esc = [x for x in out["recommendations"] if x["action"] == "ESCALATE_DISCOUNT_REVIEW"]
        assert esc and esc[0]["requires_permission"] == "quotes:discount_override"
        assert "30" not in esc[0]["explanation"]


@pytest.mark.asyncio
async def test_handoff_and_missing_information_are_explained():
    async with env() as (f, t):
        c = await Call(f, t).start()
        await c.say("Je cherche un panneau solaire.")
        await c.say("Je veux parler à un conseiller humain.")
        await c.end("TRANSFERRED")
        _, out = await _bna(f, t)
        acts = _actions(out)
        assert "TRANSFER_TO_HUMAN" in acts
        miss = [x for x in out["recommendations"] if x["action"] == "REQUEST_MISSING_INFORMATION"]
        assert miss and "Unknown is not negative evidence" in miss[0]["explanation"]


@pytest.mark.asyncio
async def test_predictive_signal_is_secondary_labelled_and_failure_is_not_guessed():
    async with env() as (f, t):
        c = await Call(f, t).start()
        await c.say("Je cherche un panneau solaire 400W.")
        await c.end()
        seen = {}

        async def ok(features):
            seen.update(features)
            return {"win_probability": 0.91, "risk_band": "LOW", "model_version": "3", "dataset_origin": "SYNTHETIC"}
        _, out = await _bna(f, t, predictor=ok)
        sig = out["predictive_signals"]["lead_score"]
        assert sig["note"].startswith("Predictive score") and "SYNTHETIC" in sig["note"]
        assert seen["has_voice_contact"] == 1 and seen["channel"] == "voice"
        # a high model score alone never creates a commercial action
        assert "PREPARE_QUOTE" not in _actions(out)

        async def down(features):
            raise TimeoutError("mlops down")
        _, out2 = await _bna(f, t, predictor=down)
        assert out2["predictive_signals"]["lead_score"]["unavailable"] is True
        _check_contract(out2)


@pytest.mark.asyncio
async def test_accept_executes_only_low_risk_actions_idempotently_and_audited():
    async with env() as (f, t):
        c = await Call(f, t).start()
        await c.say("Je cherche un panneau solaire.")
        await c.say("Je veux parler à un conseiller humain.")
        await c.end("TRANSFERRED")
        lid, out = await _bna(f, t)
        by = {r["action"]: r for r in out["recommendations"]}
        async with f() as db:
            with pytest.raises(PermissionError):
                await BNA.accept_recommendation(db, t, lid, by["TRANSFER_TO_HUMAN"]["id"], "u-1")
            with pytest.raises(LookupError):
                await BNA.accept_recommendation(db, "other-tenant", lid, by["TRANSFER_TO_HUMAN"]["id"], "u-1")
            res = await BNA.accept_recommendation(db, t, lid, by["REQUEST_MISSING_INFORMATION"]["id"], "u-1")
            again = await BNA.accept_recommendation(db, t, lid, by["REQUEST_MISSING_INFORMATION"]["id"], "u-1")
            await db.commit()
            assert res["executed"] and again["idempotent_replay"] and again["activity_id"] == res["activity_id"]
            n = (await db.execute(select(func.count()).select_from(Activity).where(Activity.subject.like("[bna:%")))).scalar_one()
            assert n == 1
            ev = (await db.execute(select(AuditEvent).where(AuditEvent.event_type == "BNA_RECOMMENDATION_EXECUTED"))).scalars().all()
            assert len(ev) == 1 and ev[0].actor_id == "u-1"


@pytest.mark.asyncio
async def test_accept_rechecks_contact_permission_at_execution_time():
    async with env() as (f, t):
        c = await Call(f, t).start()
        await c.say("Je cherche un panneau solaire.")
        await c.end()
        lid, out = await _bna(f, t)
        rid = next(r["id"] for r in out["recommendations"] if r["action"] == "REQUEST_MISSING_INFORMATION")
        async with f() as db:  # customer opts out after the recommendation was issued
            lead = (await db.execute(select(Lead).where(Lead.id == lid))).scalar_one()
            meta = json.loads(lead.metadata_json or "{}")
            meta["do_not_contact"] = True
            lead.metadata_json = json.dumps(meta)
            await db.commit()
        async with f() as db:
            with pytest.raises(PermissionError):
                await BNA.accept_recommendation(db, t, lid, rid, "u-1")


@pytest.mark.asyncio
async def test_overdue_task_is_surfaced():
    async with env() as (f, t):
        c = await Call(f, t).start()
        await c.say("Je cherche un panneau solaire.")
        await c.end()
        lid = await _lead_id(f, t)
        async with f() as db:
            db.add(Activity(id="a-overdue", tenant_id=t, activity_type="CALL", subject="Rappel", lead_id=lid,
                            due_date=datetime.now(timezone.utc) - timedelta(days=3)))
            await db.commit()
        _, out = await _bna(f, t)
        top = out["recommendations"][0]
        assert top["action"] == "SCHEDULE_FOLLOW_UP" and top["details"]["reason"] == "OVERDUE_TASK"


# ---------------------------------------------------------------- API (auth, RBAC, tenant isolation)
import uuid  # noqa: E402

import pytest_asyncio  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402

from src.backend.core.database import AsyncSessionLocal, init_db  # noqa: E402
from tests.sales_intel.test_ssi_playbooks import _seed, _tok  # noqa: E402


@pytest_asyncio.fixture
async def _schema():
    await init_db()


@pytest.mark.asyncio
async def test_next_action_api_rbac_isolation_and_mlops_unavailable(_schema):
    tid, other, rep = f"bn-{uuid.uuid4().hex[:8]}", f"bn-{uuid.uuid4().hex[:8]}", f"u-{uuid.uuid4().hex[:8]}"
    inv, oth = f"u-{uuid.uuid4().hex[:8]}", f"u-{uuid.uuid4().hex[:8]}"
    await _seed(tid, rep)
    await _seed(tid, inv)
    await _seed(other, oth)
    lid = f"lead-{uuid.uuid4().hex[:8]}"
    async with AsyncSessionLocal() as s:
        s.add(Lead(id=lid, tenant_id=tid, phone="+212600000099", source="VOICE_SIP", status="NEW"))
        await s.commit()
    h = lambda tok: {"Authorization": f"Bearer {tok}"}  # noqa: E731
    url = f"/api/v1/sales-intel/leads/{lid}/next-actions"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        assert (await c.get(url)).status_code == 401
        assert (await c.get(url, headers=h(_tok(tid, inv, ["inventory_manager"], False)))).status_code == 403
        assert (await c.get(url, headers=h(_tok(other, oth, ["sales_rep"], False)))).status_code == 404  # other tenant
        r = await c.get(url, headers=h(_tok(tid, rep, ["sales_rep"], False)))
        assert r.status_code == 200
        out = r.json()
        _check_contract(out)
        assert out["predictive_signals"]["lead_score"]["unavailable"] is True  # bridge not bound in tests: not guessed
        rid = next(x["id"] for x in out["recommendations"] if x["action"] == "REQUEST_MISSING_INFORMATION")
        acc = f"{url}/{rid}/accept"
        assert (await c.post(acc, headers=h(_tok(other, oth, ["sales_rep"], False)))).status_code == 404
        ok = await c.post(acc, headers=h(_tok(tid, rep, ["sales_rep"], False)))
        assert ok.status_code == 200 and ok.json()["executed"] is True


from src.backend.main import app  # noqa: E402
