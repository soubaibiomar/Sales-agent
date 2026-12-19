"""
SSI-07 - Best Next Action (BNA) recommendation engine.

Deterministic, explainable rules over AUTHORITATIVE records: the lead (CRM), its post-call reports
(dialogue evidence), activities, quotes re-read from the quotes table, the live catalogue, and,
optionally, the commercial MLOps service (lead scoring / churn).

Principles
  * A recommendation is never an executed action (`status: RECOMMENDED`, `executed: False`).
    Execution is a separate, authorised, audited call (`accept_recommendation`), and only for
    low-risk CRM actions; commercial actions (quote, discount, opportunity stage) stay in their
    domain services and approval flows.
  * Every recommendation carries an explanation and the evidence it is derived from.
  * Contact permission and customer preferences are hard constraints, not score inputs.
  * MLOps scores are attached as SECONDARY, labelled signals that never decide on their own whether an action is
    recommended. The label follows the signal's real backing source (C12 `provenance`): `tenant_historical` only for
    a promoted model trained on this tenant's own outcomes, `synthetic_bootstrap` for the synthetic champions,
    `heuristic` for transparent rule points; a signal without provenance is treated as synthetic.
  * Priority is an ordinal rule rank (1 = most urgent), not a probability.
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import and_, select

ACTIONS = ("SCHEDULE_FOLLOW_UP", "PREPARE_QUOTE", "REQUEST_MISSING_INFORMATION", "RECOMMEND_ALTERNATIVE",
           "ESCALATE_DISCOUNT_REVIEW", "TRANSFER_TO_HUMAN", "UPDATE_OPPORTUNITY", "NO_ACTION")
EXECUTABLE = {"SCHEDULE_FOLLOW_UP", "REQUEST_MISSING_INFORMATION"}  # low-risk CRM tasks a user may accept here
AUTHORIZATION = {
    "SCHEDULE_FOLLOW_UP": "crm:write", "REQUEST_MISSING_INFORMATION": "crm:write", "PREPARE_QUOTE": "quotes:create",
    "RECOMMEND_ALTERNATIVE": "crm:write", "ESCALATE_DISCOUNT_REVIEW": "quotes:discount_override",
    "TRANSFER_TO_HUMAN": "conversations:handoff", "UPDATE_OPPORTUNITY": "crm:write", "NO_ACTION": None,
}
OPEN_QUOTE = ("DRAFT", "PRICED", "PENDING_APPROVAL", "APPROVED", "ISSUED", "SENT")
SYNTHETIC_NOTE = ("Predictive score from the commercial MLOps champion trained on SYNTHETIC data; not calibrated on "
                  "this tenant's outcomes and not a conversion probability. Secondary signal only.")
TENANT_HISTORICAL_NOTE = ("Predictive score from this tenant's promoted model, trained on its own historical outcomes and "
                          "evaluated on a temporal hold-out; advisory, its impact on real conversion after deployment is "
                          "not measured. Secondary signal only.")
HEURISTIC_NOTE = ("Transparent heuristic score (rule points 0-100, not a probability): no tenant-trained model is "
                  "promoted. Secondary signal only.")
PROVENANCE_NOTES = {"tenant_historical": TENANT_HISTORICAL_NOTE, "synthetic_bootstrap": SYNTHETIC_NOTE,
                    "heuristic": HEURISTIC_NOTE}
ENGINE_VERSION = "bna-1.1.0"


def provenance_of(signal: Optional[Dict[str, Any]]) -> str:
    prov = (signal or {}).get("provenance")
    return prov if prov in PROVENANCE_NOTES else "synthetic_bootstrap"


def note_for(signal: Optional[Dict[str, Any]]) -> str:
    return PROVENANCE_NOTES[provenance_of(signal)]


def _utc() -> datetime:
    return datetime.now(timezone.utc)


def _aware(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _rec(action: str, priority: int, explanation: str, evidence: List[Dict[str, Any]], *,
         consent: bool = False, details: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    return {"id": f"bna_{uuid.uuid4().hex[:12]}", "action": action, "priority": priority, "explanation": explanation,
            "evidence": evidence, "requires_permission": AUTHORIZATION[action], "requires_customer_consent": consent,
            "executable_here": action in EXECUTABLE, "status": "RECOMMENDED", "executed": False, "details": details or {}}


async def gather_context(db, tenant_id: str, lead_id: str) -> Optional[Dict[str, Any]]:
    from src.backend.domains.catalog.service import CatalogService
    from src.backend.models.entities import Activity, Lead, Opportunity, Quote, VoiceSession
    lead = (await db.execute(select(Lead).where(and_(Lead.tenant_id == tenant_id, Lead.id == lead_id)))).scalar_one_or_none()
    if lead is None:
        return None
    meta = json.loads(lead.metadata_json or "{}")
    calls = meta.get("voice_calls") or []
    reports = []
    if calls:
        rows = (await db.execute(select(VoiceSession).where(and_(VoiceSession.tenant_id == tenant_id,
                                                                 VoiceSession.session_id.in_(calls))))).scalars().all()
        for r in rows:
            rep = (r.metadata_json or {}).get("post_call_report")
            if rep:
                reports.append({"session_id": r.session_id, "ended_at": _aware(r.ended_at), **rep})
    reports.sort(key=lambda x: x.get("generated_at") or "")
    acts = (await db.execute(select(Activity).where(and_(Activity.tenant_id == tenant_id, Activity.lead_id == lead_id))))\
        .scalars().all()
    quote_numbers = {t["quote_number"] for rep in reports for t in rep.get("verified_commercial_transactions") or []}
    quotes = []
    if quote_numbers:
        quotes = (await db.execute(select(Quote).where(and_(Quote.tenant_id == tenant_id,
                                                            Quote.quote_number.in_(quote_numbers))))).scalars().all()
    opps = (await db.execute(select(Opportunity).where(and_(Opportunity.tenant_id == tenant_id,
                                                            Opportunity.lead_id == lead_id)))).scalars().all()
    products = await CatalogService.list_products(db, tenant_id, is_active=True, limit=50)
    catalog = {p.id: {"id": p.id, "sku": p.sku, "name": p.name, "category": p.category,
                      "price_cents": int(p.base_price_cents or 0), "currency": p.currency} for p in products}
    return {"lead": lead, "meta": meta, "reports": reports, "activities": acts, "quotes": quotes,
            "opportunities": opps, "catalog": catalog}


def recommend(ctx: Dict[str, Any], predictions: Optional[Dict[str, Any]] = None, now: Optional[datetime] = None) -> Dict[str, Any]:
    """Pure rule evaluation over gathered context (unit-testable without a database)."""
    now = now or _utc()
    lead, meta, reports = ctx["lead"], ctx["meta"], ctx["reports"]
    last = reports[-1] if reports else None
    q = (last or {}).get("qualification") or meta.get("conversation_qualification") or {}
    recs: List[Dict[str, Any]] = []
    blocked: List[Dict[str, str]] = []
    dnc = bool(meta.get("do_not_contact")) or any(r.get("contact_status") == "OPTED_OUT" for r in reports[-1:])
    declined = bool(last and last.get("commercial_outcome") == "DECLINED")
    ev_call = (lambda r: {"source": "post_call_report", "session_id": r["session_id"], "generated_at": r.get("generated_at")})
    open_tasks = [a for a in ctx["activities"] if a.completed_at is None]
    overdue = [a for a in open_tasks if a.due_date and _aware(a.due_date) < now]

    if last is None:
        recs.append(_rec("REQUEST_MISSING_INFORMATION", 3, "No analysed conversation yet: qualification evidence is missing.",
                         [{"source": "crm_lead", "lead_status": lead.status}],
                         details={"missing": ["needs", "budget", "timeline"]}) if not dnc else
                    _rec("NO_ACTION", 9, "No conversation and contact not permitted.", [{"source": "crm_lead", "do_not_contact": True}]))
        return _finish(lead, recs, blocked, predictions, now)

    if declined:
        recs.append(_rec("NO_ACTION", 9, "The customer explicitly declined; respect the decision and do not pursue.",
                         [ev_call(last), {"commercial_outcome": "DECLINED"}]))
        return _finish(lead, recs, blocked, predictions, now)

    def follow_up_allowed(action: str, why: str) -> bool:
        if dnc:
            blocked.append({"action": action, "reason": f"contact permission withdrawn (opt-out); {why} not allowed"})
            return False
        return True

    # 1. quotes awaiting the customer's decision (authoritative status, not the report)
    for qt in ctx["quotes"]:
        if qt.status in OPEN_QUOTE and _aware(qt.valid_until) and _aware(qt.valid_until) > now:
            days_left = (_aware(qt.valid_until) - now).days
            if follow_up_allowed("SCHEDULE_FOLLOW_UP", "quote follow-up"):
                recs.append(_rec("SCHEDULE_FOLLOW_UP", 1 if days_left <= 7 else 2,
                                 f"Quote {qt.quote_number} ({qt.grand_total_cents / 100:.2f} {qt.currency}) awaits a decision; "
                                 f"it expires in {days_left} day(s).",
                                 [{"source": "quotes", "quote_number": qt.quote_number, "status": qt.status,
                                   "valid_until": _aware(qt.valid_until).isoformat()}],
                                 details={"reason": "QUOTE_DECISION", "quote_number": qt.quote_number,
                                          "channel": last.get("contact_preference")}))
    has_open_quote = any(qt.status in OPEN_QUOTE for qt in ctx["quotes"])

    # 2. a next action the customer explicitly agreed to
    agreed = last.get("agreed_next_action")
    agreed_task_done = any(f"[voice:{last['session_id']}]" in (a.subject or "") and a.completed_at for a in ctx["activities"])
    if agreed in ("CALLBACK", "ADVISOR_CALLBACK") and not agreed_task_done and follow_up_allowed("SCHEDULE_FOLLOW_UP", "callback"):
        recs.append(_rec("SCHEDULE_FOLLOW_UP", 1, "The customer agreed to be called back.", [ev_call(last), {"agreed_next_action": agreed}],
                         details={"reason": "AGREED_CALLBACK", "channel": last.get("contact_preference")}))
    if agreed == "SEND_QUOTE" and not has_open_quote:
        recs.append(_rec("PREPARE_QUOTE", 1, "The customer asked for a quote and none is open.", [ev_call(last), {"agreed_next_action": agreed}],
                         consent=True, details={"product_ids": last.get("product_ids") or []}))

    # 3. explicit purchasing intent without a quote
    intent = q.get("purchasing_intent")
    if intent is not None and intent >= 0.8 and last.get("product_ids") and not has_open_quote and agreed != "SEND_QUOTE":
        recs.append(_rec("PREPARE_QUOTE", 2, f"Purchasing intent {intent:.1f} on evidenced products and no open quote. "
                         "Prepare it through PricingService; the customer must confirm.",
                         [ev_call(last)] + [{"source": "qualification", "dimension": c["dimension"], "evidence": c["evidence"][:1]}
                                            for c in q.get("contributions") or [] if c["dimension"] == "purchasing_intent"],
                         consent=True, details={"product_ids": last.get("product_ids")}))

    # 4. discount request -> human review (never an AI concession)
    if last.get("discount_requested") or last.get("pending_offer") == "DISCOUNT_REVIEW":
        recs.append(_rec("ESCALATE_DISCOUNT_REVIEW", 2, "The customer asked for a discount; only an authorised approver "
                         "can grant one beyond the pricing policy.", [ev_call(last), {"discount_requested": True}]))

    # 5. open price objection -> verified cheaper same-category alternative
    if "PRICE" in ((last.get("objections") or {}).get("open") or []):
        cat = ctx["catalog"]
        focus = [cat[pid] for pid in last.get("product_ids") or [] if pid in cat]
        rejected = set(last.get("rejected_product_ids") or [])
        if focus:
            f = focus[-1]
            alts = sorted([p for p in cat.values() if p["category"] == f["category"] and p["id"] != f["id"]
                           and p["id"] not in rejected and 0 < p["price_cents"] < f["price_cents"]], key=lambda p: -p["price_cents"])
            if alts:
                a = alts[0]
                recs.append(_rec("RECOMMEND_ALTERNATIVE", 3, f"Open price objection on {f['name']}; {a['name']} is the closest "
                                 f"cheaper item in the same category ({a['price_cents'] / 100:.2f} {a['currency']}).",
                                 [ev_call(last), {"source": "catalog", "sku": a["sku"], "price_cents": a["price_cents"]},
                                  {"source": "catalog", "sku": f["sku"], "price_cents": f["price_cents"]}],
                                 details={"product_id": a["id"]}))

    # 6. human expertise needed
    open_obj = set((last.get("objections") or {}).get("open") or [])
    if last.get("handoff_requested") or open_obj & {"TRUST", "COMPETITOR"}:
        recs.append(_rec("TRANSFER_TO_HUMAN", 2, "The customer requested a human or raised a warranty/trust/competitor "
                         "question the agent must not answer without verified information.",
                         [ev_call(last), {"open_objections": sorted(open_obj), "handoff_requested": last.get("handoff_requested")}]))

    # 7. missing qualification information
    missing = q.get("missing") or []
    if missing and (q.get("coverage") or 0) < 0.8 and q.get("temperature") not in ("DISQUALIFIED",) and \
            follow_up_allowed("REQUEST_MISSING_INFORMATION", "information request"):
        recs.append(_rec("REQUEST_MISSING_INFORMATION", 3, f"Qualification evidence coverage is {q.get('coverage', 0):.0%}; "
                         f"unknown: {', '.join(missing)}. Unknown is not negative evidence.",
                         [ev_call(last), {"source": "qualification", "coverage": q.get("coverage"), "missing": missing}],
                         details={"missing": missing}))

    # 8. CRM pipeline hygiene
    if q.get("temperature") in ("HOT", "WARM") and not ctx["opportunities"] and lead.status != "CONVERTED":
        recs.append(_rec("UPDATE_OPPORTUNITY", 3, f"Prospect classified {q.get('temperature')} ({q.get('explanation', '')}) "
                         "but no opportunity exists in the CRM.", [ev_call(last), {"source": "crm", "opportunities": 0}]))
    if overdue:
        recs.append(_rec("SCHEDULE_FOLLOW_UP", 1 if not dnc else 9,
                         f"{len(overdue)} follow-up task(s) are overdue." if not dnc else "Overdue tasks exist but contact was withdrawn: close them.",
                         [{"source": "activities", "activity_id": a.id, "due_date": _aware(a.due_date).isoformat()} for a in overdue[:3]],
                         details={"reason": "OVERDUE_TASK"}) if not dnc else
                    _rec("NO_ACTION", 9, "Overdue follow-up tasks exist but the customer opted out; close them without contacting.",
                         [{"source": "activities", "activity_id": a.id} for a in overdue[:3]]))

    # 9. retention signal (existing customers, prediction available)
    churn = (predictions or {}).get("churn")
    if churn and churn.get("risk_band") == "HIGH" and follow_up_allowed("SCHEDULE_FOLLOW_UP", "retention follow-up"):
        recs.append(_rec("SCHEDULE_FOLLOW_UP", 3, f"Model indicates elevated churn risk for this account ({provenance_of(churn)} "
                         "signal; confirm with account history before acting).",
                         [{"source": "mlops_churn", "risk_band": churn.get("risk_band"), "model_version": churn.get("model_version"),
                           "provenance": provenance_of(churn), "note": note_for(churn)}], details={"reason": "RETENTION"}))

    if not recs:
        recs.append(_rec("NO_ACTION", 9, "No evidence supports an action now" + (" and contact is not permitted." if dnc else "."),
                         [ev_call(last)]))
    return _finish(lead, recs, blocked, predictions, now)


def _finish(lead, recs, blocked, predictions, now) -> Dict[str, Any]:
    # de-duplicate by (action, reason), keep the most urgent
    seen: Dict[Any, Dict[str, Any]] = {}
    for r in sorted(recs, key=lambda r: r["priority"]):
        key = (r["action"], r["details"].get("reason"), r["details"].get("quote_number"))
        seen.setdefault(key, r)
    ordered = sorted(seen.values(), key=lambda r: (r["priority"], ACTIONS.index(r["action"])))
    disclosures = ["Priorities are ordinal rule ranks, not probabilities.",
                   "Recommendations are not executed actions; each needs an authorised user."]
    signals = {}
    if predictions:
        notes: List[str] = []
        for k, v in predictions.items():
            if v and not v.get("unavailable"):
                drivers = ((v.get("explanation") or {}).get("drivers") or [])[:3]
                signals[k] = {**{x: v.get(x) for x in ("win_probability", "heuristic_score", "risk_band", "churn_probability_30d",
                                                     "churn_probability", "predicted_daily_revenue_mad", "model_name",
                                                     "model_version", "mlflow_run_id", "dataset_sha256", "dataset_origin")
                                 if v.get(x) is not None},
                              "provenance": provenance_of(v), "top_drivers": drivers,
                              "is_production_conversion_validated": False, "note": note_for(v)}
                notes.append(note_for(v))
            elif v:
                signals[k] = {"unavailable": True, "reason": v.get("reason")}
        for n in dict.fromkeys(notes or [SYNTHETIC_NOTE]):
            disclosures.append(n)
    return {"lead_id": lead.id, "engine_version": ENGINE_VERSION, "generated_at": now.isoformat(),
            "recommendations": ordered, "blocked_actions": blocked, "predictive_signals": signals,
            "disclosures": disclosures}


async def lead_features_prediction(ctx: Dict[str, Any], predictor) -> Optional[Dict[str, Any]]:
    """Calls the MLOps lead model with features derived from authoritative CRM data. `predictor` is an
    async callable(features) (the MLOps bridge in production). Failure -> marked unavailable, never guessed."""
    lead, reports = ctx["lead"], ctx["reports"]
    created = _aware(lead.created_at) or _utc()
    last = reports[-1] if reports else {}
    amount = max([qt.grand_total_cents for qt in ctx["quotes"]] or [0]) / 100.0
    features = {"lead_id": lead.id, "estimated_amount_mad": amount, "discount_pct": 0.0,
                "interactions_count": len(reports) + len(ctx["activities"]), "response_time_hours": 0.0,
                "days_in_stage": max(0, (_utc() - (_aware(lead.updated_at) or created)).days),
                "account_tenure_months": 0, "has_voice_contact": 1 if reports else 0, "channel": "voice",
                "segment": "b2b" if last.get("segment") == "B2B" else "b2c"}
    try:
        return await predictor(features)
    except Exception as exc:  # noqa: BLE001
        return {"unavailable": True, "reason": f"{type(exc).__name__}: {getattr(exc, 'detail', exc)}"[:160]}


async def generate(db, tenant_id: str, lead_id: str, predictor=None) -> Optional[Dict[str, Any]]:
    ctx = await gather_context(db, tenant_id, lead_id)
    if ctx is None:
        return None
    predictions = {}
    if predictor is not None:
        predictions["lead_score"] = await lead_features_prediction(ctx, predictor)
    out = recommend(ctx, predictions or None)
    meta = ctx["meta"]
    meta["next_actions"] = {"generated_at": out["generated_at"], "engine_version": ENGINE_VERSION,
                            "items": [{"id": r["id"], "action": r["action"], "details": r["details"]} for r in out["recommendations"]]}
    ctx["lead"].metadata_json = json.dumps(meta, ensure_ascii=False, default=str)
    await db.flush()
    return out


async def accept_recommendation(db, tenant_id: str, lead_id: str, rec_id: str, actor_id: str) -> Dict[str, Any]:
    """Executes ONLY a low-risk CRM recommendation that this engine issued for this lead, re-checking
    contact permission at execution time. Audited. Commercial actions are refused here."""
    from src.backend.domains.crm.service import CrmService
    from src.backend.models.entities import AuditEvent, Lead
    lead = (await db.execute(select(Lead).where(and_(Lead.tenant_id == tenant_id, Lead.id == lead_id)).with_for_update()))\
        .scalar_one_or_none()
    if lead is None:
        raise LookupError("lead not found")
    meta = json.loads(lead.metadata_json or "{}")
    item = next((i for i in (meta.get("next_actions") or {}).get("items", []) if i["id"] == rec_id), None)
    if item is None:
        raise LookupError("recommendation not found or superseded")
    if item.get("executed_activity_id"):
        return {"recommendation_id": rec_id, "executed": True, "activity_id": item["executed_activity_id"], "idempotent_replay": True}
    if item["action"] not in EXECUTABLE:
        raise PermissionError(f"{item['action']} must be executed through its domain workflow, not accepted here")
    if meta.get("do_not_contact"):
        raise PermissionError("contact permission withdrawn: follow-up cannot be executed")
    subject = f"[bna:{rec_id}] " + ("Follow-up" if item["action"] == "SCHEDULE_FOLLOW_UP" else "Collect missing information")
    desc = item["action"] + (": " + ", ".join(item["details"].get("missing") or []) if item["details"].get("missing") else "")
    act = await CrmService.log_activity(db, tenant_id, "TASK", subject, description=desc, lead_id=lead_id,
                                        due_date=_utc() + timedelta(days=1))
    item["executed_activity_id"], item["executed_by"], item["executed_at"] = act.id, actor_id, _utc().isoformat()
    lead.metadata_json = json.dumps(meta, ensure_ascii=False, default=str)
    db.add(AuditEvent(id=str(uuid.uuid4()), tenant_id=tenant_id, actor_id=actor_id, event_type="BNA_RECOMMENDATION_EXECUTED",
                      action="EXECUTE", resource_type="LEAD", resource_id=lead_id,
                      payload={"recommendation_id": rec_id, "action": item["action"], "activity_id": act.id}))
    await db.flush()
    return {"recommendation_id": rec_id, "executed": True, "activity_id": act.id, "idempotent_replay": False}
