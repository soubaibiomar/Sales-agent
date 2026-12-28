"""
SSI-02/03/05 integration into CustomerVoiceAgent.

One customer turn:
  1. security gates (prompt injection) BEFORE anything is tracked
  2. deterministic dialogue-state update (redacted text only, tenant/session bound)
  3. strategy selection (rules over evidence, no extra LLM call)
  4. deterministic authoritative response for rejection / discount / objections / comparison /
     closing / follow-up, otherwise the pre-existing core paths (quotes, orders, catalogue,
     escalation, LLM supervisor with server strategy guidance)
  5. provisional qualification (SSI-05) and bounded state persistence

Measured overhead of steps 2, 3 and 5 is recorded in `sales_intelligence.overhead_ms`.
"""
from __future__ import annotations

import re
import time
from collections import OrderedDict
from typing import Any, Dict, List, Optional, Tuple

from src.backend.sales_intel import language_policy as LP
from src.backend.sales_intel import strategy as S
from src.backend.sales_intel.dialogue_state import (
    DialogueStateTracker, new_state, qualification_inputs,
)
from src.backend.sales_intel.methodology import PLAYBOOKS
from src.backend.sales_intel.qualification import ProspectQualificationEngine
from src.backend.voice.agent_texts import t as _t
from src.backend.voice.asr_repair import (
    fuzzy_match_catalog_products,
    is_garbled_or_unclear,
    repair_asr_utterance,
)
from src.backend.voice.security import (
    VoicePIIRedactor, VoicePromptInjectionGuard,
)

YES = re.compile(r"\b(oui|yes|d'accord|ok|okay|volontiers|allez-y|go ahead|wakha|iyeh|ah)\b|واخا|نعم|إيه", re.IGNORECASE)
CLARIFY_YES = re.compile(
    r"\b(oui|ouais|yes|yeah|d'accord|ok|okay|volontiers|exactement|c'est ça|voil[àa]|tout à fait|"
    r"exactly|that'?s right|correct|wakha|iyeh|ah|b dabt)\b|واخا|نعم|إيه|بالضبط",
    re.IGNORECASE,
)
CORE_OWNED = re.compile(
    r"\b(?:ORD|TRK|AMN)-|\b(?:commandes?|orders?|colis|devis|quotes?|quotation|rendez-vous|appointment|"
    r"probl[èe]mes?|support|pannes?|r[ée]clamations?|"
    r"en\s+stock|stock|disponibilit[ée]s?|disponibles?|dispo|rupture|en\s+reste|reste[- ]t[- ]il|"
    r"combien\b[^.?!]{0,60}\b(?:restent?|en\s+stock|disponibles?)|"
    r"in\s+stock|out\s+of\s+stock|availability|available|"
    r"how\s+many\b[^.?!]{0,60}\b(?:left|remaining|available|in\s+stock)|units?\s+left|"
    r"wach\s+kay[en]+|ch[7h]al\s+ba[9q]i)\b|المخزون|مخزون|متوفر(?:ة|ين)?|الستوك|ستوك|شحال\s+باقي|واش\s+كاين",
    re.IGNORECASE,
)  # word-bounded: 'panneau' != 'panne'
QTY = re.compile(r"\b([1-9]\d{0,2})\s*(?:x|unit[ée]s?|units?|pi[èe]ces?|articles?|panneaux?)?\b", re.IGNORECASE)
_QTY_WORDS = {
    # fr / en / Darija (Latin) / Darija & MSA (Arabic script) - cardinal words a caller uses for a quantity
    "un": 1, "une": 1, "deux": 2, "trois": 3, "quatre": 4, "cinq": 5, "six": 6, "sept": 7, "huit": 8, "neuf": 9, "dix": 10,
    "vingt": 20, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "twenty": 20, "a couple": 2, "wa7ed": 1, "wahed": 1, "jouj": 2, "jooj": 2, "zouj": 2, "tlata": 3, "tlate": 3, "rb3a": 4,
    "reb3a": 4, "khamsa": 5, "stta": 6, "sb3a": 7, "tmnya": 8, "tes3oud": 9, "3achra": 10, "واحد": 1, "جوج": 2, "زوج": 2,
    "اثنين": 2, "اثنان": 2, "قطعتين": 2, "تلاتة": 3, "ثلاثة": 3, "ربعة": 4, "أربعة": 4, "خمسة": 5, "عشرة": 10,
}
_QTY_WORD_RX = re.compile(r"(?<![\w])(" + "|".join(sorted(map(re.escape, _QTY_WORDS), key=len, reverse=True)) + r")(?![\w])",
                          re.IGNORECASE)


