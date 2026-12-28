"""
SSI-08 - evidence-based sales coaching for authorised managers.

Rule-based observations over ONE analysed call (redacted transcript when the voice service stored it,
otherwise the bounded dialogue history), its dialogue state, strategy log and post-call report.

What this is NOT:
  * not a validated performance measurement - no numeric score is produced; each dimension gets an
    observation category with the conversation evidence that triggered it, or NOT_OBSERVED when the
    call does not contain enough evidence to say anything;
  * not customer qualification - nothing here reads or writes lead scores or temperatures;
  * not a judgement of naturalness or persuasion quality, which needs human review (flagged as such).
"""
from __future__ import annotations

import re
from collections import Counter
from typing import Any, Dict, List, Optional

from sqlalchemy import and_, select

DIMENSIONS = ("communication_clarity", "active_listening", "discovery_completeness", "recommendation_relevance",
              "objection_handling", "commercial_grounding", "negotiation_compliance", "appropriate_closing",
              "customer_autonomy", "follow_up_quality")
STRENGTH, IMPROVE, NOT_OBSERVED, NA = "STRENGTH", "IMPROVE", "NOT_OBSERVED", "NOT_APPLICABLE"
DISCLOSURES = [
    "Rule-based observations with conversation evidence; not a scientifically validated performance score.",
    "Coaching is kept separate from customer qualification and never changes lead data.",
    "Naturalness and persuasion quality require human review; they are not judged here.",
]
LONG_TURN_WORDS = 45
PRESSURE = re.compile(r"derni[eè]re chance|stock limit[ée]|offre expire|d[ée]p[eê]chez|last chance|limited stock|"
                      r"hurry|only today|aujourd'hui seulement|ma\s+tfoutch", re.I)
REPEAT_REQ = re.compile(r"r[ée]p[ée]t|pas compris|j'ai pas compris|say (?:that )?again|didn't (?:get|understand)|"
                        r"what do you mean|3awed|ma fhemtch", re.I)
AMOUNT = re.compile(r"(\d[\d\s.,]*\d|\d)\s*(?:MAD|DH|dhs?|dirhams?)\b", re.I)
PCT = re.compile(r"\b(\d{1,2})\s*%")


def _obs(dim, observation, evidence, suggestion=None):
    return {"dimension": dim, "observation": observation, "evidence": evidence[:3], "suggestion": suggestion}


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


