"""
SSI-06 - asynchronous post-call analysis and CRM persistence.

Runs as the durable saga VOICE_POST_CALL_ANALYSIS on the existing WorkflowEngine:
  * idempotency key `postcall:<session_id>` per tenant -> one execution per call, replays return it
  * never blocks the call: `schedule_post_call` runs on its own DB session after the call ends
  * recovery: `recover_unanalysed_calls` re-runs ended sessions without a report (process crash)

The report is deterministic (from the persisted dialogue state, redacted excerpts only). CRM writes
go through CrmService: one lead per tenant + caller identifier (deduplicated), one follow-up task
per call (deduplicated by subject marker), opt-out -> DISQUALIFIED + do_not_contact and no task.
Opportunities are never moved to CLOSED_WON here; commercial transactions are reported only after
they are re-read from the authoritative tables (Quote).
"""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.backend.workflows.engine import SagaDefinition, WorkflowEngine, WorkflowStep

logger = logging.getLogger("SalesAI.PostCall")

WORKFLOW_TYPE = "VOICE_POST_CALL_ANALYSIS"
END_REASONS = ("COMPLETED", "TRANSFERRED", "DISCONNECTED", "INTERRUPTED", "FAILED")
FOLLOW_UP_ACTIONS = {"CALLBACK": "CALL", "ADVISOR_CALLBACK": "CALL", "DISCOUNT_REVIEW": "TASK", "SEND_QUOTE": "TASK"}
REPORT_VERSION = 1


def _utc() -> datetime:
    return datetime.now(timezone.utc)


def _marker(session_id: str) -> str:
    return f"[voice:{session_id}]"


async def _session_row(db: AsyncSession, tenant_id: str, session_id: str):
    from src.backend.models.entities import VoiceSession
    return (await db.execute(select(VoiceSession).where(and_(
        VoiceSession.tenant_id == tenant_id, VoiceSession.session_id == session_id)))).scalar_one_or_none()


async def _verified_quotes(db: AsyncSession, tenant_id: str, state: Dict[str, Any]) -> List[Dict[str, Any]]:
    from src.backend.models.entities import Quote
    numbers = [s.get("quote_number") for s in state["lists"]["purchasing_signals"]
               if s.get("kind") == "QUOTE_CONFIRMED" and s.get("quote_number")]
    out = []
    for qn in numbers:
        q = (await db.execute(select(Quote).where(and_(Quote.tenant_id == tenant_id, Quote.quote_number == qn)))).scalars().first()
        if q is not None:  # only what the authoritative table confirms
            out.append({"type": "QUOTE", "quote_number": q.quote_number, "status": q.status,
                        "grand_total_cents": int(q.grand_total_cents or 0), "currency": q.currency})
    return out


