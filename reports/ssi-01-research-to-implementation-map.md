# SSI-01/04/05 — Research-to-Implementation Map (v1.0.0, 2026-12-16)

Code: `src/backend/sales_intel/methodology.py` (library, playbooks), `qualification.py` (engine). Tests: `tests/sales_intel/` (8/8).

## Citation verification
| Source | Status | Correction / note |
|---|---|---|
| Franke & Park (2006), *J. Marketing Research* 43(4), 693–702 | **Verified online** | Published title is "Salesperson adaptive selling behavior and customer orientation: A meta-analysis" (the brief's "Antecedents of…" wording is not the title). Human-salesperson evidence only. |
| Verbeke, Dietz & Verwaal (2011), *JAMS* 39(3), 407–428, doi:10.1007/s11747-010-0211-8 | **Verified online** | Selling-related knowledge (β .28) and adaptiveness (β .27) strongest drivers; human salespeople. |
| Yao et al., τ-bench, arXiv:2406.12045, ICLR 2025 | **Verified online** | Judge by final DB state vs goal; pass^k reliability. Author recommends τ²-bench as successor. |
| Rackham (SPIN), Fisher & Ury, Miller & Rollnick (OARS), Cialdini, Dixon & Adamson, Dixon & McKenna (JOLT), Voss | **NOT re-verified** (`verified: false`) | Cited from knowledge; confirm editions/pages before external publication. Not yet researched: listening-research papers, dialogue-state-tracking/turn-taking papers, lead-scoring systematic reviews (**PLANNED**). |

## Mapping
| Research / method | Implementation | AI-evidence |
|---|---|---|
| Adaptive selling (Franke & Park; Verbeke) | `adaptive_selling` technique in 4 playbooks; future DialogueStateTracker (SSI-02) | UNMEASURED for AI |
| SPIN, OARS, LAER, AIDA, FAB, JOLT, tactical empathy, Challenger | `TECHNIQUES` with guardrails (one question/turn, verified benefits only, no pressure after refusal, Challenger B2B-enterprise only) | UNMEASURED |
| Interest-based negotiation | Technique only *proposes*; concessions must come from the deterministic discount-policy service (AGENTS.md invariant 2) | UNMEASURED |
| BANT / CHAMP / MEDDIC | Playbook `qualification_method`; B2C 6-dimension and B2B 8-dimension weights from the brief (configurable heuristics, **not validated conversion models**) | N/A |
| τ-bench | Design basis for SSI-09 benchmark: final persisted state + repeated-trial reliability | PLANNED |

## Qualification rules implemented
Weighted over **known** dimensions only; coverage reported separately; missing ≠ negative; signals without evidence ignored; whitelist rejects protected/personality/sentiment inputs; coverage < 50% → `UNQUALIFIED` (insufficient evidence, not COLD); explicit rejection or contact opt-out → `DISQUALIFIED`; commercial outcome is `NOT_CONFIRMED` unless an authoritative service supplies it. Six dimensions are separate fields.

## Not done (PLANNED)
SSI-02 dialogue-state tracker and strategy engine wired into `CustomerVoiceAgent`; extraction of signals from transcripts (needs LLM extraction behind schema + evidence quoting); persistence/versioned tenant playbooks with RLS; SSI-06…09; native-speaker/human review of communication quality.