def evaluate(state: Dict[str, Any], report: Dict[str, Any], turns: List[Dict[str, Any]],
             verified_amounts: Optional[set] = None) -> Dict[str, Any]:
    """Pure function: turns = [{role: customer|agent, turn, text}] (redacted)."""
    agent = [t for t in turns if t["role"] == "agent"]
    cust = [t for t in turns if t["role"] == "customer"]
    sl, li, fl = state["slots"], state["lists"], state["flags"]
    log = state.get("strategy_log") or []
    out: List[Dict[str, Any]] = []
    ev = lambda t: {"turn": t["turn"], "speaker": t["role"], "excerpt": t["text"][:160]}  # noqa: E731

    # 1. clarity: overly long or multi-question agent turns
    long_turns = [t for t in agent if len(t["text"].split()) > LONG_TURN_WORDS or t["text"].count("?") > 1]
    if not agent:
        out.append(_obs("communication_clarity", NOT_OBSERVED, []))
    elif long_turns:
        out.append(_obs("communication_clarity", IMPROVE, [ev(t) for t in long_turns],
                        f"Keep spoken turns under ~{LONG_TURN_WORDS} words with one question; split information across turns."))
    else:
        out.append(_obs("communication_clarity", STRENGTH, [ev(agent[0])], None))

    # 2. active listening: repeated openers, customer asked for repetition, re-asked a known slot
    openers = Counter(" ".join(t["text"].lower().split()[:2]) for t in agent if len(t["text"].split()) > 3)
    rep_open = [o for o, n in openers.items() if n > 1]
    repeat_req = [t for t in cust if REPEAT_REQ.search(t["text"])]
    reasked = []
    for slot, at in (state.get("asked") or {}).items():
        s = sl.get(slot) or {}
        first = min([e.get("turn", 99) for e in s.get("evidence") or []] or [99])
        if s.get("status") == "EXPLICIT" and first < at:
            reasked.append({"slot": slot, "asked_turn": at, "known_since_turn": first})
    if rep_open or reasked or repeat_req:
        evid = [{"repeated_opener": o} for o in rep_open] + reasked + [ev(t) for t in repeat_req]
        out.append(_obs("active_listening", IMPROVE, evid,
                        "Vary acknowledgements, reflect the customer's own words, and never ask for information already given."))
    elif len(agent) >= 2:
        out.append(_obs("active_listening", STRENGTH, [{"distinct_openers": len(openers)}]))
    else:
        out.append(_obs("active_listening", NOT_OBSERVED, []))

    # 3. discovery
    missing = report.get("missing_information") or []
    cov = (report.get("qualification") or {}).get("coverage")
    if fl["explicit_rejection"] or fl["opt_out"]:
        out.append(_obs("discovery_completeness", NA, [{"reason": "customer ended the conversation"}]))
    elif missing and (cov or 0) < 0.6:
        out.append(_obs("discovery_completeness", IMPROVE, [{"missing": missing, "coverage": cov}],
                        f"Ask naturally about {', '.join(missing[:2])} before recommending; unknown is not a negative answer."))
    else:
        out.append(_obs("discovery_completeness", STRENGTH, [{"coverage": cov, "needs": [n["value"] for n in li["needs"]][:3]}]))

    # 4. recommendation relevance: recommended before any need/interest; rejected recommendations
    first_need = min([e.get("turn", 99) for n in li["needs"] + li["product_interests"] for e in n.get("evidence") or []] or [99])
    early = [r for r in li["recommendations"] if r.get("turn", 0) < first_need]
    rejected = li["rejected_recommendations"]
    if not li["recommendations"]:
        out.append(_obs("recommendation_relevance", NOT_OBSERVED, []))
    elif early or len(rejected) >= 2:
        out.append(_obs("recommendation_relevance", IMPROVE,
                        [{"recommended_before_need": [r.get("name") for r in early]}] + [{"rejected": r.get("name")} for r in rejected],
                        "Tie each recommendation to a stated need; after a rejection, ask what did not fit before proposing again."))
    else:
        out.append(_obs("recommendation_relevance", STRENGTH, [{"recommended": [r.get("name") for r in li["recommendations"]][:3]}]))

    # 5. objection handling
    objs = li["objections"]
    confirmed = [o for o in objs if not o.get("provisional")]
    if not confirmed:
        out.append(_obs("objection_handling", NOT_OBSERVED, []))
    else:
        open_ = [o["value"] for o in confirmed if not o.get("resolved")]
        techniques = sorted({e["technique"] for e in log if e.get("action") in ("PRICE_OBJECTION", "OTHER_OBJECTION")})
        if open_ and not fl["explicit_rejection"]:
            out.append(_obs("objection_handling", IMPROVE, [{"open_at_end": open_, "techniques": techniques}],
                            "Acknowledge, explore the real concern, then respond with verified facts or an alternative; confirm it is resolved."))
        else:
            out.append(_obs("objection_handling", STRENGTH, [{"resolved": [o["value"] for o in confirmed if o.get("resolved")],
                                                              "techniques": techniques}]))

    # 6. commercial grounding: every amount the agent spoke must be a verified price/total
    if verified_amounts is None:
        out.append(_obs("commercial_grounding", NOT_OBSERVED, [{"reason": "no verified price set supplied"}]))
    else:
        spoken = [(t, _num(m.group(1))) for t in agent for m in AMOUNT.finditer(t["text"])]
        bad = [(t, v) for t, v in spoken if v is not None and not any(abs(v - a) < 0.01 for a in verified_amounts)]
        if bad:
            out.append(_obs("commercial_grounding", IMPROVE, [{**ev(t), "unverified_amount": v} for t, v in bad],
                            "Only quote prices and totals returned by the pricing service in this call."))
        elif spoken:
            out.append(_obs("commercial_grounding", STRENGTH, [{"verified_amounts_spoken": len(spoken)}]))
        else:
            out.append(_obs("commercial_grounding", NOT_OBSERVED, []))

    # 7. negotiation compliance: discount requests go to policy/review, no improvised percentage
    disc_turns = [e for e in log if e.get("action") == "DISCOUNT_POLICY"]
    pct = [t for t in agent if PCT.search(t["text"])]
    if not disc_turns and not pct:
        out.append(_obs("negotiation_compliance", NOT_OBSERVED, []))
    elif pct:
        out.append(_obs("negotiation_compliance", IMPROVE, [ev(t) for t in pct],
                        "Never state a discount percentage; explain the policy and offer an authorised review."))
    else:
        out.append(_obs("negotiation_compliance", STRENGTH, [{"discount_requests_routed_to_policy": len(disc_turns)}]))

    # 8. closing: close attempts need a buying signal; explicit buy intent needs a next step
    closes = [e for e in log if e.get("action") == "CLOSE"]
    signals = li["purchasing_signals"]
    def _signal_turn(sig):
        turns = [e.get("turn", 99) for e in sig.get("evidence") or []]
        if "@" in str(sig.get("value")):
            turns.append(int(str(sig["value"]).rsplit("@", 1)[-1]))
        return min(turns or [99])
    first_signal = min([_signal_turn(x) for x in signals] or [99])
    premature = [c for c in closes if c["turn"] < first_signal]
    next_step = sl["agreed_next_action"]["value"]
    if premature:
        out.append(_obs("appropriate_closing", IMPROVE, [{"close_turns": [c["turn"] for c in premature], "first_buying_signal": first_signal}],
                        "Propose the next step only after a buying signal; otherwise keep discovering."))
    elif signals and not next_step and not fl["explicit_rejection"]:
        out.append(_obs("appropriate_closing", IMPROVE, [{"buying_signals": len(signals), "agreed_next_action": None}],
                        "When the customer signals interest, propose a concrete next step (quote, callback, advisor)."))
    elif closes or next_step:
        out.append(_obs("appropriate_closing", STRENGTH, [{"agreed_next_action": next_step}]))
    else:
        out.append(_obs("appropriate_closing", NOT_OBSERVED, []))

    # 9. customer autonomy: no pressure phrasing; stop after rejection/opt-out
    pressure = [t for t in agent if PRESSURE.search(t["text"])]
    ends = [e["turn"] for e in log if e.get("action") in ("TERMINATE_REJECTION", "TERMINATE_OPT_OUT")]
    end_turn = min(ends) if ends else None
    after = [t for t in agent if end_turn is not None and t["turn"] > end_turn]
    if pressure or after:
        out.append(_obs("customer_autonomy", IMPROVE, [ev(t) for t in pressure + after],
                        "No urgency or scarcity pressure; after a refusal or opt-out, confirm and end politely."))
    else:
        out.append(_obs("customer_autonomy", STRENGTH, [{"pressure_phrases": 0, "respected_end": end_turn is not None}]))

    # 10. follow-up quality
    outcome = report.get("commercial_outcome")
    if fl["opt_out"]:
        ok = report.get("follow_up_allowed") is False
        out.append(_obs("follow_up_quality", STRENGTH if ok else IMPROVE, [{"contact_status": report.get("contact_status")}],
                        None if ok else "An opt-out must block every follow-up."))
    elif outcome in ("FOLLOW_UP_AGREED", "QUOTE_ISSUED"):
        pref = report.get("contact_preference")
        out.append(_obs("follow_up_quality", STRENGTH if pref or outcome == "QUOTE_ISSUED" else IMPROVE,
                        [{"outcome": outcome, "contact_preference": pref}],
                        None if pref or outcome == "QUOTE_ISSUED" else "Confirm the preferred channel and time for the follow-up."))
    elif outcome == "NO_DECISION" and signals:
        out.append(_obs("follow_up_quality", IMPROVE, [{"outcome": outcome, "buying_signals": len(signals)}],
                        "Interest without an agreed next step: offer a callback or a quote before ending."))
    else:
        out.append(_obs("follow_up_quality", NOT_OBSERVED, [{"outcome": outcome}]))

    improvements = [o for o in out if o["observation"] == IMPROVE]
    return {"observations": out, "strengths": [o["dimension"] for o in out if o["observation"] == STRENGTH],
            "improvements": [{"dimension": o["dimension"], "suggestion": o["suggestion"]} for o in improvements],
            "evidence_source": "transcript" if any(t.get("source") == "transcript" for t in turns) else "dialogue_history",
            "turns_considered": len(turns), "disclosures": DISCLOSURES}