def parse_qty(text: str, max_qty: int) -> int:
    """Digits first ("2 unités", "J'en prends 3"; never the wattage in "400W"), then number words
    ("two", "deux", "jouj", "قطعتين"). Out of range or absent -> 1 (the confirmation step shows it)."""
    from src.backend.sales_intel.dialogue_state import normalize_units
    text = normalize_units(text or "")  # "50 watts" -> "50w": a power rating is never a quantity
    # Telephone-band ASR hears "deux unités" as "de unités" (ungrammatical French): read it as 2.
    # Safe because the quantity is always read back and confirmed before any quote is created.
    # Observed on genuine SIP calls: "de unités", "de réunité" (liaison: deu[z‿]unités).
    text = re.sub(r"\bde\s+(?:r[ée])?(unit[ée]s?|pi[èe]ces|panneaux|onduleurs)\b", r"2 \1", text, flags=re.IGNORECASE)
    qm = QTY.search(text)
    if qm and 0 < int(qm.group(1)) <= max_qty:
        return int(qm.group(1))
    wm = _QTY_WORD_RX.search(text)
    if wm:
        n = _QTY_WORDS[wm.group(1).lower()]
        if 0 < n <= max_qty:
            return n
    return 1
PENDING_OFFER_TTL_TURNS = 2
# Natural-communication cues (only acted on when the turn carries no sales signal).
REPEAT = re.compile(r"\b(?:pardon\s*\?|vous pouvez r[ée]p[ée]ter|r[ée]p[ée]tez|r[ée]p[ée]ter s'il|je n'ai pas (?:bien )?compris|"
                    r"can you repeat|say that again|sorry\s*\?|what did you say|3awed|3awdi)\b|عاود|عاودي|أعد من فضلك", re.IGNORECASE)
INTERRUPT = re.compile(r"^\s*(?:attendez|attends|une seconde|un instant|wait|hold on|one sec(?:ond)?|tsenna|tsnna|bla(?:ti)?)\b"
                       r"|^\s*(?:سنا|تسنا|بلاتي|انتظر)", re.IGNORECASE)
INCOMPLETE = re.compile(r"(?:\b(?:euh|heu|hmm+|um+|uh+|et|mais|parce que|because|and|but|w|walakin)|\.\.\.|…)\s*$", re.IGNORECASE)
NO = re.compile(r"\b(?:non|no|nope|la|lla|machi)\b|^لا\b|ماشي", re.IGNORECASE)

# Fallback store when no VoiceSession row exists (unit tests / direct agent use). Bounded LRU.
_MEMORY_STATES: "OrderedDict[Tuple[str, str], Dict[str, Any]]" = OrderedDict()
_MEMORY_MAX = 2000


async def _catalog(agent) -> List[Dict[str, Any]]:
    from src.backend.domains.catalog.service import CatalogService
    products = await CatalogService.list_products(agent.db, agent.tenant_id, is_active=True, limit=25)
    return [{"id": p.id, "sku": p.sku, "name": p.name, "price_cents": int(p.base_price_cents or 0),
             "currency": p.currency, "category": p.category} for p in products]


async def _load_state(agent, session_id: str) -> Tuple[Dict[str, Any], Any]:
    from sqlalchemy import and_, select
    from src.backend.models.entities import VoiceSession
    # FOR UPDATE: turns of one call are serialised, so a concurrent turn (duplicate ASR segment,
    # barge-in retry) cannot overwrite the other's dialogue state (verified on PostgreSQL; no-op on SQLite).
    row = (await agent.db.execute(select(VoiceSession).where(and_(
        VoiceSession.tenant_id == agent.tenant_id, VoiceSession.session_id == session_id))
        .with_for_update().execution_options(populate_existing=True))).scalar_one_or_none()
    stored = (row.metadata_json or {}).get("sales_state") if row is not None else _MEMORY_STATES.get((agent.tenant_id, session_id))
    if stored and stored.get("tenant_id") == agent.tenant_id and stored.get("session_id") == session_id:
        return stored, row
    return new_state(agent.tenant_id, session_id, agent.playbook_id), row


async def _save_state(agent, state: Dict[str, Any], row) -> None:
    if row is not None:
        from sqlalchemy.orm.attributes import flag_modified
        meta = dict(row.metadata_json or {})
        meta["sales_state"] = state
        row.metadata_json = meta
        flag_modified(row, "metadata_json")  # state is mutated in place: force the JSON UPDATE
        await agent.db.flush()
    else:
        key = (agent.tenant_id, state["session_id"])
        _MEMORY_STATES[key] = state
        _MEMORY_STATES.move_to_end(key)
        while len(_MEMORY_STATES) > _MEMORY_MAX:
            _MEMORY_STATES.popitem(last=False)


def _result(text: str, redacted: str, tools=None, prices=None, **extra) -> Dict[str, Any]:
    out = {"agent_response": text, "redacted_transcript": redacted, "executed_tools": tools or [],
           "handoff_triggered": False}
    if prices:
        out["verified_prices"] = prices
    out.update(extra)
    return out


