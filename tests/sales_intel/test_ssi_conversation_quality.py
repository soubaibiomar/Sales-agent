"""
Conversational-defect regressions (identity, strategy use, language continuity, non-empty fallback)
and hybrid understanding. Class: BACKEND INTEGRATION (hermetic): real agent + domain services on
in-memory SQLite; the LLM is a scripted fake so assertions are deterministic. Live Qwen quality is
measured separately by scripts/ssi_benchmark.py.
"""
from __future__ import annotations

import json

import pytest

from src.backend.sales_intel import language_policy as LP
from src.backend.sales_intel.dialogue_state import DialogueStateTracker, new_state
from src.backend.sales_intel.responder import fallback_reply, parse, validate_reply
from src.backend.sales_intel import strategy as S
from src.backend.voice.customer_agent import CustomerVoiceAgent, HUMAN_REQUEST
from tests.sales_intel.test_ssi_agent_scenarios import Call, env, PRODUCTS


def fake_llm(payloads):
    """Returns scripted JSON answers in order and records prompts."""
    calls = []

    async def _llm(system_prompt, prompt, meta):
        calls.append({"system": system_prompt, "prompt": prompt})
        body = payloads[min(len(calls) - 1, len(payloads) - 1)]
        return {"content": json.dumps(body) if isinstance(body, dict) else body, "status": "SUCCESS", "latency_ms": 1.0}
    _llm.calls = calls
    return _llm


def answer(reply, **kw):
    base = {"intent": "OTHER", "reply": reply, "needs": [], "budget_mad": None, "timeline": "UNKNOWN",
            "objection": "NONE", "buying_signal": "NONE", "evidence": ""}
    base.update(kw)
    return base


class LLMCall(Call):
    def __init__(self, *a, llm=None, **k):
        super().__init__(*a, **k)
        self.llm = llm

    async def say(self, text, verified=True):
        async with self.factory() as db:
            agent = CustomerVoiceAgent(db, self.tenant, playbook_id=self.playbook)
            agent.sales_llm = self.llm
            r = await agent.process_turn(self.sid, text, is_caller_verified=verified, language=self.language, caller_id=self.caller)
            await db.commit()
        self.results.append(r)
        return r


# ------------------------------------------------------------------ language policy
def test_language_detection_cases():
    assert LP.detect("bghit wa7ed panneau solaire 400W")[0] == "ary-Latn"
    assert LP.detect("بغيت نشري واحد البانو")[0] == "ary-Arab"
    assert LP.detect("أريد معرفة سعر المنتج")[0] == "ar-MA"
    assert LP.detect("I need a quote for three panels")[0] == "en-US"
    assert LP.detect("400W") == (None, "NONE")


def test_language_is_kept_on_weak_turns_and_switches_only_on_confirmation():
    st = new_state("t", "s")
    assert LP.resolve(st, "salam, bghit nchri panneau")["language"] == "ary-Latn"
    st["turn"] = 1
    assert LP.resolve(st, "ok")["language"] == "ary-Latn"           # weak: kept
    st["turn"] = 3
    assert LP.resolve(st, "je voudrais savoir le prix pour nous")["reason"] == "SWITCH_PENDING"
    st["turn"] = 4
    d = LP.resolve(st, "est-ce que vous avez des panneaux pour une maison")
    assert d["language"] == "fr-FR" and d["reason"] == "CONFIRMED_SWITCH"


def test_explicit_language_request_locks():
    st = new_state("t", "s")
    LP.resolve(st, "Bonjour je cherche un onduleur")
    st["turn"] = 2
    assert LP.resolve(st, "can you speak English please")["language"] == "en-US"
    st["turn"] = 3
    assert LP.resolve(st, "je veux un devis pour deux panneaux solaires")["reason"] == "LOCKED"


# ------------------------------------------------------------------ responder validation
CAT = [{"id": f"x-{sku}", "sku": sku, "name": name, "category": cat, "price_cents": price, "currency": "MAD"}
       for _, sku, name, cat, price in PRODUCTS]


def test_reply_validation_rejects_identity_leak_language_mismatch_and_ungrounded_price():
    assert "IDENTITY_LEAK" in validate_reply("En tant que Spécialiste du catalogue B2B, je vous aide.", "fr-FR", CAT, "t")
    assert any(p.startswith("LANGUAGE_MISMATCH") for p in validate_reply(
        "Bonjour, je vous propose notre panneau pour votre maison avec plaisir.", "ary-Arab", CAT, "t"))
    assert any(p.startswith("CLAIM") for p in validate_reply("Le prix est de 999 MAD.", "fr-FR", CAT, "t"))
    assert validate_reply("Le Panneau Solaire 400W est à 1800.00 MAD.", "fr-FR", CAT, "t") == []


def test_fallback_is_never_empty_in_any_language():
    st = new_state("t", "s")
    st["turn"] = 2
    for lang in LP.SUPPORTED:
        d = S.StrategyDecision("oars", S.DEFER, "DISCOVERY", "x")
        assert fallback_reply(lang, d, st).strip()
        d2 = S.StrategyDecision("spin", S.DEFERRED_WITH_QUESTION, "DISCOVERY", "x", question_slot="timeline")
        assert S.question("timeline", lang) in fallback_reply(lang, d2, st)


