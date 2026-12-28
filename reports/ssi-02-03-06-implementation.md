# SSI-02 / SSI-03 / SSI-05 integration / SSI-06 — Implementation Report (2026-12-16)

Branch `feat/selia-commercial-production`. Verification classes are kept separate: **HERMETIC** (unit),
**BACKEND INTEGRATION** (real agent + real domain services on in-memory SQLite, LLM stubbed),
**LIVE MODEL** (local `qwen3.5:4b`), **TELEPHONE ACCEPTANCE** (genuine SIP/WebSocket).

## What was built
| Component | File | Notes |
|---|---|---|
| Dialogue State Tracker (SSI-02) | `src/backend/sales_intel/dialogue_state.py` | 10 scalar + 7 list slots, each `EXPLICIT / INFERRED / UNKNOWN` with redacted evidence; corrections keep history, contradictions flagged; bounded; tenant/session-bound (`StateIsolationError`); FR/EN/AR/Darija/Arabizi lexicons; **zero LLM calls** |
| Strategy engine + composer (SSI-02/03) | `src/backend/sales_intel/strategy.py` | One technique per turn from the playbook: SPIN/OARS discovery (1 question, 2-turn cooldown per slot), LAER price objection, tactical empathy, JOLT indecision, interest-based negotiation, FAB/AIDA recommendation, closing, graceful termination; rotating acknowledgements; strategy guidance injected into the LLM prompt for fall-through turns (`src/ai/agents/base.py`) |
| Agent integration (SSI-03, SSI-05) | `src/backend/sales_intel/sales_turn.py`, `customer_agent.py` | Wraps the existing agent: injection guard first, then state → strategy → deterministic authoritative response **or** the unchanged core paths (quotes, orders, escalation, catalogue, supervisor). Provisional qualification every turn; state persisted in `VoiceSession.metadata_json` |
| Post-call (SSI-06) | `src/backend/sales_intel/post_call.py` | Saga `VOICE_POST_CALL_ANALYSIS` on the existing `WorkflowEngine`, idempotency key `postcall:<session>`; deterministic report; lead upsert by tenant+caller; one follow-up `Activity` per call; opt-out → `DISQUALIFIED` + `do_not_contact`, no task; quotes re-read from `quotes` table; never `CLOSED_WON`. Triggers: `/end`, handoff route, AudioSocket hangup/disconnect (`on_call_end`), recovery sweep for crashed/abandoned sessions |

Authority rules kept: discounts only from `PricingService` (agent says so; requests become `DISCOUNT_REVIEW` follow-ups); closing reuses PricingService → explicit confirmation → `QuotationService`; prices returned in `verified_prices` for ClaimVerifier; competitor/warranty/spec questions are deferred to a human rather than answered.

## Results
- **BACKEND INTEGRATION — 29/29 PASS** (`tests/sales_intel/`): all 12 requested scenarios (interested, price objection, undecided, purchase intent, refusal, opt-out, unknown budget, correction, B2B process, unauthorised discount, successful quotation, handoff, interrupted call) + one-lead-per-caller dedup, tenant isolation, no repeated questions, multilingual detection (EN, Darija Arabic script, Arabizi, MSA).
- **LIVE MODEL (qwen3.5:4b, 4 conversations, 12 turns)** — `evidence/commercial/ssi_live_qwen_eval.json`: deterministic SSI turns 2–15 ms; LLM fall-through turns 20.7–33.6 s under host VRAM contention (other projects held ~5.2 GB of 8 GB). Quote of 2 units created and persisted end-to-end.
- **SSI layer overhead (CPU microbenchmark, n=1600):** p50 0.16 ms, p95 0.22 ms, p99 0.27 ms (tracker + strategy + qualification). Per-turn DB cost (catalogue snapshot + state load/save) is reported per turn in `sales_intelligence.overhead_ms`.
- **TELEPHONE ACCEPTANCE: PASS (superseded, 2026-12-16)** — genuine SIP (Asterisk) and Voice WebSocket runs of 10 SSI scenarios with spoken input; see `reports/ssi-07-08-09-implementation.md`.

## Findings (honest)
1. ~~Pre-existing LLM fall-through quality is weak~~ — **fixed in `5ad4ef4`**: role identity, strategy-guided structured responder, response-language enforcement for Darija, and non-empty localized OutputGuard fallbacks (see `reports/ssi-07-08-09-implementation.md`). Originally observed: generic/role-confused replies, Darija answered in French, empty fallback after a blocked ungrounded price.
2. Bug fixed during this work: quote quantity parsed from the SKU (`PANEL-400` → "400"); product matcher too loose; JSON state not persisted on in-place mutation (`flag_modified`); `panne` matching `panneau`.
3. Recommendation tie-break between equally matching products is catalogue order (no invented "best" product).
4. Extraction precision/recall is now measured by the SSI-09 benchmark (205 scenarios); Darija/Arabizi lexicons still need native review.

## Not done / next
Done since: SSI-04 persisted playbooks, optional non-authoritative LLM post-call narrative, genuine SIP/WS acceptance, SSI-07/08/09 (`reports/ssi-07-08-09-implementation.md`). Still open: cross-sell (no product-relation data — only same-category upsell).
