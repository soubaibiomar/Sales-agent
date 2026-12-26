"""
SSI-08 - sales-intelligence questions for the Manager Voice Copilot.

Every answer is computed deterministically from the tenant's own authoritative records under RLS:
leads (+ conversation_qualification), post-call reports stored on voice sessions, quotes,
opportunities and activities. Nothing is estimated or invented: an empty data set is reported as
empty, heuristic qualification scores are labelled as such, and predictive values are only quoted
from the MLOps service with its synthetic-data disclosure.

Each answer: {intent, insight_text, data, evidence, basis, disclosures}.
"""
from __future__ import annotations

import json
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import and_, func, select

from src.backend.sales_intel import intent_patterns

WINDOW_DAYS = 90
REPORT_SCAN_LIMIT = 500
OPEN_QUOTE = ("PRICED", "APPROVED", "ISSUED", "SENT")
HEURISTIC_NOTE = ("Qualification temperature/score is an explainable heuristic over conversation evidence, "
                  "not a calibrated conversion probability.")
_A = r"(?:[a-zà-ÿ']*)"
INTENTS: List[Tuple[str, re.Pattern]] = [
    ("NEXT_ACTION", re.compile(r"prochaine?s? (?:meilleure )?(?:action|[ée]tape)|next (?:best )?(?:action|step)|que (?:dois|faut)[- ](?:je|il) faire|"
                               r"action recommand|recommended action", re.I)),
    ("COACHING", re.compile(r"\bcoach|s'am[ée]liorer|am[ée]lior\w* (?:l'agent|nos appels|les appels)|points? faibles|agent\b.*\bprogresser|"
                            r"how can (?:the agent|we|our calls) improve|weak(?:ness|nesses| points)", re.I)),
    ("WHY_HOT", re.compile(r"(?:pourquoi|quelle raison)\b.*\b(?:chaud|hot|qualifi|class)|why\b.*\b(?:hot|qualified|classified)", re.I)),
    ("TOP_QUALIFIED", re.compile(r"(?:plus|most|mieux|best|meilleurs?)\s+(?:qualifi|chauds?|hot|prometteu)|hottest|"
                                 r"prospects? (?:les )?plus (?:qualifi|chaud|prometteu)|best leads|meilleurs? (?:prospects?|leads?)|top (?:prospects|leads)", re.I)),
    ("OBJECTIONS", re.compile(r"objection", re.I)),
    # "devia" / "dévie": Whisper hears "Quels devis attendent" as "Quelle devia tente" (C14 evidence).
    ("QUOTES_AWAITING", re.compile(r"devis\b.*\b(?:d[ée]cision|r[ée]ponse|client)|\bd[ée]vi[ae]?\b.*\b(?:d[ée]cision|r[ée]ponse)|quot\w*\b.*\b(?:await|pending decision|decision)", re.I)),
    ("FOLLOW_UPS", re.compile(r"relanc|[àa] rappeler|\brecontacter\b|follow[- ]?ups?|suivi autoris|needs? (?:a )?call ?back", re.I)),
    # Any tense of "perdre" after pourquoi: Whisper hears "avons-nous perdu" as "vous nous perdez" (C14 evidence).
    ("LOST_REASONS", re.compile(r"\bperdu|pourquoi\b.*\bperd(?:s|ons|ez|ent|re)?\b.*\b(?:affaires?|clients?|ventes?|deals?|contrats?|march[ée]s?|opportunit)|"
                                r"\blost\b|raisons? de(?:s)? (?:perte|[ée]chec)|why .*\blose\b", re.I)),
    ("PRODUCT_INTEREST", re.compile(r"produits?\b.*\b(?:int[ée]r[eê]t|demand|populaire|attir|recherch[ée]e?s?\b)|products?\b.*\b(?:interest|demand|popular)|"
                                    r"most (?:interest|requested)", re.I)),
    ("ATTENTION", re.compile(r"attention|[àa] risque|at risk|opportunit\w*\b.*\b(?:bloqu|stagn|n[ée]glig)|(?:opportunit|affaire|dossier)\w*\b.*\bdanger|neglected", re.I)),
    ("FORECAST", re.compile(r"pr[ée]vision|forecast|combien\b.*\b(?:va|vais|allons|vont)\b.*\bvendre", re.I)),
]
_PREDICTIVE_OVERVIEW = re.compile(r"scoring|churn|attrition|mlops", re.I)