def _focus_product(state, catalog, matched) -> Optional[Dict[str, Any]]:
    rejected = {r["value"] for r in state["lists"]["rejected_recommendations"]}
    by_id = {p["id"]: p for p in catalog}
    for p in matched:
        if p["id"] not in rejected:
            return p
    for coll in ("product_interests", "recommendations"):
        for item in reversed(state["lists"][coll]):
            if item["value"] in by_id and item["value"] not in rejected:
                return by_id[item["value"]]
    return None


def _match_need(catalog, need: str) -> Optional[Dict[str, Any]]:
    words = [w for w in re.split(r"\W+", need.lower()) if len(w) >= 4]
    best, score = None, 0
    for p in catalog:
        hay = f"{p['name']} {p.get('category') or ''}".lower()
        sc = sum(1 for w in words if w.rstrip("s") in hay)
        if sc > score:
            best, score = p, sc
    return best


class _TurnOvertaken(Exception):
    """Another turn of the same call was saved while this one waited for the model."""


async def process_sales_turn(agent, session_id: str, user_utterance: str, is_caller_verified: bool,
                             language: str = "fr-FR", caller_id: Optional[str] = None) -> Dict[str, Any]:
    agent._model_reply = None
    try:
        return await _sales_turn(agent, session_id, user_utterance, is_caller_verified, language, caller_id)
    except _TurnOvertaken:
        # Redone on the state the other turn left, with the reply in hand: the row stays locked, so once is enough.
        return await _sales_turn(agent, session_id, user_utterance, is_caller_verified, language, caller_id)