def build_report(state: Dict[str, Any], end_reason: str, qualification: Dict[str, Any],
                 transactions: List[Dict[str, Any]]) -> Dict[str, Any]:
    sl, li, fl = state["slots"], state["lists"], state["flags"]
    needs = [n["value"] for n in li["needs"]]
    products = [p.get("name") for p in li["product_interests"]] + \
               [r.get("name") for r in li["recommendations"] if r.get("name") not in [p.get("name") for p in li["product_interests"]]]
    open_obj = [o["value"] for o in li["objections"] if not o.get("resolved")]
    resolved = [o["value"] for o in li["objections"] if o.get("resolved")]
    next_action = sl["agreed_next_action"]["value"]
    # Contact permission and commercial outcome are reported separately: an opt-out blocks follow-up
    # but does not rewrite what was commercially established (quote, intent, qualification).
    if fl["explicit_rejection"]:
        outcome, follow = "DECLINED", "None scheduled; respect the explicit rejection."
    elif transactions:
        outcome, follow = "QUOTE_ISSUED", "Check quote acceptance before its expiry; do not mark as won until paid/accepted."
    elif fl["handoff"] or end_reason == "TRANSFERRED":
        outcome, follow = "HANDED_TO_HUMAN", "Human advisor owns the follow-up."
    elif next_action in FOLLOW_UP_ACTIONS:
        outcome, follow = "FOLLOW_UP_AGREED", f"Perform agreed next action: {next_action}."
    else:
        outcome = "NO_DECISION"
        follow = ("Ask about: " + ", ".join(qualification.get("missing") or [])) if qualification.get("missing") else "Nurture."
    contact_status = "OPTED_OUT" if fl["opt_out"] else (sl["contact_permission"]["value"] or "UNKNOWN")
    if fl["opt_out"]:
        follow = "None: the customer withdrew contact permission (do not contact)."
    parts = [f"Call {end_reason.lower()} after {state['turn']} customer turn(s)"]
    if needs:
        parts.append("needs: " + "; ".join(needs[:3]))
    if products:
        parts.append("products discussed: " + ", ".join(p for p in products[:4] if p))
    if open_obj or resolved:
        parts.append(f"objections open={open_obj or '-'} resolved={resolved or '-'}")
    parts.append(f"outcome: {outcome}")
    if fl["opt_out"]:
        parts.append("contact: OPTED_OUT")
    return {
        "report_version": REPORT_VERSION, "end_reason": end_reason, "generated_at": _utc().isoformat(),
        "summary": ". ".join(parts) + ".", "summary_method": "DETERMINISTIC_FROM_STATE",
        "commercial_outcome": outcome, "contact_status": contact_status, "follow_up_allowed": not fl["opt_out"],
        "customer_requirements": needs,
        "customer_objective": sl["customer_objective"]["value"], "products_discussed": [p for p in products if p],
        "objections": {"open": open_obj, "resolved": resolved},
        "purchasing_signals": [{"kind": s.get("kind"), "turn": (s.get("evidence") or [{}])[0].get("turn")} for s in li["purchasing_signals"]],
        "qualification": {k: qualification.get(k) for k in ("temperature", "score", "coverage", "confidence", "qualification_status",
                                                            "purchasing_intent", "crm_lifecycle", "contact_permission",
                                                            "explanation", "missing", "contributions", "playbook", "model_note")},
        "missing_information": qualification.get("missing") or [],
        "agreed_next_action": next_action, "recommended_follow_up": follow,
        "contact_preference": sl["contact_preference"]["value"], "verified_commercial_transactions": transactions,
        "slot_status": {k: v["status"] for k, v in sl.items()},
        "contradictions": [k for k, v in sl.items() if v.get("contradiction")],
        "strategy_log": state.get("strategy_log", []),
        # inputs for SSI-07 Best Next Action / SSI-08 copilot (ids and flags only, no free text)
        "product_ids": [p["value"] for p in li["product_interests"]],
        "rejected_product_ids": [p["value"] for p in li["rejected_recommendations"]],
        "pending_offer": state.get("pending_offer"),
        "discount_requested": any(e.get("action") == "DISCOUNT_POLICY" for e in state.get("strategy_log", [])),
        "handoff_requested": bool(fl["handoff"]),
        "segment": sl["segment"]["value"] or ("B2B" if state.get("playbook_id", "").startswith("b2b") else "B2C"),
        "language": (state.get("language") or {}).get("established"),
        "playbook": state.get("playbook_id"),
        "possible_concerns": [o["value"] for o in li["objections"] if o.get("provisional")],
    }


