import pytest
from src.backend.sales_intel.methodology import PLAYBOOKS, TECHNIQUES, RESEARCH_REFS, validate_library
from src.backend.sales_intel.qualification import Evidence, ProspectQualificationEngine, QualificationConfig, Signal

E = (Evidence(1, "je cherche 20 chaises"),)


def S(v): return Signal(v, E)


def test_library_is_consistent_and_five_playbooks_exist():
    validate_library()
    assert set(PLAYBOOKS) == {"b2c_retail", "b2c_consultative", "b2b_smb", "b2b_enterprise", "customer_retention"}
    assert "challenger" not in PLAYBOOKS["b2c_retail"].techniques
    assert all(t.ai_evidence == "UNMEASURED" for t in TECHNIQUES.values())
    assert RESEARCH_REFS["franke_park_2006"]["verified"] and "Meta" not in RESEARCH_REFS["franke_park_2006"]["cite"].split(":")[0]


def test_unknown_is_not_negative_evidence():
    eng = ProspectQualificationEngine()
    full_known = eng.qualify("b2c_retail", {"purchasing_intent": S(.9), "need": S(.9), "budget_compatibility": S(.9)})
    assert full_known.score == 90.0 and full_known.coverage == 0.7  # .3+.2+.2
    assert set(full_known.missing) == {"timeline", "engagement", "product_suitability"}
    assert full_known.temperature == "HOT" and full_known.commercial_outcome == "NOT_CONFIRMED"


def test_insufficient_evidence_is_unqualified_not_cold():
    r = ProspectQualificationEngine().qualify("b2c_retail", {"engagement": S(.1)})
    assert r.temperature == "UNQUALIFIED" and r.qualification_status == "INSUFFICIENT_EVIDENCE"


def test_signal_without_evidence_is_ignored():
    r = ProspectQualificationEngine().qualify("b2c_retail", {"purchasing_intent": Signal(1.0, ()), "need": S(.5), "budget_compatibility": S(.5), "timeline": S(.5)})
    assert "purchasing_intent" in r.missing and r.purchasing_intent is None


def test_rejection_disqualifies_but_opt_out_only_blocks_contact():
    eng = ProspectQualificationEngine()
    sig = {d: S(1.0) for d in PLAYBOOKS["b2c_retail"].weights}
    assert eng.qualify("b2c_retail", sig, explicit_rejection=True).temperature == "DISQUALIFIED"
    r = eng.qualify("b2c_retail", sig, contact_permission="DENIED")
    # opt-out withdraws contact permission; evidenced intent and qualification are kept (SSI-05 integrity)
    assert r.temperature == "HOT" and r.purchasing_intent == 1.0 and r.contact_permission == "DENIED"
    assert r.follow_up_allowed is False and "no follow-up" in r.explanation


def test_protected_or_out_of_scope_inputs_are_rejected():
    for bad in ("age", "ethnicity", "personality", "sentiment"):
        with pytest.raises(ValueError):
            ProspectQualificationEngine().qualify("b2c_retail", {bad: S(1.0)})


def test_b2b_requires_b2b_dimensions_and_weights_override():
    with pytest.raises(ValueError):
        ProspectQualificationEngine().qualify("b2c_retail", {"decision_authority": S(1.0)})
    r = ProspectQualificationEngine().qualify("b2b_enterprise", {d: S(.8) for d in PLAYBOOKS["b2b_enterprise"].weights})
    assert r.score == 80.0 and r.confidence == "HIGH" and r.coverage == 1.0
    cfg = QualificationConfig(weights={"purchasing_intent": 1.0})
    assert ProspectQualificationEngine(cfg).qualify("b2c_retail", {"purchasing_intent": S(.2)}).score == 20.0


def test_dimensions_are_kept_separate_and_outcome_only_from_authority():
    r = ProspectQualificationEngine().qualify("b2c_retail", {d: S(.9) for d in PLAYBOOKS["b2c_retail"].weights},
                                              crm_lifecycle="OPPORTUNITY", confirmed_outcome="ORDER_PAID")
    assert (r.temperature, r.crm_lifecycle, r.commercial_outcome) == ("HOT", "OPPORTUNITY", "ORDER_PAID")
    assert "NOT a validated conversion" in r.model_note