async def _sales_turn(agent, session_id: str, user_utterance: str, is_caller_verified: bool,
                      language: str, caller_id: Optional[str]) -> Dict[str, Any]:
    VoicePromptInjectionGuard.refuse_injection(user_utterance, "customer_voice")
    if agent.supervisor.is_human_owned(session_id):
        return await agent._process_turn_core(session_id, user_utterance, is_caller_verified, language, caller_id)

    t0 = time.perf_counter()
    redacted = VoicePIIRedactor.redact_transcript(user_utterance)
    catalog = await _catalog(agent)
    t_catalog = time.perf_counter()
    state, row = await _load_state(agent, session_id)
    loaded_turn = state["turn"]
    agent._released = False
    await _apply_tenant_playbook(agent, state)
    t_load = time.perf_counter()
    tracker = DialogueStateTracker(catalog)

    # Established conversation language (not per-utterance detection): defect 3.
    lang_decision = LP.resolve(state, redacted, hint=language)
    language = lang_decision["language"]

    # Bounded ASR phonetic repair (strictly catalog- and context-gated; zero false positives on "chez vous"/"chez nous")
    asr_res = repair_asr_utterance(user_utterance, catalog)
    routing_utterance = asr_res.repaired_text if (asr_res.repairs and not asr_res.needs_clarification) else user_utterance
    routing_redacted = VoicePIIRedactor.redact_transcript(routing_utterance)

    prev_possible_rejection = state["flags"].get("possible_rejection")
    had_offer = state.get("pending_offer")
    pending_clarify = state.get("pending_clarification")
    delta = tracker.update(state, routing_redacted, tenant_id=agent.tenant_id, session_id=session_id, language=language)
    # A rejection the model only *suspected* last turn is confirmed or cleared by the customer now.
    if prev_possible_rejection is not None and prev_possible_rejection == state["turn"] - 1:
        state["flags"]["possible_rejection"] = None
        if YES.search(redacted) and not NO.search(redacted.split(",")[0]) and not delta["changes"]:
            state["flags"]["explicit_rejection"] = True
            tracker._advance_stage(state)
            delta["changes"].append("explicit_rejection_confirmed")
    if had_offer and state["turn"] - state.get("pending_offer_turn", 0) > PENDING_OFFER_TTL_TURNS:
        state["pending_offer"] = had_offer = None
    if pending_clarify and state["turn"] - int(pending_clarify.get("turn", 0)) > 1:
        state["pending_clarification"] = pending_clarify = None
    state["_accepted_this_turn"] = bool(had_offer and YES.search(redacted) and not state["flags"]["explicit_rejection"])
    if state["slots"]["segment"]["value"] == "B2B" and state["playbook_id"].startswith("b2c") \
            and state["playbook_id"] != "customer_retention":
        state["playbook_id"] = "b2b_smb"  # inferred segment switch (tenant-configured playbook registry: PLANNED)
    cfg = getattr(agent, "_playbook_config", None) or {}
    engine = S.SalesStrategyEngine(state["playbook_id"], cfg if state.get("playbook_ref", {}).get("id") == state["playbook_id"] else None)
    pending_quote = (agent.tenant_id, session_id) in agent._PENDING_QUOTES
    decision = engine.select(state, has_pending_quote=pending_quote)
    t_select = time.perf_counter()

    matched = tracker.match_products(routing_redacted) or fuzzy_match_catalog_products(routing_redacted, catalog)
    recommended: List[Dict[str, Any]] = []
    from src.backend.voice.customer_agent import HUMAN_REQUEST  # lazy: customer_agent imports this module
    human_request = bool(HUMAN_REQUEST.search(routing_utterance.lower()))
    if human_request:
        # Mandatory safeguard (human_transfer_on_request): the request pre-empts any sales strategy, and the
        # request itself is not a customer need ("bghit nhder m3a ..." must not become a product need).
        state["lists"]["needs"] = [n for n in state["lists"]["needs"]
                                   if not any(e.get("turn") == state["turn"] for e in n.get("evidence") or [])]
        decision = S.StrategyDecision(technique="human_transfer", action=S.DEFER, stage=state["stage"],
                                      rationale="customer asked for a human", guidance="")

    result = None
    unclear_handled = False
    # 3a. Confirmation or decline of a pending targeted ASR clarification
    if pending_clarify is not None and not human_request:
        state["pending_clarification"] = None
        if CLARIFY_YES.search(redacted) and not NO.search(redacted.split(",")[0]):
            if pending_clarify.get("intent") == "QUOTE" and pending_clarify.get("sku"):
                qty = int(pending_clarify.get("quantity") or 1)
                result = await agent._process_turn_core(
                    session_id, f"devis {qty} unités {pending_clarify['sku']}", is_caller_verified, language, caller_id
                )
                result["redacted_transcript"] = redacted
                result["asr_clarification_confirmed"] = True
        elif NO.search(redacted) and not delta["changes"] and not CORE_OWNED.search(routing_utterance):
            result = _result(_t("asr_clarify_declined", language), redacted, asr_clarification_declined=True)

    # 3b. Fuzzy commercial ASR slip -> ask ONE targeted clarifying question rather than generic discovery
    if result is None and asr_res.needs_clarification and not human_request and not pending_quote:
        repaired_for_match = VoicePIIRedactor.redact_transcript(asr_res.repaired_text)
        clarify_matched = tracker.match_products(repaired_for_match) or fuzzy_match_catalog_products(repaired_for_match, catalog)
        target = _focus_product(state, catalog, clarify_matched)
        max_qty = int(((engine.config.get("closing") or {}).get("max_quote_quantity")) or 100)
        has_explicit_qty = bool(QTY.search(repaired_for_match) or _QTY_WORD_RX.search(repaired_for_match))
        qty = parse_qty(repaired_for_match, max_qty) if has_explicit_qty else 1
        state["pending_clarification"] = {
            "intent": asr_res.inferred_intent or "QUOTE",
            "product_id": target["id"] if target else None,
            "sku": target["sku"] if target else None,
            "product_name": target["name"] if target else None,
            "quantity": qty,
            "turn": state["turn"],
        }
        if target:
            tracker._add(
                state,
                "product_interests",
                {"value": target["id"], "name": target["name"], "status": "INFERRED", "evidence": [{"turn": state["turn"], "excerpt": redacted[:120]}]},
            )
            lg = S._lang(language)
            if has_explicit_qty and qty > 1:
                qty_part = (
                    f"{qty} units of " if lg == "en"
                    else f"{qty} وحدة من " if lg in ("ar", "ary")
                    else f"{qty} unités de "
                )
            else:
                qty_part = ""
            clarify_text = _t("asr_clarify_quote", language, qty_part=qty_part, name=target["name"])
        else:
            clarify_text = _t("asr_clarify_quote_generic", language)
        result = _result(
            clarify_text,
            redacted,
            asr_repair={"repairs": asr_res.repairs, "clarification_requested": True, "inferred_intent": asr_res.inferred_intent},
        )

    if result is None and not human_request:
        result = _listening(state, redacted, delta, language, decision)
    if result is None and not human_request:
        result = await _apply(agent, decision, state, session_id, routing_utterance, redacted, is_caller_verified,
                              language, caller_id, catalog, matched, recommended, engine)

    # 3c. Pre-LLM garbled/unintelligible turn handling (progressive clarification -> empathetic advisor offer)
    # Safe even when a pending quote exists because yes/no confirmations are never classified as garbled.
    if (
        result is None
        and not human_request
        and not delta["changes"]
        and not matched
        and not asr_res.repairs
        and not CORE_OWNED.search(routing_utterance)
        and is_garbled_or_unclear(redacted)
    ):
        result = _handle_unclear_turn(state, catalog, language, redacted)
        unclear_handled = True

    t_apply0 = time.perf_counter()
    semantic_changes: List[str] = []
    if result is None:
        agent._turn_guidance = decision.guidance
        agent._sales_ctx = {"state": state, "decision": decision, "catalog": catalog, "language": language,
                            **(await _identity(agent))}
        try:
            result = await agent._process_turn_core(session_id, routing_utterance, is_caller_verified, language, caller_id)
        finally:
            agent._turn_guidance = ""
            agent._sales_ctx = None
        if routing_utterance != user_utterance:
            result["redacted_transcript"] = redacted
            result.setdefault("asr_repair", {"repairs": asr_res.repairs, "repaired_text": routing_utterance})
        if agent._released and row is not None:
            # The row lock ended while the model wrote the reply: take it again and check nobody saved a turn.
            latest, row = await _load_state(agent, session_id)
            if latest["turn"] != loaded_turn:
                raise _TurnOvertaken()
        if decision.question_slot:
            state["asked"][decision.question_slot] = state["turn"]
        if result.get("semantic_extraction") is not None:
            if result["semantic_extraction"].get("intent") == "UNCLEAR" and not delta["changes"] and not matched:
                unclear_res = _handle_unclear_turn(state, catalog, language, redacted)
                result["agent_response"] = unclear_res["agent_response"]
                for k in ("unclear_turn", "clarification_requested", "escalation_offered", "preserved_context"):
                    if k in unclear_res:
                        result[k] = unclear_res[k]
                unclear_handled = True
            else:
                semantic_changes = tracker.merge_semantic(state, result["semantic_extraction"], redacted)
                slot = decision.question_slot
                if (result.get("responder") or {}).get("strategy_question_missing") and slot:
                    known = bool(state["lists"]["needs"]) if slot == "needs" else state["slots"][slot]["status"] != "UNKNOWN"
                    if not known:
                        result["agent_response"] = f"{result['agent_response']} {S.question(slot, language)}"
                        result["responder"]["strategy_question_appended"] = True
                if "semantic:possible_rejection" in semantic_changes:
                    # Never assume a refusal from a model reading: ask, and honour the answer next turn.
                    result["agent_response"] = S.compose("possible_rejection_check", language, state)
    if not unclear_handled:
        state["consecutive_unclear_turns"] = 0
    if not (result.get("agent_response") or "").strip():
        result["agent_response"] = S.compose("clarify", language, state)  # never an empty spoken turn
    t_core = time.perf_counter()

    tracker.record_agent_turn(state, result, technique=decision.technique, action=decision.action, recommended=recommended)
    state.pop("_accepted_this_turn", None)
    t_q0 = time.perf_counter()
    qual = provisional_qualification(state, catalog, engine)
    t_q1 = time.perf_counter()
    await _save_state(agent, state, row)
    t_end = time.perf_counter()
    result["sales_intelligence"] = {
        "stage": state["stage"], "playbook_id": state["playbook_id"], "strategy": decision.as_dict(),
        "state_changes": delta["changes"] + semantic_changes, "correction": delta["correction"], "qualification": qual,
        "language": lang_decision,
        "overhead_ms": {  # SSI layer cost only; core/LLM time excluded
            "catalog_snapshot": round((t_catalog - t0) * 1000, 2), "state_load": round((t_load - t_catalog) * 1000, 2),
            "track_and_select": round((t_select - t_load) * 1000, 2), "qualification": round((t_q1 - t_q0) * 1000, 2),
            "state_save": round((t_end - t_q1) * 1000, 2),
            "deterministic_response": round((t_apply0 - t_select) * 1000, 2) if decision.action not in (S.DEFER, S.DEFERRED_WITH_QUESTION) else 0.0,
            "core_ms": round((t_core - t_apply0) * 1000, 2)},
    }
    return result


