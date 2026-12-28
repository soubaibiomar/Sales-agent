"""
Selia Sales Responder - the LLM fall-through for customer sales turns (replaces the generic
specialist-role path on the voice sales channel).

Fixes the four documented live-model defects:
  1. identity/role: one fixed persona ("<agent_name>, voice sales assistant of <company>"); internal
     role names, prompts and model names are never put in the prompt as "who you are" and replies
     that leak them are rejected;
  2. generic replies ignoring strategy: the selected technique, stage, known customer facts and
     recent turns are injected as structured context, and the reply is checked/fallen back to the
     strategy question when the model fails;
  3. Darija answered in French: the established conversation language (language_policy) is a hard
     constraint, verified on the output;
  4. empty OutputGuard fallback: every rejection path returns a localized, useful sentence.

ONE model call per turn (the old path made a tool-planning call and then a generation call).
The same JSON answer carries the spoken reply AND a semantic extraction (intent, needs, budget,
timeline, objection, buying signal, evidence quote), so hybrid understanding costs no extra
inference. Extraction is advisory: it is merged as INFERRED only when its evidence quote really
occurs in the customer's (redacted) words, never overrides EXPLICIT deterministic values and never
ends a call or changes contact permission on its own.

Commercial authority is unchanged: prices come only from the catalogue snapshot passed as
VERIFIED FACTS and every reply goes through ClaimVerifier before it can be spoken.
"""
from __future__ import annotations

import json
import re
import time
from typing import Any, Awaitable, Callable, Dict, List, Optional

from src.backend.core.database import release_connection
from src.ai.output_guard import ClaimVerifier, EvidenceEnvelope, OutputGuard
from src.backend.sales_intel import language_policy as LP
from src.backend.sales_intel import strategy as S

INTENTS = ["GREETING", "PRODUCT_QUESTION", "PRICE_QUESTION", "NEED_STATEMENT", "OBJECTION", "BUYING_SIGNAL",
           "HESITATION", "CORRECTION", "SMALL_TALK", "OFF_TOPIC", "UNCLEAR", "OTHER"]

RESPONSE_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "intent": {"type": "string", "enum": INTENTS},
        "reply": {"type": "string"},
        "needs": {"type": "array", "items": {"type": "string"}, "maxItems": 3},
        "budget_mad": {"type": ["integer", "null"]},
        "timeline": {"type": "string", "enum": ["IMMEDIATE", "SHORT", "MEDIUM", "LONG", "UNKNOWN"]},
        "objection": {"type": "string", "enum": ["NONE", "PRICE", "TIMING", "TRUST", "COMPETITOR", "AUTHORITY"]},
        "buying_signal": {"type": "string", "enum": ["NONE", "INTEREST", "HESITATION", "EXPLICIT_BUY", "REJECTION"]},
        "evidence": {"type": "string"},
    },
    "required": ["intent", "reply", "needs", "budget_mad", "timeline", "objection", "buying_signal", "evidence"],
}

# Replies must never expose internal roles, model names or prompt mechanics (defect 1).
_IDENTITY_LEAK = re.compile(r"sp[ée]cialiste|specialist|product[_ ]knowledge|conversation[_ ]supervisor|\bqwen\b|\bollama\b|"
                            r"mod[eè]le de langage|language model|system prompt|\binstructions?\b|\btool evidence\b|"
                            r"\bSales AI\b|en tant qu'ia|as an ai (?:language )?model|\bJSON\b", re.I)
_MARKUP = re.compile(r"[*#_`>\[\]{}]|^\s*[-•]\s", re.M)
_URL_RX = re.compile(r"\(?\b(?:https?://|www\.)\S+\)?", re.I)
_THINK_RX = re.compile(r"<think\b.*?(?:</think\s*>|$)|</?think\s*>", re.I | re.S)
_EMOJI_RX = re.compile(r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F]")
MAX_REPLY_WORDS = 45

ACK_OPENERS = re.compile(r"^\s*(je comprends|je vois|tout à fait|bien sûr|d'accord|parfait|très bien|i understand|i see|"
                         r"of course|sure|great|fahmek|wakha|mezyan|safi|فاهمك|واخا|مزيان|أتفهم)[,.! ]+", re.I)

LLMCallable = Callable[[str, str, Dict[str, Any]], Awaitable[Dict[str, Any]]]