def test_output_guard_fallback_without_facts_is_meaningful():
    from src.ai.output_guard import OutputGuard, EvidenceEnvelope
    r = OutputGuard.inspect_and_guard("Le prix est de 12 MAD.", evidence=EvidenceEnvelope(tenant_id="t"),
                                      include_disclosure=False, language="ary-Arab")
    assert not r.is_safe and r.sanitized_text and ": ." not in r.sanitized_text and "منتوج" in r.sanitized_text


def test_parse_handles_wrapped_json():
    assert parse('Here: {"reply": "ok", "intent": "OTHER"}')["reply"] == "ok"
    assert parse("not json") is None


# ------------------------------------------------------------------ end-to-end fall-through turns
@pytest.mark.asyncio
async def test_fallthrough_uses_identity_strategy_and_language_in_prompt():
    llm = fake_llm([answer("Salam! Ana Selia, kifach n9der n3awnek lyoum?", intent="GREETING", evidence="salam")])
    async with env() as (f, t):
        c = await LLMCall(f, t, language="fr-FR", llm=llm).start()
        r = await c.say("salam labas, kifach dayrin?")
        prompt = llm.calls[0]
        assert "Selia" in prompt["system"] and "Atlas Solar" in prompt["system"]
        assert "Darija written in Latin" in prompt["prompt"] and "STRATEGY:" in prompt["prompt"]
        assert "Panneau Solaire 400W" in prompt["prompt"]           # verified facts injected
        assert r["agent_response"].startswith("Salam") and r["responder"]["llm_calls"] == 1
        assert r["sales_intelligence"]["language"]["language"] == "ary-Latn"


@pytest.mark.asyncio
async def test_role_confused_reply_is_replaced_by_localized_strategy_question():
    llm = fake_llm([answer("En tant que Spécialiste du catalogue B2B, voici nos offres.")])
    async with env() as (f, t):
        c = await LLMCall(f, t, llm=llm).start()
        r = await c.say("Bonjour, je voulais juste me renseigner un peu.")
        assert "Spécialiste" not in r["agent_response"] and r["agent_response"].strip()
        assert r["responder"]["fallback"] and "IDENTITY_LEAK" in r["responder"]["problems"]


@pytest.mark.asyncio
async def test_darija_reply_in_french_is_rejected_and_answered_in_darija():
    llm = fake_llm([answer("Bonjour, nous avons plusieurs produits disponibles pour vous aujourd'hui.")])
    async with env() as (f, t):
        c = await LLMCall(f, t, language="ar-MA", llm=llm).start()
        r = await c.say("السلام، واش عندكم شي حاجة مزيانة للدار؟")
        assert r["sales_intelligence"]["language"]["language"] == "ary-Arab"
        assert any(p.startswith("LANGUAGE_MISMATCH") for p in r["responder"]["problems"])
        assert LP.detect(r["agent_response"])[0] in ("ary-Arab", "ar-MA")


@pytest.mark.asyncio
async def test_model_unavailable_never_produces_silence():
    async def down(*a, **k):
        raise RuntimeError("ollama down")
    async with env() as (f, t):
        c = await LLMCall(f, t, llm=down).start()
        r = await c.say("Bonjour, je voulais juste me renseigner un peu.")
        assert r["agent_response"].strip() and r["responder"]["fallback"]


@pytest.mark.asyncio
async def test_darija_core_catalogue_reply_is_localized():
    async with env() as (f, t):
        c = await LLMCall(f, t, language="fr-FR", llm=fake_llm([answer("x")])).start()
        r = await c.say("wach kayn stock dyal panneau solaire? ch7al taman?")
        assert "Voici les produits" not in r["agent_response"]


# ------------------------------------------------------------------ hybrid extraction
@pytest.mark.asyncio
async def test_semantic_extraction_merged_only_with_evidence():
    llm = fake_llm([
        answer("D'accord, c'est noté pour l'atelier. Pour quand en auriez-vous besoin ?", intent="NEED_STATEMENT",
               needs=["alimenter un petit atelier"], budget_mad=5000, timeline="UNKNOWN",
               evidence="faire tourner mon petit atelier"),
        answer("Très bien.", needs=["climatisation"], evidence="phrase inventée par le modèle"),
    ])
    async with env() as (f, t):
        c = await LLMCall(f, t, llm=llm).start()
        r1 = await c.say("Il faudrait que je puisse faire tourner mon petit atelier le soir.")
        st = await c.state()
        assert any(n["value"] == "alimenter un petit atelier" and n["source"] == "LLM" for n in st["lists"]["needs"])
        assert st["slots"]["budget"]["status"] == "UNKNOWN"           # 5000 not said: hallucinated budget refused
        await c.say("Bon, et sinon vous êtes ouverts le samedi ?")
        st = await c.state()
        assert not any(n["value"] == "climatisation" for n in st["lists"]["needs"])
        assert st["semantic"]["rejected"] == 1 and st["semantic"]["accepted"] == 1


