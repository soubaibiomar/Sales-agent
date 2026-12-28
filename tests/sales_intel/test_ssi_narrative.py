"""SSI-06 optional LLM narrative: non-authoritative, validated, never overwrites the structured report."""
from __future__ import annotations

import copy

import pytest
from sqlalchemy import select

from src.backend.models.entities import Lead, VoiceSession
from src.backend.sales_intel import narrative as N
from tests.sales_intel.test_ssi_agent_scenarios import Call, env


async def _quote_call(f, t):
    c = await Call(f, t).start()
    await c.say("Je cherche un panneau solaire 400W pour mon toit.")
    await c.say("Je le prends, 2 unités.")
    await c.say("Oui, je confirme.")
    await c.end()
    return c


async def _row(f, sid):
    async with f() as db:
        return (await db.execute(select(VoiceSession).where(VoiceSession.session_id == sid))).scalar_one()


def _llm(text):
    async def fake(tenant, prompt):
        fake.prompt = prompt
        return {"text": text, "model": "stub"}
    return fake


@pytest.mark.asyncio
async def test_disabled_by_default_and_report_untouched():
    async with env() as (f, t):
        c = await _quote_call(f, t)
        async with f() as db:
            assert (await N.generate(db, t, c.sid))["status"] == "DISABLED"
        assert "post_call_narrative" not in (await _row(f, c.sid)).metadata_json


@pytest.mark.asyncio
async def test_valid_narrative_is_stored_separately_and_structured_fields_unchanged():
    async with env() as (f, t):
        c = await _quote_call(f, t)
        before = copy.deepcopy((await _row(f, c.sid)).metadata_json["post_call_report"])
        async with f() as db:
            lead_before = [(l.status, l.score, l.metadata_json) for l in (await db.execute(select(Lead))).scalars()]
        total = before["verified_commercial_transactions"][0]["grand_total_cents"] / 100
        llm = _llm(f"Le client souhaite deux panneaux 400W pour son toit. Un devis de {total:.2f} MAD attend sa décision.")
        async with f() as db:
            rec = await N.generate(db, t, c.sid, enabled=True, llm=llm)
            await db.commit()
        assert rec["validated"] is True and rec["method"] == N.METHOD and rec["text"]
        meta = (await _row(f, c.sid)).metadata_json
        assert meta["post_call_report"] == before  # authoritative report never modified
        assert meta["post_call_narrative"]["text"] == rec["text"]
        async with f() as db:
            assert [(l.status, l.score, l.metadata_json) for l in (await db.execute(select(Lead))).scalars()] == lead_before
        assert "+2126" not in llm.prompt and "Je le prends" not in llm.prompt  # structured facts only, no transcript/phone


@pytest.mark.parametrize("text,problem", [
    ("Le client a commandé et payé deux panneaux.", "UNSUPPORTED_OUTCOME"),
    ("Devis de 9999.00 MAD envoyé.", "UNVERIFIED_AMOUNT"),
    ("Nous lui avons accordé une remise de 20% sur le devis.", "DISCOUNT_CLAIM"),
    ("", "EMPTY"),
])
@pytest.mark.asyncio
async def test_invalid_narrative_is_rejected_and_not_stored(text, problem):
    async with env() as (f, t):
        c = await _quote_call(f, t)
        async with f() as db:
            rec = await N.generate(db, t, c.sid, enabled=True, llm=_llm(text))
            await db.commit()
        assert rec["validated"] is False and problem in rec["problems"] and rec["text"] is None


@pytest.mark.asyncio
async def test_opt_out_narrative_must_not_invite_contact():
    async with env() as (f, t):
        c = await Call(f, t).start()
        await c.say("Je cherche un panneau solaire.")
        await c.say("Ne m'appelez plus jamais, retirez mon numéro.")
        await c.end()
        async with f() as db:
            bad = await N.generate(db, t, c.sid, enabled=True, llm=_llm("Intéressé par un panneau. Il faut le rappeler demain."))
            ok = await N.generate(db, t, c.sid, enabled=True,
                                  llm=_llm("Intérêt pour un panneau solaire, puis retrait du consentement : ne pas recontacter."))
        assert "CONTACT_AFTER_OPT_OUT" in bad["problems"] and ok["validated"] is True


@pytest.mark.asyncio
async def test_model_unavailable_or_deferred_is_recorded_not_guessed():
    async with env() as (f, t):
        c = await _quote_call(f, t)

        async def deferred(tenant, prompt):
            from src.ai.model_lifecycle import ReasoningDeferredError
            raise ReasoningDeferredError("interactive lease active")
        async with f() as db:
            rec = await N.generate(db, t, c.sid, enabled=True, llm=deferred)
        assert rec["status"].startswith("SKIPPED:") and rec["text"] is None and rec["validated"] is False