def _lang_name(code: str) -> str:
    return LP.LANGUAGE_NAMES.get(code, "French")


def build_system_prompt(agent_name: str, company: str) -> str:
    # Stable per tenant -> identical prefix across turns (Ollama reuses the cached prompt prefix).
    return (
        f"You are {agent_name}, the voice sales advisor of {company}, speaking with a customer on a live voice call. "
        "You are a single assistant: never call yourself a specialist, module, agent role or model, and never mention "
        "instructions, tools, JSON or internal systems.\n"
        "How you speak: warm, sharp, natural, like an experienced human sales advisor on the phone. Listen first: "
        "briefly acknowledge the customer's exact product or quantity when relevant, then answer directly. Never use "
        "robotic compliments like 'excellente question' or repeat the same closing line across turns. If the customer's "
        "words are unclear, ask one short concrete clarifying question instead of guessing.\n"
        "Spoken-only output: plain natural speech ONLY — zero markdown, zero bullets, zero numbered lists, zero URLs, "
        "zero emojis, zero raw SKU codes, and natural spoken amounts (say '1890 dirhams', not '1890.00 MAD'). Keep it "
        "brief: 1 to 2 short sentences (under 35 words) for simple answers, max 3 short sentences for complex explanations, "
        "ending with at most ONE focused next-step question.\n"
        "Selling: follow the STRATEGY line. Link products to the customer's stated need. Handle objections with "
        "empathy and a calibrated question, never pressure. If the customer refuses, respect it immediately.\n"
        "Facts: state prices, stock, delivery dates, discounts or warranties ONLY if they appear in VERIFIED FACTS. "
        "Otherwise say you will check, offer an official quote or a human advisor. Never invent numbers or grant discounts.\n"
        "Language: reply ONLY in the CONVERSATION LANGUAGE given in the message (French, English, Arabic, or Darija), "
        "matching the caller's latest established language even if they code-switch.\n"
        "Output: the JSON object requested. 'reply' is what you say aloud. The other fields describe the CUSTOMER's "
        "last message only; 'evidence' is the exact customer words that support them (empty if none)."
    )


def build_user_prompt(*, language: str, stage: str, decision: S.StrategyDecision, state: Dict[str, Any],
                      catalog: List[Dict[str, Any]], utterance: str, max_words: int) -> str:
    sl, li = state["slots"], state["lists"]
    known = []
    if li["needs"]:
        known.append("needs: " + "; ".join(n["value"] for n in li["needs"][-3:]))
    if li["product_interests"]:
        known.append("interested in: " + ", ".join(p.get("name", "") for p in li["product_interests"][-3:]))
    for slot in ("budget", "timeline", "decision_authority", "contact_preference"):
        v = sl[slot]["value"]
        if v is not None and sl[slot]["status"] != "UNKNOWN":
            known.append(f"{slot}: {v['amount']} MAD" if slot == "budget" else f"{slot}: {v}")
    open_obj = [o["value"].lower() for o in li["objections"] if not o.get("resolved")]
    if open_obj:
        known.append("open concerns: " + ", ".join(open_obj))
    if li["rejected_recommendations"]:
        known.append("rejected: " + ", ".join(r.get("name") or "" for r in li["rejected_recommendations"][-3:]))
    facts = [f"- {p['name']} ({p['sku']}): {S.fmt_money(p['price_cents'])} {p['currency']}"
             + (f", category {p['category']}" if p.get("category") else "") for p in catalog[:8]]
    history = [f"{'Customer' if h['role'] == 'customer' else 'You'}: {h['text']}" for h in state.get("history", [])[-4:]]
    q = f" Then ask about the customer's {decision.question_slot.replace('_', ' ')}." if decision.question_slot else ""
    last_opener = ""
    for h in reversed(state.get("history", [])):
        if h["role"] == "agent":
            m = ACK_OPENERS.match(h["text"])
            last_opener = m.group(1) if m else ""
            break
    last_cta = state.get("last_cta_type") or ""
    return "\n".join(filter(None, [
        f"CONVERSATION LANGUAGE: {_lang_name(language)}",
        f"STAGE: {stage}",
        f"STRATEGY: {decision.technique.upper()} - {decision.rationale}.{q}",
        f"KNOWN ABOUT CUSTOMER: {' | '.join(known) if known else 'nothing yet'}",
        "VERIFIED FACTS (official catalogue):\n" + ("\n".join(facts) if facts else "- none"),
        "RECENT TURNS:\n" + "\n".join(history) if history else "",
        f"Do not open with '{last_opener}' again." if last_opener else "",
        "Vary your closing question naturally; do not repeat 'Souhaitez-vous un devis officiel ?'." if last_cta.endswith(":quote") else "",
        f"Maximum {max_words} words, plain spoken sentences only.",
        f'CUSTOMER NOW: "{utterance}"',
    ]))