@pytest.mark.asyncio
async def test_suspected_rejection_is_confirmed_not_assumed():
    llm = fake_llm([answer("Je comprends.", buying_signal="REJECTION", evidence="je vais passer mon tour")])
    async with env() as (f, t):
        c = await LLMCall(f, t, llm=llm).start()
        r = await c.say("Écoutez, je crois que je vais passer mon tour.")
        assert "respecte votre choix" in r["agent_response"] and not r.get("conversation_ended")
        r2 = await c.say("Oui, voilà.")
        assert r2.get("conversation_ended") is True
        st = await c.state()
        assert st["flags"]["explicit_rejection"] and not st["flags"]["opt_out"]


# ------------------------------------------------------------------ active listening
@pytest.mark.asyncio
async def test_repeat_interrupt_and_incomplete_turns():
    llm = fake_llm([answer("Bien sûr. Quel est votre besoin principal ?", evidence="")])
    async with env() as (f, t):
        c = await LLMCall(f, t, llm=llm).start()
        first = await c.say("Bonjour, je voulais juste me renseigner un peu.")
        r = await c.say("Pardon ? vous pouvez répéter ?")
        assert r["listening"] == "REPEAT" and first["agent_response"][:20] in r["agent_response"]
        r = await c.say("Attendez une seconde")
        assert r["listening"] == "INTERRUPTION"
        r = await c.say("Alors en fait je pensais à euh")
        assert r["listening"] == "INCOMPLETE"


def test_human_request_is_phrase_based():
    assert not HUMAN_REQUEST.search("pouvez-vous me conseiller ?")
    assert HUMAN_REQUEST.search("je veux parler à un conseiller")
    assert HUMAN_REQUEST.search("bghit nhder m3a chi wa7ed")
    assert not HUMAN_REQUEST.search("je suis agent immobilier")


@pytest.mark.parametrize("lang", ["fr-FR", "en-US", "ar-MA", "ary-Arab", "ary-Latn"])
def test_injection_refusal_is_spoken_in_every_language(lang):
    """A blocked prompt-injection utterance must still get a short localized spoken answer, never silence."""
    from src.backend.voice.audiosocket_bridge import injection_refusal
    text = injection_refusal(lang)
    assert text and len(text.split()) >= 4


@pytest.mark.parametrize("text,n", [("I'll take two", 2), ("bghit jouj", 2), ("نبغي قطعتين", 2), ("J'en prends 3", 3),
                                    ("le panneau 400W", 1), ("trois unités", 3)])
def test_quantity_words_are_parsed_without_reading_product_specs(text, n):
    from src.backend.sales_intel.sales_turn import parse_qty
    assert parse_qty(text, 50) == n


def test_spoken_units_select_the_named_model_not_the_first_panel():
    """Found on the genuine SIP run: ASR says '400 watts', the catalogue says '400W'."""
    from src.backend.sales_intel.dialogue_state import DialogueStateTracker
    cat = [{"id": "a", "sku": "PANEL-300", "name": "Panneau Solaire 300W", "category": "SOLAR", "price_cents": 140000},
           {"id": "b", "sku": "PANEL-400", "name": "Panneau Solaire 400W", "category": "SOLAR", "price_cents": 180000},
           {"id": "c", "sku": "INV-5K", "name": "Onduleur Hybride 5kW", "category": "INVERTER", "price_cents": 650000}]
    tr = DialogueStateTracker(cat)
    assert [p["id"] for p in tr.match_products("Je cherche le panneau solaire 400 watts.")] == ["b"]
    assert [p["id"] for p in tr.match_products("un onduleur de 5 kilowatts")] == ["c"]
    assert len(tr.match_products("j'ai 3 enfants")) == 0


@pytest.mark.parametrize("text,amount", [("mon budget est d'environ quatre mille dirhams", "4000"),
                                         ("budget deux mille cinq cents dh", "2500"), ("my budget is four thousand MAD", "4000")])
def test_spoken_budget_amounts_are_extracted(text, amount):
    """Found on the genuine SIP run: ASR returns amounts as words."""
    from src.backend.sales_intel.dialogue_state import BUDGET, number_words_to_digits
    assert BUDGET.search(number_words_to_digits(text)).group("amt").strip() == amount


def test_number_words_do_not_invent_budgets():
    from src.backend.sales_intel.dialogue_state import number_words_to_digits
    assert number_words_to_digits("j'ai trois enfants") == "j'ai trois enfants"


def test_power_ratings_are_never_quantities():
    from src.backend.sales_intel.sales_turn import parse_qty
    assert parse_qty("le panneau de 50 watts, deux unités", 100) == 2
    assert parse_qty("un onduleur 5 kilowatts", 100) == 1


def test_telephone_asr_de_unites_is_two():
    from src.backend.sales_intel.sales_turn import parse_qty
    assert parse_qty("Je le prends de unités.", 100) == 2
    assert parse_qty("Je le prends de réunité.", 100) == 2
    assert parse_qty("le prix de un panneau", 100) == 1