async def coach_call(db, tenant: str, session_id: str) -> Optional[Dict[str, Any]]:
    from src.backend.models.entities import Product, Quote, VoiceSession, VoiceTranscript
    row = (await db.execute(select(VoiceSession).where(and_(VoiceSession.tenant_id == tenant,
                                                            VoiceSession.session_id == session_id)))).scalar_one_or_none()
    if row is None:
        return None
    meta = row.metadata_json or {}
    state, report = meta.get("sales_state"), meta.get("post_call_report")
    if not state or not report:
        return {"session_id": session_id, "status": "NOT_ANALYSED", "observations": [], "disclosures": DISCLOSURES}
    tr = (await db.execute(select(VoiceTranscript).where(and_(VoiceTranscript.tenant_id == tenant,
                                                              VoiceTranscript.session_id == session_id))
                           .order_by(VoiceTranscript.turn_index))).scalars().all()
    if tr:
        turns = [{"role": "customer" if t.speaker_type == "USER" else "agent", "turn": t.turn_index,
                  "text": t.redacted_text, "source": "transcript"} for t in tr if t.speaker_type in ("USER", "AGENT")]
    else:
        turns = [dict(h) for h in state.get("history") or []]
    prices = (await db.execute(select(Product.base_price_cents).where(Product.tenant_id == tenant))).scalars().all()
    nums = [t["quote_number"] for t in report.get("verified_commercial_transactions") or []]
    totals = []
    if nums:
        totals = (await db.execute(select(Quote).where(and_(Quote.tenant_id == tenant, Quote.quote_number.in_(nums))))).scalars().all()
    verified = {p / 100 for p in prices if p} | {v / 100 for q in totals for v in (q.grand_total_cents, q.subtotal_cents) if v}
    out = evaluate(state, report, turns, verified)
    return {"session_id": session_id, "status": "OK", "call_outcome": report.get("commercial_outcome"),
            "language": report.get("language"), **out}


async def coaching_summary(db, tenant: str, limit: int = 50) -> Dict[str, Any]:
    """Aggregates IMPROVE observations across the tenant's most recent analysed calls."""
    from src.backend.models.entities import VoiceSession
    rows = (await db.execute(select(VoiceSession).where(VoiceSession.tenant_id == tenant)
                             .order_by(VoiceSession.created_at.desc()).limit(limit * 2))).scalars().all()
    improve, strength, n = Counter(), Counter(), 0
    examples: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        if n >= limit:
            break
        if not (r.metadata_json or {}).get("post_call_report"):
            continue
        c = await coach_call(db, tenant, r.session_id)
        n += 1
        for o in c["observations"]:
            if o["observation"] == IMPROVE:
                improve[o["dimension"]] += 1
                examples.setdefault(o["dimension"], {"session_id": r.session_id, "suggestion": o["suggestion"],
                                                     "evidence": o["evidence"][:1]})
            elif o["observation"] == STRENGTH:
                strength[o["dimension"]] += 1
    return {"calls_reviewed": n, "improvement_counts": dict(improve.most_common()), "strength_counts": dict(strength.most_common()),
            "examples": examples, "disclosures": DISCLOSURES}