def provisional_qualification(state: Dict[str, Any], catalog: List[Dict[str, Any]],
                              engine: Optional[S.SalesStrategyEngine] = None) -> Dict[str, Any]:
    from src.backend.sales_intel.qualification import QualificationConfig
    pb = engine.playbook if engine is not None else PLAYBOOKS[state["playbook_id"]]
    cfg = engine.config if engine is not None else {}
    signals, ctx = qualification_inputs(state, {p["id"]: p["price_cents"] for p in catalog})
    signals = {k: v for k, v in signals.items() if k in pb.weights}
    quote_signals = [s for s in state["lists"]["purchasing_signals"] if s.get("kind") == "QUOTE_CONFIRMED"]
    qcfg = QualificationConfig(hot_threshold=cfg.get("hot_threshold", 70.0), warm_threshold=cfg.get("warm_threshold", 45.0),
                               min_coverage=cfg.get("min_coverage", 0.5), weights=dict(pb.weights))
    res = ProspectQualificationEngine(qcfg).qualify(
        pb.id, signals, explicit_rejection=ctx["explicit_rejection"], contact_permission=ctx["contact_permission"],
        crm_lifecycle="OPPORTUNITY" if quote_signals else "LEAD",
        confirmed_outcome="QUOTE_ISSUED" if quote_signals else None)
    return {"temperature": res.temperature, "score": res.score, "coverage": res.coverage, "confidence": res.confidence,
            "purchasing_intent": res.purchasing_intent, "qualification_status": res.qualification_status,
            "crm_lifecycle": res.crm_lifecycle, "contact_permission": res.contact_permission,
            "commercial_outcome": res.commercial_outcome, "follow_up_allowed": res.follow_up_allowed,
            "missing": res.missing, "explanation": res.explanation,
            "contributions": res.contributions, "playbook": f"{res.playbook_id}@v{res.playbook_version}",
            "model_note": res.model_note, "provisional": True}


