"""
SSI-01 / SSI-04 - versioned methodology library and sales playbooks.

Declarative data, not LLM agents: one SalesStrategyEngine (later SSI) picks techniques per
playbook and dialogue state. Techniques proven for human salespeople are NOT assumed to improve
AI sales performance; every technique carries evidence_status until Selia's own benchmark (SSI-09)
measures it. Source claims are paraphrased; no book passages are reproduced.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Tuple

LIBRARY_VERSION = "1.1.0"

# verified=True: bibliographic details confirmed against an online source on 2026-12-16.
# verified=False: classic reference cited from knowledge; confirm before external publication.
RESEARCH_REFS: Dict[str, Dict[str, object]] = {
    "franke_park_2006": {"cite": "Franke, G. R., & Park, J.-E. (2006). Salesperson adaptive selling behavior and "
        "customer orientation: A meta-analysis. Journal of Marketing Research, 43(4), 693-702.", "verified": True,
        "supports": "adaptive selling tied to objective and subjective performance (human salespeople)"},
    "verbeke_2011": {"cite": "Verbeke, W., Dietz, B., & Verwaal, E. (2011). Drivers of sales performance: a contemporary "
        "meta-analysis. Journal of the Academy of Marketing Science, 39(3), 407-428. doi:10.1007/s11747-010-0211-8",
        "verified": True, "supports": "selling-related knowledge and degree of adaptiveness are the strongest drivers"},
    "tau_bench_2024": {"cite": "Yao, S., Shinn, N., Razavi, P., & Narasimhan, K. (2024/2025). tau-bench: A Benchmark for "
        "Tool-Agent-User Interaction in Real-World Domains. arXiv:2406.12045; ICLR 2025.", "verified": True,
        "supports": "evaluate final database state vs goal state; pass^k reliability metric"},
    "rackham_1988": {"cite": "Rackham, N. (1988). SPIN Selling. McGraw-Hill.", "verified": False,
        "supports": "Situation/Problem/Implication/Need-payoff questioning"},
    "fisher_ury": {"cite": "Fisher, R., & Ury, W. Getting to Yes (Houghton Mifflin, 1981; later eds. with Patton).",
        "verified": False, "supports": "interests over positions, objective criteria, alternatives"},
    "miller_rollnick": {"cite": "Miller, W. R., & Rollnick, S. Motivational Interviewing (OARS micro-skills).",
        "verified": False, "supports": "open questions, affirmations, reflections, summaries"},
    "cialdini": {"cite": "Cialdini, R. B. Influence: Science and Practice.", "verified": False,
        "supports": "ethical use of social proof, reciprocity, consistency; never fabricated scarcity"},
    "dixon_adamson_2011": {"cite": "Dixon, M., & Adamson, B. (2011). The Challenger Sale. Portfolio.", "verified": False,
        "supports": "teach/tailor/take control for complex B2B"},
    "dixon_mckenna_2022": {"cite": "Dixon, M., & McKenna, R. (2022). The JOLT Effect. Portfolio.", "verified": False,
        "supports": "indecision as the main loss; judge, offer recommendation, limit exploration, take risk off"},
    "voss_2016": {"cite": "Voss, C., with Raz, T. (2016). Never Split the Difference. Harper Business.", "verified": False,
        "supports": "tactical empathy, calibrated questions"},
}


@dataclass(frozen=True)
class Technique:
    id: str
    family: str
    purpose: str
    refs: Tuple[str, ...]
    ai_evidence: str = "UNMEASURED"  # becomes MEASURED only after the SSI-09 benchmark
    guardrail: str = ""


TECHNIQUES: Dict[str, Technique] = {t.id: t for t in (
    Technique("oars", "communication", "Open question, affirm, reflect, summarise to keep the customer talking", ("miller_rollnick",)),
    Technique("reflective_listening", "communication", "Restate need/concern before answering", ("miller_rollnick",)),
    Technique("conversational_repair", "communication", "Clarify misheard or ambiguous utterances (ASR errors, code-switching)", ()),
    Technique("spin", "discovery", "Situation, Problem, Implication, Need-payoff questions", ("rackham_1988",),
              guardrail="Cap at one question per turn on voice; no interrogation"),
    Technique("adaptive_selling", "discovery", "Adjust approach to the customer's signals", ("franke_park_2006", "verbeke_2011")),
    Technique("aida", "presentation", "Attention, interest, desire, action framing for short B2C pitches", ()),
    Technique("fab", "presentation", "Feature -> advantage -> benefit tied to a stated need", (),
              guardrail="Benefits only from catalogue facts verified by ClaimVerifier"),
    Technique("ethical_influence", "presentation", "Truthful social proof / reciprocity", ("cialdini",),
              guardrail="No fabricated scarcity, urgency or testimonials"),
    Technique("challenger", "presentation", "Teach a commercial insight, tailor, guide to a decision", ("dixon_adamson_2011",),
              guardrail="B2B enterprise only"),
    Technique("laer", "objection", "Listen, acknowledge, explore, respond", ()),
    Technique("tactical_empathy", "objection", "Label the emotion, then ask a calibrated question", ("voss_2016",)),
    Technique("jolt", "objection", "Reduce indecision: recommend, limit options, lower perceived risk", ("dixon_mckenna_2022",),
              guardrail="Never pressure; honour an explicit refusal immediately"),
    Technique("interest_based_negotiation", "negotiation", "Trade on interests and objective criteria within authorised policy", ("fisher_ury",),
              guardrail="Concessions come only from the deterministic pricing/discount policy service"),
    Technique("bant", "qualification", "Budget, authority, need, timeline", ()),
    Technique("champ", "qualification", "Challenges, authority, money, prioritisation", ()),
    Technique("meddic", "qualification", "Metrics, economic buyer, decision criteria/process, identify pain, champion", ()),
)}


@dataclass(frozen=True)
class Playbook:
    id: str
    version: int
    segment: str            # B2C | B2B
    techniques: Tuple[str, ...]
    qualification_method: str
    max_questions_per_turn: int
    weights: Dict[str, float]


B2C_WEIGHTS = {"purchasing_intent": .30, "need": .20, "budget_compatibility": .20, "timeline": .15,
               "engagement": .10, "product_suitability": .05}
B2B_WEIGHTS = {"purchasing_intent": .20, "need": .20, "budget_compatibility": .15, "timeline": .10,
               "decision_authority": .15, "engagement": .05, "product_suitability": .05, "decision_process": .10}

PLAYBOOKS: Dict[str, Playbook] = {p.id: p for p in (
    # v2 (2026-12-16): JOLT added to B2C playbooks for customer indecision (SSI-02 brief).
    Playbook("b2c_retail", 2, "B2C", ("oars", "reflective_listening", "adaptive_selling", "aida", "fab", "laer", "jolt", "conversational_repair"), "bant", 1, B2C_WEIGHTS),
    Playbook("b2c_consultative", 2, "B2C", ("oars", "reflective_listening", "spin", "adaptive_selling", "fab", "laer", "jolt", "tactical_empathy", "ethical_influence"), "bant", 1, B2C_WEIGHTS),
    Playbook("b2b_smb", 1, "B2B", ("oars", "spin", "adaptive_selling", "fab", "laer", "interest_based_negotiation", "jolt"), "champ", 1, B2B_WEIGHTS),
    Playbook("b2b_enterprise", 1, "B2B", ("oars", "spin", "challenger", "laer", "tactical_empathy", "interest_based_negotiation", "jolt"), "meddic", 1, B2B_WEIGHTS),
    Playbook("customer_retention", 1, "B2C", ("oars", "reflective_listening", "tactical_empathy", "laer", "interest_based_negotiation"), "bant", 1, B2C_WEIGHTS),
)}


def validate_library() -> None:
    """Fail loudly on dangling references or weights that do not sum to 1."""
    for t in TECHNIQUES.values():
        for r in t.refs:
            assert r in RESEARCH_REFS, f"{t.id}: unknown ref {r}"
    for p in PLAYBOOKS.values():
        assert abs(sum(p.weights.values()) - 1.0) < 1e-9, f"{p.id}: weights != 1"
        for tid in p.techniques:
            assert tid in TECHNIQUES, f"{p.id}: unknown technique {tid}"
        assert p.segment == "B2B" or "challenger" not in p.techniques