def classify(text: str) -> Optional[str]:
    """SSI-08 intent of a manager question, or None. Deterministic: French/English patterns on the text,
    then Arabic / Darija / Arabizi rules on its normalized form (intent_patterns)."""
    text = (text or "")[:intent_patterns.MAX_CHARS].replace("\u2019", "'")  # bounded: typed input has no length limit
    normalized = intent_patterns.normalize(text)
    if intent_patterns.is_order(normalized):
        return None
    for name, rx in INTENTS:
        if rx.search(text):
            if name == "FORECAST" and _PREDICTIVE_OVERVIEW.search(text):
                return None  # model-overview question: the existing MLOps overview path answers it
            return name
    return intent_patterns.match(normalized)


def _utc() -> datetime:
    return datetime.now(timezone.utc)


def _aware(dt):
    return None if dt is None else (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc))


def _label(lead) -> str:
    """Speakable, minimal identifier: company or masked phone - never the full number."""
    if lead.company_name:
        return lead.company_name
    name = " ".join(x for x in (lead.first_name, lead.last_name) if x)
    if name:
        return name
    return f"prospect ···{(lead.phone or '')[-4:]}" if lead.phone else f"prospect {lead.id[:8]}"


def _fr(language: str) -> bool:
    return not (language or "fr").lower().startswith("en")


async def _reports(db, tenant: str, days: int = WINDOW_DAYS) -> List[Dict[str, Any]]:
    from src.backend.models.entities import VoiceSession
    since = _utc() - timedelta(days=days)
    rows = (await db.execute(select(VoiceSession).where(and_(VoiceSession.tenant_id == tenant,
                                                             VoiceSession.created_at >= since))
                             .order_by(VoiceSession.created_at.desc()).limit(REPORT_SCAN_LIMIT))).scalars().all()
    out = []
    for r in rows:
        rep = (r.metadata_json or {}).get("post_call_report")
        if rep:
            out.append({"session_id": r.session_id, **rep})
    return out


async def _leads(db, tenant: str):
    from src.backend.models.entities import Lead
    rows = (await db.execute(select(Lead).where(Lead.tenant_id == tenant))).scalars().all()
    return [(l, json.loads(l.metadata_json or "{}")) for l in rows]


def _resolve_lead(text: str, leads):
    """A spoken reference: trailing phone digits (>=4) or a company name. None if absent/ambiguous."""
    digits = re.findall(r"\d{4,}", text or "")
    for d in digits:
        hits = [x for x in leads if (x[0].phone or "").endswith(d)]
        if len(hits) == 1:
            return hits[0]
    low = (text or "").lower()
    named = [x for x in leads if x[0].company_name and x[0].company_name.lower() in low]
    return named[0] if len(named) == 1 else None


def _answer(intent, text, data, evidence, basis, disclosures=None):
    return {"intent": intent, "insight_text": text, "data": data, "evidence": evidence, "basis": basis,
            "disclosures": disclosures or []}


async def top_qualified(db, tenant, language, text=""):
    leads = await _leads(db, tenant)
    ranked = [(l, m["conversation_qualification"]) for l, m in leads
              if (m.get("conversation_qualification") or {}).get("temperature") in ("HOT", "WARM") and l.status != "CONVERTED"]
    ranked.sort(key=lambda x: (x[1]["temperature"] != "HOT", -(x[1].get("score") or 0)))
    top = ranked[:5]
    data = [{"lead_id": l.id, "label": _label(l), "temperature": q["temperature"], "score": q.get("score"),
             "coverage": q.get("coverage"), "contact_allowed": not m_dnc(l)} for l, q in top]
    if not top:
        t = "Aucun prospect chaud ou tiède n'est enregistré pour l'instant." if _fr(language) else "No hot or warm prospects are recorded yet."
    else:
        items = ", ".join(f"{d['label']} ({d['temperature']}, score {round(d['score'] or 0)})" for d in data)
        t = (f"{len(ranked)} prospect(s) chauds ou tièdes. Les plus qualifiés : {items}." if _fr(language)
             else f"{len(ranked)} hot or warm prospect(s). Most qualified: {items}.")
    return _answer("TOP_QUALIFIED", t, data, [{"source": "leads.conversation_qualification", "lead_ids": [d["lead_id"] for d in data]}],
                   "CRM leads qualified from analysed calls", [HEURISTIC_NOTE])