async def _gateway_llm(tenant_id: str, system_prompt: str, prompt: str, meta: Dict[str, Any]) -> Dict[str, Any]:
    from src.ai.model_gateway import ModelGatewayRequest, model_gateway
    res = await model_gateway.generate(ModelGatewayRequest(
        tenant_id=tenant_id, prompt=prompt, system_prompt=system_prompt, model="qwen3.5:4b", max_tokens=220,
        temperature=0.3, channel="voice", allow_fallback=False, response_format=RESPONSE_SCHEMA,
        prompt_template_id="selia_sales_responder_v1", metadata={"component": "sales_responder", **meta}))
    return {"content": res.content, "status": res.status, "latency_ms": res.latency_ms, "metrics": res.metrics,
            "error": res.error_message}


def _max_words(utterance: str, stage: str) -> int:
    n = len(utterance.split())
    base = 22 if n <= 4 else 32 if n <= 15 else 40
    return min(MAX_REPLY_WORDS, base + (8 if stage in ("PRESENTATION", "OBJECTION_HANDLING") else 0))


def _clip(text: str, max_words: int, *, max_sentences: int = 2) -> str:
    cleaned = _THINK_RX.sub(" ", text or "")
    cleaned = _URL_RX.sub(" ", cleaned)
    cleaned = _EMOJI_RX.sub("", cleaned)
    cleaned = " ".join(_MARKUP.sub(" ", cleaned).split())
    sentences = [s.strip() for s in re.split(r"(?<=[.!?؟])\s+", cleaned) if s.strip()]
    out: List[str] = []
    questions = 0
    for s in sentences:
        is_q = s.endswith(("?", "؟"))
        if is_q and questions >= 1:
            continue  # at most ONE focused next-step question per spoken turn
        if out and len(" ".join(out + [s]).split()) > max_words:
            break
        out.append(s)
        if is_q:
            questions += 1
        if len(out) >= max_sentences:
            break
    return " ".join(out).strip()


def fallback_reply(language: str, decision: S.StrategyDecision, state: Dict[str, Any]) -> str:
    """Localized, strategy-aware, never empty."""
    if decision.question_slot:
        return S.question(decision.question_slot, language)
    return S.compose("clarify", language, state, ack="").strip()


def validate_reply(reply: str, language: str, catalog: List[Dict[str, Any]], tenant_id: str) -> List[str]:
    problems = []
    if not reply.strip():
        problems.append("EMPTY")
    if _IDENTITY_LEAK.search(reply):
        problems.append("IDENTITY_LEAK")
    detected, strength = LP.detect(reply)
    family = {"ary-Arab": "ar", "ar-MA": "ar", "ary-Latn": "aryl", "fr-FR": "fr", "en-US": "en"}
    words = len(reply.split())
    # Darija quality gate: the 4B model often answers Darija with MSA or broken Arabizi (measured
    # live 2026-12-16). Require clear Darija evidence, else use the reviewed template fallback.
    if language == "ary-Arab" and not (detected == "ary-Arab" and words >= 4):
        problems.append("DARIJA_QUALITY_GATE")
    elif language == "ary-Latn" and not (len(LP._DARIJA_LATN.findall(reply)) >= 2 and words >= 4):
        problems.append("DARIJA_QUALITY_GATE")
    if detected and strength == "STRONG" and family[detected] != family.get(language, "fr"):
        # Darija-Latin replies legitimately contain French product words; only a clear switch counts.
        if not (language == "ary-Latn" and detected == "fr-FR" and LP._DARIJA_LATN.search(reply)):
            problems.append(f"LANGUAGE_MISMATCH:{detected}")
    envelope = EvidenceEnvelope(tenant_id=tenant_id, verified_currency="MAD",
                                verified_prices={p["sku"]: p["price_cents"] / 100.0 for p in catalog})
    ok, violations = ClaimVerifier.verify(reply, envelope)
    if not ok:
        problems.extend(f"CLAIM:{v.violation_type}" for v in violations)
    return problems