async def _apply(agent, d: S.StrategyDecision, state, session_id, utterance, redacted, verified, language, caller_id,
                 catalog, matched, recommended, engine: Optional[S.SalesStrategyEngine] = None) -> Optional[Dict[str, Any]]:
    a = d.action
    engine = engine or S.SalesStrategyEngine(state["playbook_id"])
    closing = (engine.config.get("closing") or {})
    max_qty = int(closing.get("max_quote_quantity") or 100)
    if a == S.TERMINATE_OPT_OUT:
        return _result(S.compose(S.TERMINATE_OPT_OUT, language), redacted, conversation_ended=True, contact_opt_out=True)
    if a == S.TERMINATE_REJECTION:
        return _result(S.compose(S.TERMINATE_REJECTION, language), redacted, conversation_ended=True)
    if a == S.ACCEPT_PENDING_OFFER:
        offer = state.pop("pending_offer", None)
        if offer == "HUMAN_TRANSFER":
            focus = _focus_product(state, catalog, matched)
            agent.supervisor.set_human_takeover(session_id, "human_operator_queue")
            details = {
                "reason": "Customer accepted proactive advisor transfer after unclear turns",
                "department": "CUSTOMER_SUPPORT",
                "priority": "HIGH",
            }
            if focus:
                details["product_context"] = {"product_id": focus["id"], "sku": focus["sku"], "name": focus["name"]}
            return {
                "agent_response": _t("handoff", language),
                "redacted_transcript": redacted,
                "executed_tools": [],
                "handoff_triggered": True,
                "handoff_details": details,
            }
        ev = {"turn": state["turn"], "excerpt": redacted[:120]}
        tr = DialogueStateTracker()
        tr._set(state, "agreed_next_action", offer, "EXPLICIT", ev, True)
        tr._set(state, "contact_permission", "GRANTED", "EXPLICIT", ev, True)
        return _result(S.compose("offer_accepted", language), redacted)
    if a == S.DISCOUNT_POLICY:
        return await _discount(agent, state, redacted, language, catalog, matched, engine)
    if a == S.PRICE_OBJECTION:
        focus = _focus_product(state, catalog, matched)
        if focus and engine.permits("RECOMMEND_ALTERNATIVE") and len([o for o in state["lists"]["objections"] if o["value"] == "PRICE"]) >= 1:
            rejected = {r["value"] for r in state["lists"]["rejected_recommendations"]}
            cheaper = sorted([p for p in catalog if p["id"] != focus["id"] and p["id"] not in rejected
                              and p.get("category") == focus.get("category") and 0 < p["price_cents"] < focus["price_cents"]],
                             key=lambda p: -p["price_cents"])
            if cheaper:
                alt = cheaper[0]
                recommended.append(alt)
                return _result(S.compose("price_alternative", language, state, alt=alt["name"],
                                         price=S.fmt_money(alt["price_cents"]), cur=alt["currency"]), redacted,
                               tools=[{"tool_name": "list_catalog_products", "success": True,
                                       "arguments": {"category": focus.get("category")}, "output_preview": "same-category alternatives"}],
                               prices={alt["sku"]: alt["price_cents"] / 100.0})
        return _result(S.compose("price_explore", language, state), redacted)
    if a == S.OTHER_OBJECTION:
        kind = [o for o in state["lists"]["objections"] if not o.get("resolved") and not o.get("provisional")][-1]["value"]
        if kind in ("TIMING", "TRUST"):
            state["pending_offer"], state["pending_offer_turn"] = ("CALLBACK" if kind == "TIMING" else "ADVISOR_CALLBACK"), state["turn"]
        return _result(S.compose(f"obj_{kind}", language, state), redacted)
    if a == S.RESOLVE_UNCERTAINTY:
        focus = _focus_product(state, catalog, matched)
        if focus is None and state["lists"]["needs"]:
            focus = _match_need(catalog, state["lists"]["needs"][-1]["value"])
        if focus and closing.get("offer_no_obligation_quote_on_indecision", True) and engine.permits("PREPARE_QUOTE"):
            recommended.append(focus)
            return _result(S.compose("jolt_reco", language, state, name=focus["name"], price=S.fmt_money(focus["price_cents"]),
                                     cur=focus["currency"]), redacted, prices={focus["sku"]: focus["price_cents"] / 100.0})
        return _result(S.compose("jolt_ask", language, state), redacted)
    if a == S.COMPARE and not CORE_OWNED.search(utterance):
        items = "; ".join(f"{p['name']} : {S.fmt_money(p['price_cents'])} {p['currency']}" for p in matched[:3])
        recommended.extend(matched[:3])
        return _result(S.compose("compare", language, items=items), redacted,
                       prices={p["sku"]: p["price_cents"] / 100.0 for p in matched[:3]})
    if a == S.CLOSE and not re.search(r"\b(ORD-|TRK-|AMN-)", utterance, re.IGNORECASE):
        if not engine.permits("PREPARE_QUOTE") or closing.get("allow_voice_quote") is False:
            state["pending_offer"], state["pending_offer_turn"] = "ADVISOR_CALLBACK", state["turn"]
            return _result(S.compose("close_via_advisor", language), redacted)
        focus = _focus_product(state, catalog, matched)
        if focus is None:
            return _result(S.compose("close_ask_product", language), redacted)
        qty = parse_qty(redacted, max_qty)
        # Reuse the authoritative PricingService -> explicit confirmation -> QuotationService path.
        res = await agent._process_turn_core(session_id, f"devis {qty} unités {focus['sku']}", verified, language, caller_id)
        res["redacted_transcript"] = redacted
        return res
    if a == S.CONFIRM_FOLLOW_UP:
        nxt = state["slots"]["agreed_next_action"]["value"]
        if nxt == "SEND_QUOTE":
            focus = _focus_product(state, catalog, matched)
            if focus:
                res = await agent._process_turn_core(session_id, f"devis 1 unités {focus['sku']}", verified, language, caller_id)
                res["redacted_transcript"] = redacted
                return res
            return _result(S.compose("follow_up_SEND_QUOTE", language), redacted)
        pref = state["slots"]["contact_preference"]["value"]
        lg = S._lang(language)
        return _result(S.compose("follow_up_CALLBACK", language, pref=S.PREF.get(pref, {}).get(lg, "") if pref else ""), redacted)
    if a == S.RECOMMEND and not CORE_OWNED.search(utterance):
        needs = [n for n in state["lists"]["needs"] if n["evidence"][-1]["turn"] == state["turn"]]
        focus = _focus_product(state, catalog, matched) or (_match_need(catalog, needs[-1]["value"]) if needs else None)
        if focus is None:
            return None  # let the catalogue / LLM path answer; no invented recommendation
        recommended.append(focus)
        prices = {focus["sku"]: focus["price_cents"] / 100.0}
        up = sorted([p for p in catalog if p["id"] != focus["id"] and p.get("category") and p.get("category") == focus.get("category")
                     and p["price_cents"] > focus["price_cents"]], key=lambda p: p["price_cents"])
        upsell = ""
        if up and engine.permits("UPSELL_SAME_CATEGORY"):
            upsell = S.T["upsell"].get(S._lang(language), S.T["upsell"]["fr"]).format(
                name=up[0]["name"], price=S.fmt_money(up[0]["price_cents"]), cur=up[0]["currency"])
            prices[up[0]["sku"]] = up[0]["price_cents"] / 100.0
        need_txt = needs[-1]["value"] if needs else focus["name"]
        return _result(S.compose("recommend", language, need=need_txt, name=focus["name"],
                                 price=S.fmt_money(focus["price_cents"]), cur=focus["currency"], upsell=upsell),
                       redacted, prices=prices,
                       tools=[{"tool_name": "list_catalog_products", "success": True, "arguments": {"need": need_txt},
                               "output_preview": f"recommended {focus['sku']}"}])
    return None