def m_dnc(lead) -> bool:
    return bool(json.loads(lead.metadata_json or "{}").get("do_not_contact"))


async def why_hot(db, tenant, language, text=""):
    leads = await _leads(db, tenant)
    pick = _resolve_lead(text, leads)
    if pick is None:
        hot = sorted([x for x in leads if (x[1].get("conversation_qualification") or {}).get("temperature") == "HOT"],
                     key=lambda x: -(x[1]["conversation_qualification"].get("score") or 0))
        pick = hot[0] if hot else None
    if pick is None:
        t = ("Je n'ai pas identifié de prospect chaud à expliquer. Précisez les derniers chiffres du numéro ou la société."
             if _fr(language) else "I found no hot prospect to explain. Give the last phone digits or the company.")
        return _answer("WHY_HOT", t, {}, [], "no matching lead")
    lead, meta = pick
    q = meta.get("conversation_qualification") or {}
    reports = [r for r in await _reports(db, tenant, days=365) if r["session_id"] in (meta.get("voice_calls") or [])]
    contribs = ((reports[0].get("qualification") or {}).get("contributions") or []) if reports else []
    top = sorted(contribs, key=lambda c: -(c.get("points") or 0))[:3]

    def _q(c):
        ev = (c.get("evidence") or [{}])[0]
        return f"{c['dimension']} (+{c.get('points', 0)}) « {ev.get('excerpt', '-')} »"
    reasons = "; ".join(_q(c) for c in top) if top else q.get("explanation", "")
    t = (f"{_label(lead)} est classé {q.get('temperature')} (score {round(q.get('score') or 0)}, couverture "
         f"{(q.get('coverage') or 0):.0%}). Principaux éléments : {reasons}." if _fr(language) else
         f"{_label(lead)} is classified {q.get('temperature')} (score {round(q.get('score') or 0)}, coverage "
         f"{(q.get('coverage') or 0):.0%}). Main evidence: {reasons}.")
    return _answer("WHY_HOT", t, {"lead_id": lead.id, "qualification": q, "contributions": top},
                   [{"source": "post_call_report.qualification", "session_id": r["session_id"]} for r in reports[:1]],
                   "evidence quotes from the analysed call", [HEURISTIC_NOTE])


async def objections(db, tenant, language, text=""):
    reps = await _reports(db, tenant)
    c, unresolved, possible = Counter(), Counter(), Counter()
    for r in reps:
        o = r.get("objections") or {}
        for v in (o.get("open") or []) + (o.get("resolved") or []):
            c[v] += 1
        for v in o.get("open") or []:
            unresolved[v] += 1
        for v in r.get("possible_concerns") or []:
            possible[v] += 1
    if not c:
        t = (f"Aucune objection relevée dans les {len(reps)} appel(s) analysés sur {WINDOW_DAYS} jours." if _fr(language)
             else f"No objections recorded in the {len(reps)} analysed call(s) over {WINDOW_DAYS} days.")
    else:
        items = ", ".join(f"{k} ({n}, dont {unresolved[k]} non résolue(s))" if _fr(language) else f"{k} ({n}, {unresolved[k]} unresolved)"
                          for k, n in c.most_common(4))
        t = (f"Sur {len(reps)} appel(s) analysés : {items}." if _fr(language) else f"Across {len(reps)} analysed call(s): {items}.")
    return _answer("OBJECTIONS", t, {"calls_analysed": len(reps), "counts": dict(c), "unresolved": dict(unresolved),
                                     "possible_concerns_model_suspected": dict(possible)},
                   [{"source": "post_call_report.objections", "sessions": len(reps)}],
                   "rule-detected objections; model-suspected concerns are listed separately",
                   ["Counts are per call (an objection raised twice in one call counts once)."])


