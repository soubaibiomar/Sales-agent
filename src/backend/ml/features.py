"""
C12 - point-in-time feature construction, temporal splits and transparent heuristics (pure functions).

Lead scoring (binary, label: CONVERTED=1 / DISQUALIFIED=0)
  * The prediction is made LEAD_WINDOW_DAYS after lead creation. Features use only the lead's creation-time
    attributes and the activities logged inside [created_at, created_at + window).
  * Training keeps only leads whose outcome happened AFTER the observation window closed (a lead already decided
    at prediction time would leak its outcome into the features); excluded leads are counted, not hidden.
  * Never used as features (post-outcome / target-leaking): status, CRM `score`, converted_* ids,
    opportunities, quotes, orders, updated_at.
Churn (binary, label: 1 = no qualifying order in the CHURN_HORIZON_DAYS after the snapshot)
  * Rolling monthly snapshots; features use only events strictly before the snapshot.
  * Test = latest complete snapshot; training snapshots end their label window on or before it (no overlap).
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

LEAD_WINDOW_DAYS = 7
LEAD_SOURCES = ("VOICE_SIP", "WHATSAPP", "WEB_CHAT", "EMAIL", "REFERRAL")   # MANUAL is the reference level
LEAD_FEATURES = [
    "activities_in_window", "calls_in_window", "emails_in_window", "meetings_in_window",
    "hours_to_first_activity", "has_email", "has_phone", "has_company",
] + [f"source_{s.lower()}" for s in LEAD_SOURCES]
EXCLUDED_LEAKY_LEAD_COLUMNS = ("status", "score", "converted_account_id", "converted_contact_id",
                               "converted_opportunity_id", "updated_at", "opportunities", "quotes", "orders")

CHURN_HORIZON_DAYS = 60
CHURN_SNAPSHOT_STEP_DAYS = 30
CHURN_MAX_TRAIN_SNAPSHOTS = 12
CHURN_FEATURES = [
    "orders_90d", "revenue_90d_mad", "days_since_last_order", "tenure_days", "revenue_trend_45d_mad",
    "avg_order_value_180d_mad", "support_tickets_90d", "activities_90d",
]
WON_ORDER_STATUSES = ("PAID", "CONFIRMED", "PROCESSING", "SHIPPED", "PARTIALLY_FULFILLED", "FULFILLED",
                      "DELIVERED", "COMPLETED")
TEST_FRACTION = 0.3


def utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def ts(dt: datetime) -> str:
    """Fixed-width UTC ISO timestamp: lexicographic order == chronological order (used for the split check)."""
    return utc(dt).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f+00:00")


# --------------------------------------------------------------------------- lead scoring
def lead_features(lead: Dict[str, Any], activities: Iterable[Dict[str, Any]], window_end: datetime) -> Dict[str, float]:
    created = utc(lead["created_at"])
    acts = sorted((a for a in activities if created <= utc(a["created_at"]) < window_end), key=lambda a: utc(a["created_at"]))
    kinds = [str(a.get("activity_type") or "").upper() for a in acts]
    first = (utc(acts[0]["created_at"]) - created).total_seconds() / 3600.0 if acts else None
    horizon_h = LEAD_WINDOW_DAYS * 24.0
    src = str(lead.get("source") or "MANUAL").upper()
    feats = {
        "activities_in_window": float(len(acts)),
        "calls_in_window": float(sum(k == "CALL" for k in kinds)),
        "emails_in_window": float(sum(k == "EMAIL" for k in kinds)),
        "meetings_in_window": float(sum(k == "MEETING" for k in kinds)),
        "hours_to_first_activity": round(min(first, horizon_h), 3) if first is not None else horizon_h,
        "has_email": 1.0 if lead.get("email") else 0.0,
        "has_phone": 1.0 if lead.get("phone") else 0.0,
        "has_company": 1.0 if lead.get("company_name") else 0.0,
    }
    for s in LEAD_SOURCES:
        feats[f"source_{s.lower()}"] = 1.0 if src == s else 0.0
    return feats


def lead_outcome(lead: Dict[str, Any], converted_at: Optional[datetime]) -> Optional[Tuple[int, datetime]]:
    status = str(lead.get("status") or "").upper()
    if status == "CONVERTED":
        return 1, utc(converted_at or lead["updated_at"])
    if status == "DISQUALIFIED":
        return 0, utc(lead["updated_at"])
    return None


def build_lead_dataset(leads: Sequence[Dict[str, Any]], activities_by_lead: Dict[str, List[Dict[str, Any]]],
                       converted_at: Dict[str, datetime]) -> Dict[str, Any]:
    rows, excluded_open, excluded_early = [], 0, 0
    for lead in leads:
        out = lead_outcome(lead, converted_at.get(lead["id"]))
        if out is None:
            excluded_open += 1
            continue
        label, outcome_at = out
        window_end = utc(lead["created_at"]) + timedelta(days=LEAD_WINDOW_DAYS)
        if outcome_at < window_end:
            excluded_early += 1          # decided before the prediction time: would leak the outcome
            continue
        rows.append({"event_ts": ts(window_end), "label": label,
                     "features": lead_features(lead, activities_by_lead.get(lead["id"], []), window_end)})
    assign_temporal_split(rows)
    return {"feature_names": list(LEAD_FEATURES), "rows": rows,
            "excluded": {"open_leads": excluded_open, "decided_before_prediction_time": excluded_early},
            "excluded_leaky_columns": list(EXCLUDED_LEAKY_LEAD_COLUMNS)}


def assign_temporal_split(rows: List[Dict[str, Any]], test_fraction: float = TEST_FRACTION) -> None:
    """Oldest rows -> train, most recent -> test. The boundary is moved so no timestamp spans both partitions."""
    rows.sort(key=lambda r: r["event_ts"])
    if not rows:
        return
    cut = max(1, int(round(len(rows) * (1 - test_fraction))))
    while 0 < cut < len(rows) and rows[cut]["event_ts"] == rows[cut - 1]["event_ts"]:
        cut += 1
    for i, r in enumerate(rows):
        r["split"] = "train" if i < cut else "test"


# --------------------------------------------------------------------------- churn
def churn_features(account: Dict[str, Any], orders: Sequence[Dict[str, Any]], tickets: Sequence[Dict[str, Any]],
                   activities: Sequence[Dict[str, Any]], at: datetime) -> Dict[str, float]:
    past = [o for o in orders if utc(o["created_at"]) < at]
    def in_days(items, d, key="created_at"):
        return [x for x in items if at - timedelta(days=d) <= utc(x[key]) < at]
    o90, o180 = in_days(past, 90), in_days(past, 180)
    last45 = [o for o in past if at - timedelta(days=45) <= utc(o["created_at"]) < at]
    prev45 = [o for o in past if at - timedelta(days=90) <= utc(o["created_at"]) < at - timedelta(days=45)]
    last_order = max((utc(o["created_at"]) for o in past), default=None)
    amt = lambda xs: sum(int(x["grand_total_cents"] or 0) for x in xs) / 100.0  # noqa: E731
    return {
        "orders_90d": float(len(o90)),
        "revenue_90d_mad": round(amt(o90), 2),
        "days_since_last_order": float((at - last_order).days) if last_order else 365.0,
        "tenure_days": float(max(0, (at - utc(account["created_at"])).days)),
        "revenue_trend_45d_mad": round(amt(last45) - amt(prev45), 2),
        "avg_order_value_180d_mad": round(amt(o180) / len(o180), 2) if o180 else 0.0,
        "support_tickets_90d": float(len(in_days(tickets, 90))),
        "activities_90d": float(len(in_days(activities, 90))),
    }


def churn_snapshots(as_of: datetime) -> Tuple[datetime, List[datetime]]:
    test = as_of - timedelta(days=CHURN_HORIZON_DAYS)
    first_train_k = -(-CHURN_HORIZON_DAYS // CHURN_SNAPSHOT_STEP_DAYS)     # label windows must end <= test snapshot
    train = [test - timedelta(days=CHURN_SNAPSHOT_STEP_DAYS * k)
             for k in range(first_train_k, first_train_k + CHURN_MAX_TRAIN_SNAPSHOTS)]
    return test, train


def build_churn_dataset(accounts: Sequence[Dict[str, Any]], orders_by_acc: Dict[str, List[Dict[str, Any]]],
                        tickets_by_acc: Dict[str, List[Dict[str, Any]]], acts_by_acc: Dict[str, List[Dict[str, Any]]],
                        as_of: datetime, min_observed_days: int) -> Dict[str, Any]:
    test_t, train_ts = churn_snapshots(as_of)
    rows, test_accounts = [], set()
    for split, snaps in (("test", [test_t]), ("train", train_ts)):
        for t in snaps:
            for acc in accounts:
                orders = orders_by_acc.get(acc["id"], [])
                if utc(acc["created_at"]) > t - timedelta(days=min_observed_days):
                    continue                                   # not observed long enough at the snapshot
                if not any(utc(o["created_at"]) < t for o in orders):
                    continue                                   # not an active customer yet
                future = [o for o in orders if t <= utc(o["created_at"]) < t + timedelta(days=CHURN_HORIZON_DAYS)]
                rows.append({"event_ts": ts(t), "split": split, "label": 0 if future else 1,
                             "subject": acc["id"],
                             "features": churn_features(acc, orders, tickets_by_acc.get(acc["id"], []),
                                                        acts_by_acc.get(acc["id"], []), t)})
                if split == "test":
                    test_accounts.add(acc["id"])
    rows.sort(key=lambda r: r["event_ts"])
    return {"feature_names": list(CHURN_FEATURES), "rows": rows, "test_snapshot": ts(test_t),
            "train_snapshots": [ts(t) for t in train_ts], "eligible_accounts_at_test_snapshot": len(test_accounts)}


# --------------------------------------------------------------------------- dataset hash (mirrors the serving side)
def canonical_dataset_sha256(feature_names: List[str], rows: List[Dict[str, Any]]) -> str:
    """Must stay byte-identical to selia_commercial_ml.trainer.canonical_dataset_sha256 (contract test)."""
    canon = [{"event_ts": r["event_ts"], "split": r["split"], "label": int(r["label"]),
              "features": [round(float(r["features"][f]), 6) for f in feature_names]} for r in rows]
    canon.sort(key=lambda r: (r["event_ts"], json.dumps(r["features"]), r["label"]))
    payload = json.dumps({"feature_names": feature_names, "rows": canon}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def class_balance(rows: Sequence[Dict[str, Any]]) -> Dict[str, int]:
    pos = sum(int(r["label"]) for r in rows)
    return {"positive": pos, "negative": len(rows) - pos}


# --------------------------------------------------------------------------- transparent heuristics (fallback)
def heuristic_lead_score(f: Dict[str, float]) -> Dict[str, Any]:
    """Rule points, NOT a probability. Used only when no tenant-trained champion is promoted."""
    pts = {
        "activities_in_window": min(40.0, 8.0 * f["activities_in_window"]),
        "has_email": 10.0 * f["has_email"], "has_phone": 10.0 * f["has_phone"], "has_company": 10.0 * f["has_company"],
        "source_referral": 15.0 * f["source_referral"],
        "hours_to_first_activity": 15.0 if f["hours_to_first_activity"] < 24 else 8.0 if f["hours_to_first_activity"] < 72 else 0.0,
    }
    return _heuristic(pts, f)


def heuristic_churn_score(f: Dict[str, float]) -> Dict[str, Any]:
    pts = {
        "days_since_last_order": 50.0 if f["days_since_last_order"] >= CHURN_HORIZON_DAYS else 0.0,
        "orders_90d": 20.0 if f["orders_90d"] == 0 else 0.0,
        "revenue_trend_45d_mad": 15.0 if f["revenue_trend_45d_mad"] < 0 else 0.0,
        "support_tickets_90d": 15.0 if f["support_tickets_90d"] >= 2 else 0.0,
    }
    return _heuristic(pts, f)


def _heuristic(pts: Dict[str, float], f: Dict[str, float]) -> Dict[str, Any]:
    drivers = sorted(({"feature": k, "value": f.get(k), "direction": "positive", "points": v}
                      for k, v in pts.items() if v), key=lambda d: -d["points"])
    return {"heuristic_score": min(100.0, sum(pts.values())),
            "explanation": {"method": "transparent rule points (0-100, not a probability)", "drivers": drivers[:5]}}