async def _discount(agent, state, redacted, language, catalog, matched, engine=None) -> Dict[str, Any]:
    focus = _focus_product(state, catalog, matched)
    review_ok = engine is None or engine.permits("DISCOUNT_REVIEW_REQUEST")
    if review_ok:
        state["pending_offer"], state["pending_offer_turn"] = "DISCOUNT_REVIEW", state["turn"]
    if focus is None:
        return _result(S.compose("discount_none" if review_ok else "discount_no_review", language), redacted,
                       discount_authorized=False)
    from src.backend.domains.pricing.service import PricingService
    qty = parse_qty(redacted, 100)
    pricing = await PricingService.calculate_quote_pricing(
        session=agent.db, tenant_id=agent.tenant_id, item_requests=[{"product_id": focus["id"], "quantity": qty}],
        currency=focus["currency"], payment_terms="NET_30")
    disc = int(pricing.get("discount_total_cents") or 0)
    tool = {"tool_name": "calculate_quote_pricing", "arguments": {"product_id": focus["id"], "quantity": qty}, "success": True,
            "output_preview": f"policy discount {disc} cents"}
    if disc > 0:
        total = int(pricing["grand_total_cents"])
        return _result(S.compose("discount_tiered", language, qty=qty, name=focus["name"], disc=S.fmt_money(disc),
                                 cur=focus["currency"], total=S.fmt_money(total)), redacted, tools=[tool],
                       prices={focus["sku"]: total / 100.0}, discount_authorized="POLICY_ONLY")
    return _result(S.compose("discount_none" if review_ok else "discount_no_review", language), redacted, tools=[tool],
                   discount_authorized=False)


