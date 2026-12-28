"""
SSI-05 - explainable prospect qualification (deterministic, no LLM authority).

Separates six dimensions that must never be conflated: purchasing intent, qualification status,
prospect temperature, CRM lifecycle, contact permission, actual commercial outcome.
Unknown stays unknown: a missing dimension is excluded from the score (renormalised) and lowers
evidence COVERAGE instead; it is never treated as negative evidence. Every known signal must cite
conversation evidence or it is ignored. Inputs outside the whitelist (e.g. protected attributes,
personality, raw sentiment) are rejected.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Mapping, Optional, Sequence

from src.backend.sales_intel.methodology import PLAYBOOKS

TEMPERATURES = ("HOT", "WARM", "COLD", "UNQUALIFIED", "DISQUALIFIED")


@dataclass(frozen=True)
class Evidence:
    turn_index: int
    excerpt: str  # already PII-redacted transcript text


@dataclass(frozen=True)
class Signal:
    value: float  # 0..1 strength of the dimension as evidenced
    evidence: Sequence[Evidence]


@dataclass
class QualificationConfig:
    hot_threshold: float = 70.0
    warm_threshold: float = 45.0
    min_coverage: float = 0.5      # below this the prospect is UNQUALIFIED (insufficient evidence)
    weights: Optional[Dict[str, float]] = None  # tenant/manager override


@dataclass
class QualificationResult:
    temperature: str
    score: Optional[float]               # 0-100 over known dimensions; None if nothing known
    coverage: float                       # share of total weight that has evidence
    confidence: str                       # LOW | MEDIUM | HIGH (from coverage and evidence count)
    purchasing_intent: Optional[float]
    qualification_status: str             # QUALIFIED | PARTIAL | INSUFFICIENT_EVIDENCE | DISQUALIFIED
    crm_lifecycle: str
    contact_permission: str               # GRANTED | DENIED | UNKNOWN
    commercial_outcome: str               # only an authoritative service may set a confirmed outcome
    contributions: List[Dict[str, object]] = field(default_factory=list)
    missing: List[str] = field(default_factory=list)
    explanation: str = ""
    playbook_id: str = ""
    playbook_version: int = 0
    follow_up_allowed: bool = True       # contact permission, independent of qualification
    model_note: str = "Heuristic conversation score; NOT a validated conversion probability."


class ProspectQualificationEngine:
    def __init__(self, config: Optional[QualificationConfig] = None) -> None:
        self.config = config or QualificationConfig()

    def qualify(self, playbook_id: str, signals: Mapping[str, Signal], *,
                explicit_rejection: bool = False, contact_permission: str = "UNKNOWN",
                crm_lifecycle: str = "LEAD", confirmed_outcome: Optional[str] = None) -> QualificationResult:
        pb = PLAYBOOKS[playbook_id]
        weights = dict(self.config.weights or pb.weights)
        unknown_dims = set(signals) - set(weights)
        if unknown_dims:
            raise ValueError(f"signals outside the allowed qualification dimensions: {sorted(unknown_dims)}")
        total_w = sum(weights.values())
        contributions, missing, known_w, acc = [], [], 0.0, 0.0
        for dim, w in weights.items():
            sig = signals.get(dim)
            if sig is None or not sig.evidence or not (0.0 <= sig.value <= 1.0):
                missing.append(dim)  # unevidenced or invalid -> unknown, not negative
                continue
            known_w += w
            acc += w * sig.value
            contributions.append({"dimension": dim, "value": sig.value, "weight": w,
                                  "points": round(100 * w * sig.value / 1.0, 1),
                                  "evidence": [{"turn": e.turn_index, "excerpt": e.excerpt} for e in sig.evidence]})
        coverage = round(known_w / total_w, 3) if total_w else 0.0
        score = round(100 * acc / known_w, 1) if known_w else None
        n_ev = sum(len(c["evidence"]) for c in contributions)
        confidence = "HIGH" if coverage >= .8 and n_ev >= 5 else "MEDIUM" if coverage >= .5 else "LOW"
        intent = signals["purchasing_intent"].value if "purchasing_intent" in signals and signals["purchasing_intent"].evidence else None

        # An explicit refusal is genuine absence of purchase intent -> DISQUALIFIED. An opt-out only
        # withdraws CONTACT permission: it blocks follow-up but does not erase evidenced intent or fit.
        if explicit_rejection:
            temp, status = "DISQUALIFIED", "DISQUALIFIED"
            why = "explicit rejection"
        elif score is None or coverage < self.config.min_coverage:
            temp, status = "UNQUALIFIED", "INSUFFICIENT_EVIDENCE"
            why = f"evidence coverage {coverage:.0%} is below the {self.config.min_coverage:.0%} needed to classify"
        else:
            temp = "HOT" if score >= self.config.hot_threshold else "WARM" if score >= self.config.warm_threshold else "COLD"
            status = "QUALIFIED" if coverage >= .8 else "PARTIAL"
            why = f"score {score} over known dimensions with {coverage:.0%} evidence coverage"
        return QualificationResult(
            temperature=temp, score=score, coverage=coverage, confidence=confidence, purchasing_intent=intent,
            qualification_status=status, crm_lifecycle=crm_lifecycle, contact_permission=contact_permission,
            commercial_outcome=confirmed_outcome or "NOT_CONFIRMED", contributions=contributions, missing=missing,
            explanation=f"{temp}: {why}. Unknown dimensions ({', '.join(missing) or 'none'}) were not counted against the prospect."
                        + (" Contact permission DENIED: no follow-up allowed (qualification kept)." if contact_permission == "DENIED" else ""),
            playbook_id=pb.id, playbook_version=pb.version, follow_up_allowed=contact_permission != "DENIED")