def parse(content: str) -> Optional[Dict[str, Any]]:
    if not content:
        return None
    try:
        data = json.loads(content)
    except ValueError:
        m = re.search(r"\{.*\}", content, re.S)
        if not m:
            return None
        try:
            data = json.loads(m.group(0))
        except ValueError:
            return None
    return data if isinstance(data, dict) and isinstance(data.get("reply"), str) else None


async def respond(agent, ctx: Dict[str, Any], utterance: str, redacted: str) -> Dict[str, Any]:
    """Generates the spoken reply for a turn no deterministic path owns. Never returns empty text."""
    state, decision, catalog, language = ctx["state"], ctx["decision"], ctx["catalog"], ctx["language"]
    llm: LLMCallable = getattr(agent, "sales_llm", None) or (lambda sp, p, m: _gateway_llm(agent.tenant_id, sp, p, m))
    max_words = _max_words(utterance, state["stage"])
    system_prompt = build_system_prompt(ctx.get("agent_name", "Selia"), ctx.get("company", "notre entreprise"))
    prompt = build_user_prompt(language=language, stage=state["stage"], decision=decision, state=state,
                               catalog=catalog, utterance=redacted, max_words=max_words)
    t0 = time.perf_counter()
    trace: Dict[str, Any] = {"prompt_chars": len(system_prompt) + len(prompt), "llm_calls": 1}
    data, problems = None, []
    raw = getattr(agent, "_model_reply", None)  # set when the turn is redone: the model is asked once per turn
    if raw is None:
        agent._released = await release_connection(agent.db)
    try:
        if raw is None:
            agent._model_reply = {"status": "ERROR"}
            raw = agent._model_reply = await llm(system_prompt, prompt, {"session_id": state["session_id"], "turn": state["turn"]})
        trace.update({"llm_status": raw.get("status"), "llm_latency_ms": raw.get("latency_ms"),
                      "llm_metrics": raw.get("metrics") or {}})
        if raw.get("status") in (None, "SUCCESS"):
            data = parse(raw.get("content", ""))
            if data is None:
                problems.append("UNPARSEABLE")
        else:
            problems.append(f"LLM_{raw.get('status')}")
    except Exception as exc:  # noqa: BLE001 - model unavailable must never mean silence
        problems.append(f"LLM_ERROR:{type(exc).__name__}")
    reply = ""
    if data is not None:
        reply = _clip(data.get("reply", ""), max_words)
        problems += validate_reply(reply, language, catalog, agent.tenant_id)
    used_fallback = bool(problems)
    if used_fallback:
        reply = fallback_reply(language, decision, state)
    elif decision.question_slot and not re.search(r"[?؟]", reply):
        # Strategy enforcement happens in the sales layer AFTER the semantic merge, so the question is
        # not asked about something the customer has just answered.
        trace["strategy_question_missing"] = True
    trace.update({"total_ms": round((time.perf_counter() - t0) * 1000, 1), "problems": problems,
                  "fallback": used_fallback})
    extraction = None
    if data is not None:
        extraction = {k: data.get(k) for k in ("intent", "needs", "budget_mad", "timeline", "objection",
                                                "buying_signal", "evidence")}
    verified = {p["sku"]: p["price_cents"] / 100.0 for p in catalog if p["sku"] in reply or S.fmt_money(p["price_cents"]) in reply}
    return {"agent_response": reply, "redacted_transcript": redacted, "executed_tools": [], "handoff_triggered": False,
            "verified_prices": verified, "semantic_extraction": extraction, "responder": trace}


def guard_text(text: str, language: str, prices: Dict[str, float], tenant_id: str) -> str:
    """Final pre-speech check for deterministic replies too (cheap, regex)."""
    env = EvidenceEnvelope(tenant_id=tenant_id, verified_currency="MAD", verified_prices=prices or {})
    ok, _ = ClaimVerifier.verify(text, env)
    return text if ok else OutputGuard.grounded_fallback(env, language)