def _handle_unclear_turn(state: Dict[str, Any], catalog: List[Dict[str, Any]], language: str, redacted: str) -> Dict[str, Any]:
    """
    Progressive repair & empathetic escalation for consecutive unclear turns:
      - Turn 1: one concrete clarifying question referencing the active product context if present.
      - Turn 2+: brief apology + proactive offer to transfer to a human advisor, preserving product context.
    """
    count = int(state.get("consecutive_unclear_turns", 0)) + 1
    state["consecutive_unclear_turns"] = count
    focus = _focus_product(state, catalog, [])
    if count == 1:
        text = _t("unclear_turn_1_context", language, name=focus["name"]) if focus else _t("unclear_turn_1", language)
        return _result(text, redacted, unclear_turn=1, clarification_requested=True)
    state["pending_offer"] = "HUMAN_TRANSFER"
    state["pending_offer_turn"] = state["turn"]
    ctx_part = _t("unclear_ctx_suffix", language, name=focus["name"]) if focus else ""
    text = _t("unclear_escalate_offer", language, ctx_part=ctx_part)
    preserved = {"product_id": focus["id"], "sku": focus["sku"], "name": focus["name"]} if focus else {}
    return _result(
        text,
        redacted,
        unclear_turn=count,
        escalation_offered=True,
        preserved_context=preserved,
    )


def _listening(state, redacted: str, delta, language: str, decision: S.StrategyDecision) -> Optional[Dict[str, Any]]:
    """Active-listening micro-behaviours for turns that carry no sales signal: repeat requests,
    interruptions and unfinished sentences get a short natural reply instead of a sales script."""
    if delta["changes"] or decision.action in (S.TERMINATE_OPT_OUT, S.TERMINATE_REJECTION, S.ACCEPT_PENDING_OFFER):
        return None
    words = len(redacted.split())
    if REPEAT.search(redacted) and words <= 8:
        last = next((h["text"] for h in reversed(state.get("history", [])) if h["role"] == "agent"), None)
        if last:
            return _result(S.T["repeat_prefix"][S._lang(language)] + last, redacted, listening="REPEAT")
    if INTERRUPT.search(redacted) and words <= 5:
        return _result(S.compose("listening", language), redacted, listening="INTERRUPTION")
    if INCOMPLETE.search(redacted.strip()) and words <= 12 and not is_garbled_or_unclear(redacted):
        return _result(S.compose("incomplete", language), redacted, listening="INCOMPLETE")
    return None


_IDENTITY_CACHE: "OrderedDict[str, Dict[str, str]]" = OrderedDict()


async def _identity(agent) -> Dict[str, str]:
    """Agent persona + company name for the responder (tenant-scoped, cached)."""
    cfg = getattr(agent, "_playbook_config", None) or {}
    cached = _IDENTITY_CACHE.get(agent.tenant_id)
    if cached is None:
        from sqlalchemy import select
        from src.backend.models.entities import Tenant
        name = (await agent.db.execute(select(Tenant.name).where(Tenant.id == agent.tenant_id))).scalar_one_or_none()
        cached = {"company": name or "notre entreprise"}
        _IDENTITY_CACHE[agent.tenant_id] = cached
        while len(_IDENTITY_CACHE) > 500:
            _IDENTITY_CACHE.popitem(last=False)
    return {"agent_name": cfg.get("persona_name") or "Selia", "company": cached["company"]}


async def _apply_tenant_playbook(agent, state: Dict[str, Any]) -> None:
    """Resolves the tenant's active persisted playbook (SSI-04); falls back to the code defaults."""
    try:
        from src.backend.sales_intel.playbook_store import resolve_active_playbook
    except ImportError:  # pragma: no cover
        return
    resolved = await resolve_active_playbook(agent.db, agent.tenant_id, state.get("playbook_id") or agent.playbook_id)
    if resolved is not None:
        agent._playbook_config = resolved["config"]
        state["playbook_ref"] = {"id": resolved["playbook_id"], "version": resolved["version"], "source": resolved["source"]}