async def follow_ups(db, tenant, language, text=""):
    from src.backend.models.entities import Activity
    now = _utc()
    leads = {l.id: (l, m) for l, m in await _leads(db, tenant)}
    acts = (await db.execute(select(Activity).where(and_(Activity.tenant_id == tenant, Activity.completed_at.is_(None),
                                                         Activity.lead_id.is_not(None))))).scalars().all()
    allowed, blocked = [], []
    for a in acts:
        lm = leads.get(a.lead_id)
        if lm is None:
            continue
        (blocked if lm[1].get("do_not_contact") else allowed).append((a, lm[0]))
    overdue = [x for x in allowed if x[0].due_date and _aware(x[0].due_date) < now]
    allowed.sort(key=lambda x: _aware(x[0].due_date) or now + timedelta(days=365))
    data = {"authorized_follow_ups": [{"lead_id": l.id, "label": _label(l), "activity_id": a.id, "type": a.activity_type,
                                       "due": _aware(a.due_date).isoformat() if a.due_date else None} for a, l in allowed[:10]],
            "overdue": len(overdue), "blocked_by_opt_out": len(blocked)}
    names = ", ".join(d["label"] for d in data["authorized_follow_ups"][:4])
    if _fr(language):
        t = (f"{len(allowed)} relance(s) autorisée(s) en attente, dont {len(overdue)} en retard" + (f" : {names}." if names else ".")
             + (f" {len(blocked)} tâche(s) concernent des clients opposés au contact : à clôturer sans appel." if blocked else ""))
    else:
        t = (f"{len(allowed)} authorized follow-up(s) pending, {len(overdue)} overdue" + (f": {names}." if names else ".")
             + (f" {len(blocked)} task(s) belong to customers who opted out: close them without calling." if blocked else ""))
    return _answer("FOLLOW_UPS", t, data, [{"source": "activities", "open": len(acts)}, {"source": "leads.do_not_contact"}],
                   "open CRM tasks filtered by current contact permission")


async def quotes_awaiting(db, tenant, language, text=""):
    from src.backend.models.entities import Quote
    now = _utc()
    rows = (await db.execute(select(Quote).where(and_(Quote.tenant_id == tenant, Quote.status.in_(OPEN_QUOTE)))
                             .order_by(Quote.valid_until.asc()))).scalars().all()
    live = [q for q in rows if _aware(q.valid_until) and _aware(q.valid_until) > now]
    soon = [q for q in live if (_aware(q.valid_until) - now).days <= 7]
    total = sum(q.grand_total_cents for q in live) / 100
    cur = live[0].currency if live else "MAD"
    data = [{"quote_number": q.quote_number, "status": q.status, "total": q.grand_total_cents / 100, "currency": q.currency,
             "valid_until": _aware(q.valid_until).isoformat()} for q in live[:10]]
    nums = ", ".join(q.quote_number for q in soon[:4])
    t = (f"{len(live)} devis attendent une décision client, pour {total:.2f} {cur} ; {len(soon)} expirent sous 7 jours"
         + (f" ({nums})." if nums else ".") if _fr(language) else
         f"{len(live)} quote(s) await a customer decision, totalling {total:.2f} {cur}; {len(soon)} expire within 7 days"
         + (f" ({nums})." if nums else "."))
    return _answer("QUOTES_AWAITING", t, {"quotes": data, "expiring_7d": len(soon), "total": total},
                   [{"source": "quotes", "statuses": list(OPEN_QUOTE)}], "authoritative quotes table (unexpired, issued, not accepted)")


