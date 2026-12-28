"""
SSI-06 (optional) - asynchronous LLM narrative summary of an analysed call.

The deterministic post-call report stays the ONLY authority (commercial outcome, quotes, qualification,
contact permission, next action). This module may add a short human-readable narrative for CRM users,
stored in a separate, clearly labelled field:

    voice_sessions.metadata_json["post_call_narrative"] =
        {"text", "method": "LLM_NARRATIVE_NON_AUTHORITATIVE", "validated", "problems", "model", ...}

Guarantees
  * runs on the gateway's BACKGROUND channel: deferred (not queued in front of callers) while an interactive
    turn holds the model, and never evicts it;
  * the model only receives redacted, structured facts from the report (no raw transcript, no phone number);
  * a narrative is discarded unless it passes deterministic validation: every amount must be a verified
    catalogue price or quote total, it must not assert an outcome the report does not contain (won/paid/
    ordered/discount granted), must not invite contact after an opt-out, and must stay short;
  * it never writes any structured field and never changes the lead, quotes or the report.
Disabled by default (`enabled=False`): it is an evaluated option, not part of the authoritative saga.
"""
from __future__ import annotations

import re
import time
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Dict, List, Optional

from sqlalchemy import and_, select

METHOD = "LLM_NARRATIVE_NON_AUTHORITATIVE"
MAX_WORDS = 90
AMOUNT = re.compile(r"(\d[\d\s .,]*\d|\d)\s*(?:MAD|DH|dhs?|dirhams?|درهم)", re.I)
UNSUPPORTED_OUTCOME = re.compile(
    r"\b(?:commande (?:pass[ée]e|confirm[ée]e)|a (?:pay[ée]|command[ée])|vente conclue|affaire conclue|gagn[ée]e?|"
    r"order (?:placed|confirmed)|has paid|paid|deal (?:won|closed)|closed[- ]won|purchased|bought)\b", re.I)
DISCOUNT_GRANTED = re.compile(r"\b(?:remise|discount|r[ée]duction)\s+(?:de\s+)?\d{1,2}\s*%|\b\d{1,2}\s*%\s+(?:de\s+)?(?:remise|discount)", re.I)
CONTACT_INVITE = re.compile(r"\b(?:rappeler|relancer|recontacter|call (?:him|her|them|back)|follow[- ]up call|re-?contact)\b", re.I)


def build_prompt(report: Dict[str, Any], language: str = "fr") -> str:
    q = report.get("qualification") or {}
    facts = {
        "outcome": report.get("commercial_outcome"), "contact_status": report.get("contact_status"),
        "follow_up_allowed": report.get("follow_up_allowed"), "needs": (report.get("customer_requirements") or [])[:3],
        "products_discussed": (report.get("products_discussed") or [])[:4], "objections": report.get("objections"),
        "agreed_next_action": report.get("agreed_next_action"),
        "quotes": [{"number": t.get("quote_number"), "total": round((t.get("grand_total_cents") or 0) / 100, 2),
                    "currency": t.get("currency"), "status": t.get("status")}
                   for t in report.get("verified_commercial_transactions") or []],
        "qualification": {"temperature": q.get("temperature"), "coverage": q.get("coverage"), "missing": q.get("missing")},
    }
    lang = "French" if language.startswith("fr") else "English"
    return ("Write a 2-3 sentence call summary for a sales CRM, in " + lang + ", from these VERIFIED FACTS only. "
            "Do not add any fact, amount, promise, discount or outcome that is not listed. If contact is not allowed, "
            "say so and suggest no contact. Plain text, no lists.\nVERIFIED FACTS: " + str(facts))