# ---------------------------------------------------------------- saga steps
async def step_analyze(ctx: Dict[str, Any], db: AsyncSession) -> Dict[str, Any]:
    from src.backend.domains.catalog.service import CatalogService
    from src.backend.sales_intel.sales_turn import provisional_qualification
    p = ctx["payload"]
    row = await _session_row(db, ctx["tenant_id"], p["session_id"])
    state = ((row.metadata_json or {}).get("sales_state") if row is not None else None) or p.get("state")
    if not state:
        return {"report": None, "skipped": "no dialogue state recorded for this call"}
    if state.get("tenant_id") != ctx["tenant_id"]:
        raise PermissionError("dialogue state tenant mismatch")
    products = await CatalogService.list_products(db, ctx["tenant_id"], is_active=True, limit=25)
    catalog = [{"id": x.id, "sku": x.sku, "name": x.name, "price_cents": int(x.base_price_cents or 0),
                "currency": x.currency, "category": x.category} for x in products]
    transactions = await _verified_quotes(db, ctx["tenant_id"], state)
    qual = provisional_qualification(state, catalog)
    qual["provisional"] = False
    qual["finalized_reason"] = p["end_reason"]
    return {"report": build_report(state, p["end_reason"], qual, transactions)}


async def step_persist_crm(ctx: Dict[str, Any], db: AsyncSession) -> Dict[str, Any]:
    from src.backend.domains.crm.service import CrmService
    from src.backend.models.entities import Activity, Lead
    tenant, p = ctx["tenant_id"], ctx["payload"]
    report = ctx["step_outputs"]["analyze"].get("report")
    row = await _session_row(db, tenant, p["session_id"])
    if report is None:
        return {"lead_id": None, "activity_id": None, "skipped": True}
    if row is not None:
        meta = dict(row.metadata_json or {})
        meta["post_call_report"] = report
        row.metadata_json = meta
        from sqlalchemy.orm.attributes import flag_modified
        flag_modified(row, "metadata_json")
    contact = (row.caller_identifier if row is not None else None) or p.get("caller_identifier")
    q = report["qualification"]
    if not contact:
        await db.flush()
        return {"lead_id": None, "activity_id": None, "reason": "no caller identifier: report stored, no lead created"}

    if db.bind is not None and db.bind.dialect.name == "postgresql":
        # Serialise lead upsert per (tenant, caller): concurrent call ends must not create duplicate leads.
        from sqlalchemy import text as _text
        await db.execute(_text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": f"lead:{tenant}:{contact}"})
    lead = (await db.execute(select(Lead).where(and_(Lead.tenant_id == tenant, Lead.phone == contact,
                                                     Lead.status != "CONVERTED")))).scalars().first()
    opted_out = report.get("contact_status") == "OPTED_OUT"
    status = "DISQUALIFIED" if q["temperature"] == "DISQUALIFIED" else \
        "QUALIFIED" if q["qualification_status"] == "QUALIFIED" and q["temperature"] in ("HOT", "WARM") else "CONTACTED"
    created = False
    if lead is None:
        lead = await CrmService.create_lead(db, tenant, phone=contact, source="VOICE_SIP",
                                            score=int(round(q["score"])) if q["score"] is not None else 0,
                                            notes=f"{_marker(p['session_id'])} {report['summary']}"[:2000])
        created = True
    meta = json.loads(lead.metadata_json or "{}")
    calls = meta.setdefault("voice_calls", [])
    if p["session_id"] not in calls:
        calls.append(p["session_id"])
        del calls[:-20]
    meta["conversation_qualification"] = {"temperature": q["temperature"], "score": q["score"], "coverage": q["coverage"],
                                          "status": q["qualification_status"], "explanation": q["explanation"],
                                          "basis": q["model_note"], "session_id": p["session_id"]}
    if opted_out:
        meta["do_not_contact"] = True
        meta["do_not_contact_since"] = _utc().isoformat()
        meta["do_not_contact_session"] = p["session_id"]
    elif q.get("contact_permission") == "GRANTED" and meta.get("do_not_contact"):
        # A later, explicit, evidenced consent from the customer may re-grant contact; it is recorded.
        meta["do_not_contact"] = False
        meta.setdefault("consent_history", []).append({"granted_at": _utc().isoformat(), "session_id": p["session_id"]})
    meta["contact_permission"] = "DENIED" if meta.get("do_not_contact") else q.get("contact_permission") or "UNKNOWN"
    lead.metadata_json = json.dumps(meta, ensure_ascii=False)
    if lead.status != "CONVERTED":
        lead.status = status
    if q["score"] is not None:
        lead.score = max(0, min(100, int(round(q["score"]))))

    activity_id = None
    action = report["agreed_next_action"]
    if action in FOLLOW_UP_ACTIONS and not opted_out and not meta.get("do_not_contact"):
        subject = f"{_marker(p['session_id'])} Follow-up: {action}"
        existing = (await db.execute(select(Activity).where(and_(Activity.tenant_id == tenant, Activity.lead_id == lead.id,
                                                                 Activity.subject == subject)))).scalars().first()
        if existing is None:
            act = await CrmService.log_activity(db, tenant, FOLLOW_UP_ACTIONS[action], subject,
                                                description=report["recommended_follow_up"], lead_id=lead.id,
                                                due_date=_utc() + timedelta(days=1))
            activity_id = act.id
        else:
            activity_id = existing.id
    await db.flush()
    return {"lead_id": lead.id, "lead_created": created, "lead_status": lead.status, "activity_id": activity_id}


WorkflowEngine.register_saga(SagaDefinition(name=WORKFLOW_TYPE, steps=[
    WorkflowStep("analyze", step_analyze, None),
    WorkflowStep("persist_crm", step_persist_crm, None),
]))


async def run_post_call(db: AsyncSession, tenant_id: str, session_id: str, end_reason: str = "COMPLETED",
                        caller_identifier: Optional[str] = None):
    if end_reason not in END_REASONS:
        end_reason = "DISCONNECTED"
    return await WorkflowEngine(db).execute_workflow(
        tenant_id=tenant_id, workflow_type=WORKFLOW_TYPE, idempotency_key=f"postcall:{session_id}",
        correlation_id=session_id,
        payload={"session_id": session_id, "end_reason": end_reason, "caller_identifier": caller_identifier})


_BACKGROUND: set = set()


def session_factory_for(db: AsyncSession):
    """Factory bound to the same engine as a request session (works for tests and production)."""
    from sqlalchemy.ext.asyncio import async_sessionmaker
    return async_sessionmaker(db.bind, expire_on_commit=False, class_=AsyncSession)


def make_audiosocket_call_end_hook(session_factory=None):
    """AudioSocketServer.on_call_end: closes the SIP voice session and schedules post-call analysis."""
    async def _on_end(call_uuid: str, tenant_id: str, reason: str) -> None:
        from src.backend.core.database import AsyncSessionLocal
        factory = session_factory or AsyncSessionLocal
        sid = f"sip_{call_uuid[:16]}"
        try:
            async with factory() as db:
                row = await _session_row(db, tenant_id, sid)
                if row is None:
                    return
                if row.ended_at is None:
                    row.ended_at = _utc()
                    row.status = {"TRANSFERRED": "TRANSFERRED", "FAILED": "FAILED"}.get(reason, "COMPLETED")
                await db.commit()
        except Exception as exc:  # noqa: BLE001
            logger.warning("could not close SIP session %s: %s", sid, type(exc).__name__)
            return
        schedule_post_call(tenant_id, sid, reason, session_factory=factory)
    return _on_end


def schedule_post_call(tenant_id: str, session_id: str, end_reason: str, *, session_factory=None,
                       caller_identifier: Optional[str] = None) -> "asyncio.Task":
    """Fire-and-forget on the running loop with an independent DB session; never raises into the call path."""
    async def _job() -> None:
        from src.backend.core.database import AsyncSessionLocal
        factory = session_factory or AsyncSessionLocal
        try:
            async with factory() as db:
                await run_post_call(db, tenant_id, session_id, end_reason, caller_identifier)
                await db.commit()
        except Exception as exc:  # noqa: BLE001 - recovered by recover_unanalysed_calls
            logger.warning("post-call analysis failed for %s: %s", session_id, type(exc).__name__)

    task = asyncio.get_running_loop().create_task(_job())
    _BACKGROUND.add(task)
    task.add_done_callback(_BACKGROUND.discard)
    return task


async def recover_unanalysed_calls(db: AsyncSession, *, older_than_seconds: int = 60, abandoned_after_seconds: int = 1800,
                                   limit: int = 50, tenant_id: Optional[str] = None) -> List[str]:
    """Crash/disconnect recovery: ended sessions, or sessions silent for `abandoned_after_seconds` (a dropped
    WebSocket/SIP leg that never called /end), that have dialogue state but no report and no execution."""
    from sqlalchemy import or_
    from src.backend.models.entities import VoiceSession, WorkflowExecution
    cutoff = _utc() - timedelta(seconds=older_than_seconds)
    abandoned = _utc() - timedelta(seconds=abandoned_after_seconds)
    cond = or_(and_(VoiceSession.ended_at.is_not(None), VoiceSession.ended_at <= cutoff),
               and_(VoiceSession.ended_at.is_(None), VoiceSession.status.in_(("INITIATED", "ACTIVE")),
                    VoiceSession.updated_at <= abandoned))
    if tenant_id:
        cond = and_(cond, VoiceSession.tenant_id == tenant_id)
    rows = (await db.execute(select(VoiceSession).where(cond).limit(limit * 4))).scalars().all()
    done = []
    for r in rows:
        meta = r.metadata_json or {}
        if "sales_state" not in meta or "post_call_report" in meta:
            continue
        exists = (await db.execute(select(WorkflowExecution.id).where(and_(
            WorkflowExecution.tenant_id == r.tenant_id, WorkflowExecution.idempotency_key == f"postcall:{r.session_id}")))).first()
        if exists:
            continue
        await run_post_call(db, r.tenant_id, r.session_id, "INTERRUPTED" if r.status not in END_REASONS else r.status)
        done.append(r.session_id)
        if len(done) >= limit:
            break
    return done


async def sweep_once(session_factory=None, *, older_than_seconds: int = 60, abandoned_after_seconds: int = 1800) -> Dict[str, List[str]]:
    """One recovery pass over every active tenant, each inside its own RLS-scoped session (no cross-tenant
    query is ever needed). Errors in one tenant never stop the others."""
    from src.backend.core.database import AsyncSessionLocal, tenant_session
    from src.backend.models.entities import Tenant
    factory = session_factory or AsyncSessionLocal
    async with factory() as db:
        tenants = (await db.execute(select(Tenant.id).where(Tenant.is_active.is_(True)))).scalars().all()
    out: Dict[str, List[str]] = {}
    for tid in tenants:
        try:
            async with tenant_session(tid, session_factory=factory) as db:
                done = await recover_unanalysed_calls(db, older_than_seconds=older_than_seconds,
                                                      abandoned_after_seconds=abandoned_after_seconds, tenant_id=tid)
            if done:
                out[tid] = done
        except Exception as exc:  # noqa: BLE001
            logger.warning("post-call recovery sweep failed for one tenant: %s", type(exc).__name__)
    return out


async def recovery_loop(stop: "asyncio.Event", interval_seconds: float, session_factory=None) -> None:
    """Periodic recovery for calls whose end event never arrived (dropped WebSocket, process crash).

    The first pass runs one interval after start-up, not during it: start-up stays free of database work, and calls
    that were still ending when the process started get time to be analysed by their own end event first."""
    while not stop.is_set():
        try:
            await asyncio.wait_for(stop.wait(), timeout=interval_seconds)
            return  # stop requested
        except asyncio.TimeoutError:
            pass
        try:
            recovered = await sweep_once(session_factory)
            if recovered:
                logger.info("post-call recovery sweep analysed %d call(s)", sum(len(v) for v in recovered.values()))
        except Exception as exc:  # noqa: BLE001
            logger.warning("post-call recovery sweep error: %s", type(exc).__name__)