async def attention(db, tenant, language, text=""):
    from src.backend.models.entities import Activity, Opportunity
    now = _utc()
    leads = await _leads(db, tenant)
    open_act = {a.lead_id for a in (await db.execute(select(Activity).where(and_(
        Activity.tenant_id == tenant, Activity.completed_at.is_(None))))).scalars().all()}
    opp_leads = {o.lead_id for o in (await db.execute(select(Opportunity).where(Opportunity.tenant_id == tenant))).scalars().all()}
    untouched = [(l, m) for l, m in leads if (m.get("conversation_qualification") or {}).get("temperature") in ("HOT", "WARM")
                 and l.id not in open_act and not m.get("do_not_contact") and l.status != "CONVERTED"]
    no_opp = [(l, m) for l, m in leads if (m.get("conversation_qualification") or {}).get("temperature") == "HOT" and l.id not in opp_leads]
    stale = (await db.execute(select(Opportunity).where(and_(
        Opportunity.tenant_id == tenant, Opportunity.stage.notin_(("CLOSED_WON", "CLOSED_LOST")),
        Opportunity.updated_at < now - timedelta(days=14))))).scalars().all()
    q = await quotes_awaiting(db, tenant, language)
    data = {"qualified_without_follow_up": [{"lead_id": l.id, "label": _label(l)} for l, _ in untouched[:10]],
            "hot_without_opportunity": [{"lead_id": l.id, "label": _label(l)} for l, _ in no_opp[:10]],
            "stale_opportunities_14d": [{"id": o.id, "title": o.title, "stage": o.stage} for o in stale[:10]],
            "quotes_expiring_7d": q["data"]["expiring_7d"]}
    t = (f"À surveiller : {len(untouched)} prospect(s) qualifié(s) sans relance planifiée, {len(no_opp)} prospect(s) chaud(s) "
         f"sans opportunité, {len(stale)} opportunité(s) sans mouvement depuis 14 jours et {q['data']['expiring_7d']} devis "
         "expirant sous 7 jours." if _fr(language) else
         f"Needs attention: {len(untouched)} qualified prospect(s) with no planned follow-up, {len(no_opp)} hot prospect(s) "
         f"without an opportunity, {len(stale)} opportunity(ies) idle for 14 days and {q['data']['expiring_7d']} quote(s) "
         "expiring within 7 days.")
    return _answer("ATTENTION", t, data, [{"source": "leads"}, {"source": "activities"}, {"source": "opportunities"}, {"source": "quotes"}],
                   "deterministic CRM hygiene rules", [HEURISTIC_NOTE])


async def lost_reasons(db, tenant, language, text=""):
    from src.backend.models.entities import Opportunity
    lost = (await db.execute(select(Opportunity).where(and_(Opportunity.tenant_id == tenant,
                                                            Opportunity.stage == "CLOSED_LOST")))).scalars().all()
    crm = Counter((o.lost_reason or "non renseignée" if _fr(language) else o.lost_reason or "not recorded") for o in lost)
    declined = [r for r in await _reports(db, tenant) if r.get("commercial_outcome") == "DECLINED"]
    at_decline = Counter(v for r in declined for v in ((r.get("objections") or {}).get("open") or []))
    parts = []
    if crm:
        parts.append(("Raisons CRM : " if _fr(language) else "CRM reasons: ") + ", ".join(f"{k} ({n})" for k, n in crm.most_common(4)))
    if declined:
        parts.append((f"{len(declined)} appel(s) refusé(s) ; objections ouvertes au refus : " if _fr(language)
                      else f"{len(declined)} declined call(s); open objections at refusal: ")
                     + (", ".join(f"{k} ({n})" for k, n in at_decline.most_common(3)) or "-"))
    t = ". ".join(parts) + "." if parts else ("Aucune opportunité perdue ni refus enregistré." if _fr(language)
                                               else "No lost opportunities or refusals recorded.")
    return _answer("LOST_REASONS", t, {"crm_lost_reasons": dict(crm), "declined_calls": len(declined),
                                       "open_objections_at_refusal": dict(at_decline)},
                   [{"source": "opportunities.lost_reason", "count": len(lost)}, {"source": "post_call_report", "declined": len(declined)}],
                   "CRM lost reasons and call refusals reported separately",
                   ["Objections open at a refusal are associated with it, not proven to be its cause."])