def validate(text: str, report: Dict[str, Any], verified_amounts: set) -> List[str]:
    problems: List[str] = []
    t = (text or "").strip()
    if not t:
        return ["EMPTY"]
    if len(t.split()) > MAX_WORDS:
        problems.append("TOO_LONG")
    for m in AMOUNT.finditer(t):
        v = m.group(1).replace(" ", "").replace(" ", "").replace(",", ".")
        try:
            val = float(v) if v.count(".") <= 1 else float(v.replace(".", "", v.count(".") - 1))
        except ValueError:
            continue
        if not any(abs(val - a) < 0.01 for a in verified_amounts):
            problems.append("UNVERIFIED_AMOUNT")
            break
    if UNSUPPORTED_OUTCOME.search(t):
        problems.append("UNSUPPORTED_OUTCOME")  # the report never records a paid/won order: quotes await acceptance
    if DISCOUNT_GRANTED.search(t):
        problems.append("DISCOUNT_CLAIM")
    if report.get("follow_up_allowed") is False and CONTACT_INVITE.search(t) and not re.search(r"\b(?:ne pas|no|not|aucun)\b", t, re.I):
        problems.append("CONTACT_AFTER_OPT_OUT")
    if report.get("commercial_outcome") == "DECLINED" and re.search(r"\b(?:int[ée]ress[ée]|interested)\b", t, re.I) and \
            not re.search(r"\b(?:pas|not|plus)\b", t, re.I):
        problems.append("CONTRADICTS_DECLINE")
    return problems


async def generate(db, tenant: str, session_id: str, *, enabled: bool = False,
                   llm: Optional[Callable[[str, str], Awaitable[Dict[str, Any]]]] = None) -> Dict[str, Any]:
    """Generates, validates and stores the non-authoritative narrative. Returns the stored record."""
    from src.backend.models.entities import Product, Quote, VoiceSession
    if not enabled:
        return {"status": "DISABLED"}
    row = (await db.execute(select(VoiceSession).where(and_(VoiceSession.tenant_id == tenant,
                                                            VoiceSession.session_id == session_id)))).scalar_one_or_none()
    if row is None:
        return {"status": "NOT_FOUND"}
    meta = dict(row.metadata_json or {})
    report = meta.get("post_call_report")
    if not report:
        return {"status": "NOT_ANALYSED"}
    prices = (await db.execute(select(Product.base_price_cents).where(Product.tenant_id == tenant))).scalars().all()
    nums = [t["quote_number"] for t in report.get("verified_commercial_transactions") or []]
    quotes = (await db.execute(select(Quote).where(and_(Quote.tenant_id == tenant, Quote.quote_number.in_(nums or ["-"]))))).scalars().all()
    verified = {p / 100 for p in prices if p} | {v / 100 for q in quotes for v in (q.grand_total_cents, q.subtotal_cents) if v}
    language = (report.get("language") or "fr-FR")
    t0 = time.perf_counter()
    llm = llm or _gateway_llm
    try:
        out = await llm(tenant, build_prompt(report, language))
        text, model, status = (out.get("text") or "").strip(), out.get("model"), "GENERATED"
    except Exception as exc:  # noqa: BLE001  (deferred while callers are being served, or model down)
        text, model, status = "", None, f"SKIPPED:{type(exc).__name__}"
    problems = validate(text, report, verified) if status == "GENERATED" else []
    record = {"method": METHOD, "status": status if not problems else "REJECTED", "validated": status == "GENERATED" and not problems,
              "text": text if status == "GENERATED" and not problems else None, "problems": problems, "model": model,
              "latency_ms": round((time.perf_counter() - t0) * 1000, 1), "generated_at": datetime.now(timezone.utc).isoformat(),
              "authoritative_report_version": report.get("report_version")}
    meta["post_call_narrative"] = record  # separate key: post_call_report is never modified here
    row.metadata_json = meta
    from sqlalchemy.orm.attributes import flag_modified
    flag_modified(row, "metadata_json")
    await db.flush()
    return record


async def _gateway_llm(tenant_id: str, prompt: str) -> Dict[str, Any]:
    from src.ai.model_gateway import ModelGatewayRequest, model_gateway
    res = await model_gateway.generate(ModelGatewayRequest(
        tenant_id=tenant_id, prompt=prompt, model="qwen3.5:4b", max_tokens=160, temperature=0.2, channel="background",
        allow_fallback=False, prompt_template_id="selia_post_call_narrative_v1", metadata={"component": "post_call_narrative"}))
    if res.status != "SUCCESS":
        raise RuntimeError(f"gateway status {res.status}: {res.error_message}")
    return {"text": res.content, "model": "qwen3.5:4b", "metrics": res.metrics}