async def product_interest(db, tenant, language, text=""):
    from src.backend.models.entities import Product
    reps = await _reports(db, tenant)
    c = Counter(pid for r in reps for pid in set(r.get("product_ids") or []))
    names = {p.id: p.name for p in (await db.execute(select(Product).where(and_(Product.tenant_id == tenant,
                                                                                 Product.id.in_(list(c) or ["-"]))))).scalars().all()}
    quoted = Counter()
    for r in reps:
        if r.get("verified_commercial_transactions"):
            for pid in set(r.get("product_ids") or []):
                quoted[pid] += 1
    top = [{"product_id": k, "name": names.get(k, k), "calls": n, "calls_with_quote": quoted[k]} for k, n in c.most_common(5)]
    items = ", ".join(f"{x['name']} ({x['calls']} appel(s), {x['calls_with_quote']} avec devis)" if _fr(language)
                      else f"{x['name']} ({x['calls']} call(s), {x['calls_with_quote']} with a quote)" for x in top)
    t = ((f"Produits les plus évoqués sur {len(reps)} appel(s) : {items}." if items else "Aucun intérêt produit enregistré.")
         if _fr(language) else (f"Most discussed products across {len(reps)} call(s): {items}." if items else "No product interest recorded."))
    return _answer("PRODUCT_INTEREST", t, {"products": top, "calls_analysed": len(reps)},
                   [{"source": "post_call_report.product_ids", "sessions": len(reps)}], "explicit product interest evidenced in calls",
                   ["Interest mentions are not sales; quoted counts come from verified quotes."])


async def next_action(db, tenant, language, text=""):
    from src.backend.sales_intel import next_action as BNA
    leads = await _leads(db, tenant)
    pick = _resolve_lead(text, leads)
    if pick is None:
        cand = sorted([x for x in leads if (x[1].get("conversation_qualification") or {}).get("temperature") in ("HOT", "WARM")],
                      key=lambda x: -(x[1]["conversation_qualification"].get("score") or 0))
        pick = cand[0] if cand else None
    if pick is None:
        t = "Aucun prospect qualifié à traiter." if _fr(language) else "No qualified prospect to act on."
        return _answer("NEXT_ACTION", t, {}, [], "no matching lead")
    out = await BNA.generate(db, tenant, pick[0].id)
    recs = out["recommendations"][:2]
    t = (f"Pour {_label(pick[0])} : " if _fr(language) else f"For {_label(pick[0])}: ") + " ".join(
        f"{r['action']} — {r['explanation']}" for r in recs)
    if out["blocked_actions"]:
        t += (" Contact non autorisé : aucune relance." if _fr(language) else " Contact not permitted: no follow-up.")
    return _answer("NEXT_ACTION", t, {"lead_id": pick[0].id, "recommendations": recs, "blocked": out["blocked_actions"]},
                   [e for r in recs for e in r["evidence"][:1]], "SSI-07 rule engine (recommendations, nothing executed)",
                   out["disclosures"])


async def forecast_inputs(db, tenant) -> Dict[str, Any]:
    """Deterministic forecast features from the tenant's own records (no invented numbers)."""
    from src.backend.models.entities import Lead, Quote, SalesOrder
    now = _utc()
    pipeline = (await db.execute(select(func.coalesce(func.sum(Quote.grand_total_cents), 0)).where(and_(
        Quote.tenant_id == tenant, Quote.status.in_(OPEN_QUOTE))))).scalar_one() / 100
    qualified = (await db.execute(select(func.count()).select_from(Lead).where(and_(
        Lead.tenant_id == tenant, Lead.status == "QUALIFIED")))).scalar_one()
    quotes = (await db.execute(select(Quote.subtotal_cents, Quote.discount_total_cents).where(Quote.tenant_id == tenant))).all()
    disc = [d / s * 100 for s, d in quotes if s]

    async def revenue(start, end):
        v = (await db.execute(select(func.coalesce(func.sum(SalesOrder.grand_total_cents), 0)).where(and_(
            SalesOrder.tenant_id == tenant, SalesOrder.payment_status == "PAID",
            SalesOrder.created_at >= start, SalesOrder.created_at < end)))).scalar_one()
        return v / 100
    prev = await revenue(now - timedelta(days=30), now)
    roll = await revenue(now - timedelta(days=90), now)
    return {"month_index": 1, "month_of_year": now.month, "active_pipeline_mad": float(pipeline), "qualified_leads": int(qualified),
            "avg_discount_pct": round(sum(disc) / len(disc), 2) if disc else 0.0,
            "prev_month_revenue_mad": float(prev), "rolling_3m_revenue_mad": float(roll / 3)}


async def forecast(db, tenant, language, text="", predictor=None):
    feats = await forecast_inputs(db, tenant)
    facts = (f"Pipeline ouvert {feats['active_pipeline_mad']:.2f} MAD, {feats['qualified_leads']} lead(s) qualifié(s), "
             f"CA encaissé sur 30 jours {feats['prev_month_revenue_mad']:.2f} MAD." if _fr(language) else
             f"Open pipeline {feats['active_pipeline_mad']:.2f} MAD, {feats['qualified_leads']} qualified lead(s), "
             f"30-day paid revenue {feats['prev_month_revenue_mad']:.2f} MAD.")
    pred, status = None, "UNCONFIGURED"
    if predictor is not None:
        try:
            pred, status = await predictor(feats), "OK_SYNTHETIC"
        except Exception as exc:  # noqa: BLE001
            status = f"UNAVAILABLE:{type(exc).__name__}"
    if pred and pred.get("predicted_daily_revenue_mad") is not None:
        v = pred["predicted_daily_revenue_mad"]
        t = (f"[MODÈLE SYNTHÉTIQUE — NON VALIDÉ] Le modèle de prévision estime {v:.2f} MAD de CA journalier. {facts}" if _fr(language)
             else f"[SYNTHETIC MODEL — NOT VALIDATED] The forecasting model estimates {v:.2f} MAD daily revenue. {facts}")
    else:
        t = (f"Aucune prévision modèle disponible ({status}). Faits vérifiés : {facts}" if _fr(language)
             else f"No model forecast available ({status}). Verified facts: {facts}")
    return _answer("FORECAST", t, {"inputs": feats, "prediction": pred, "mlops_status": status},
                   [{"source": "quotes"}, {"source": "leads"}, {"source": "sales_orders.payment_status=PAID"}],
                   "model output (if any) quoted verbatim; inputs from authoritative tables",
                   ["Forecast models are trained on SYNTHETIC data and not validated on this tenant's history."])


async def coaching(db, tenant, language, text=""):
    from src.backend.sales_intel import coaching as C
    s = await C.coaching_summary(db, tenant)
    if not s["calls_reviewed"]:
        t = "Aucun appel analysé à revoir." if _fr(language) else "No analysed calls to review."
    else:
        top = list(s["improvement_counts"].items())[:3]
        items = ", ".join(f"{k} ({n})" for k, n in top) or ("aucun point" if _fr(language) else "none")
        ex = s["examples"].get(top[0][0], {}).get("suggestion") if top else None
        t = ((f"Sur {s['calls_reviewed']} appel(s) revus, axes d'amélioration les plus fréquents : {items}."
              + (f" Conseil : {ex}" if ex else "")) if _fr(language) else
             (f"Across {s['calls_reviewed']} reviewed call(s), most frequent improvement areas: {items}."
              + (f" Advice: {ex}" if ex else "")))
    return _answer("COACHING", t, s, [{"source": "coaching.evaluate", "calls": s["calls_reviewed"]}],
                   "rule-based observations with conversation evidence", s["disclosures"])


HANDLERS = {"COACHING": coaching, "TOP_QUALIFIED": top_qualified, "WHY_HOT": why_hot, "OBJECTIONS": objections, "FOLLOW_UPS": follow_ups,
            "QUOTES_AWAITING": quotes_awaiting, "ATTENTION": attention, "LOST_REASONS": lost_reasons,
            "PRODUCT_INTEREST": product_interest, "NEXT_ACTION": next_action, "FORECAST": forecast}


async def answer(db, tenant: str, text: str, language: str = "fr-FR", predictor=None) -> Optional[Dict[str, Any]]:
    intent = classify(text)
    if intent is None:
        return None
    if intent == "FORECAST":
        return await forecast(db, tenant, language, text, predictor=predictor)
    return await HANDLERS[intent](db, tenant, language, text)
