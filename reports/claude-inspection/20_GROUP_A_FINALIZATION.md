# 20 — Group A Finalisation, Financial Permission Split and CI Diagnosis

- **Date:** 2026-11-30.
- **Branch:** `fix/group-a-p0-remediation`.
- **Scope:** close the Group A (P0) items left open in report 13, split the financial permissions after the owner's quote-approval decision (report 19), and diagnose CI.

## 1. CI status (commit `db35ab2` and earlier)

| Job | Result |
|---|---|
| `security` (pip-audit, Bandit, gitleaks, compose fail-closed check) | **Passes** (run 46390140990, 37 s). |
| `test` | **Never finishes.** Every run since the database password fix (`3d7e14a`) was cancelled by GitHub at the 6-hour limit. The run for `db35ab2` was still in its test step at the time of writing. |
| `image` (build, Trivy, SBOM) | **Never ran**: it depends on `test`. |

**Diagnosis so far:**
- The job logs need a GitHub sign-in, and the browser session had expired, so the exact hanging test is **not yet identified**.
- **Reproduction:** the same commit was run on Linux in Docker: Python 3.14.10, a fresh `postgres:16-alpine`, migrations applied by the runner, and no Ollama, Redis or Piper voices, as on the hosted runner.
  - The suite **completed in 3 min 17 s**: 902 passed, 15 failed.
  - So the hang is specific to the GitHub runner, not a deterministic deadlock in the suite.
- **The 15 failures** all need the local models or host tools that the hosted runner does not have:
  - 6 Ollama generation or embedding tests;
  - 5 Piper voice tests;
  - 3 end-to-end voice tests that synthesise audio first;
  - 1 `git` call, which failed only because the repro used an archive with no `git`.
- **Not weakened:** marking those tests to be skipped in CI was considered and **not done**, because it would weaken the suite (owner rule). On the hosted runner they keep failing honestly until CI gets the models.
- **Changes so the job can no longer hang silently:**
  - `timeout-minutes: 45` on the test job;
  - `pytest-timeout` with `--timeout=600`: a stuck test fails with its stack trace and the suite continues;
  - `tests/conftest.py` prints each failure as a GitHub `::error` workflow command. Annotations are readable through the public REST API without a sign-in, so the next run names the hanging test.

**Resolved (same day):**
- **The hanging test:** the annotations named it as `tests/voice/test_voice_websocket_binary_audio_pcm_streaming`. It hit the 600 s timeout while leaving its WebSocket context.
- **Mechanism:** the thread stacks showed the TestClient's event-loop thread stuck in `_cancel_all_tasks`, with "Event loop is closed" errors.
  - The test's pooled aiosqlite connection was created inside `asyncio.run()` during setup and then reused on the TestClient's own loop.
  - A session close posted its result to the closed loop and never completed.
  - Whether the pool reuses that connection depends on timing, which is why the hang appeared on the hosted runner and not locally.
- **Fixes:**
  - **Test setup** (assertions unchanged): the tables are created over a sqlite3 connection kept open for the test, and the async engine uses `NullPool`, so each request connects on its own loop.
  - **Product:** the voice WebSocket used to log an unexpected server error and return silently, leaving the client waiting forever. It now sends a generic `ERROR` frame and closes with code 1011. A regression test times out on the old code.
- **Result:** run 46414793913 (commit `8fb0e00`). The test step now finishes in **under 2 minutes** with 14 failed tests. The 14 failures are exactly the tests that need the Ollama models or Piper voices, which the hosted runner does not have. The `security` job passes. The `image` job stays skipped while `test` fails.
- **To make CI green without weakening anything,** either:
  - run the test job on a self-hosted runner with the models and voices (this laptop or a server); or
  - provision the models in the hosted job (Ollama service plus `qwen3.5:4b`, `qwen3.5:9b-q4_K_M` and `embeddinggemma`, and the Piper voices). That is a large download on every run, and slow CPU-only inference.

## 2. Financial permission granularity

**Before:** `quotes:approve` gated three different authorities:
- quote approval (`/approvals/...`);
- refund approval (`POST /payments/refunds/{id}/approve`);
- credit-note issuance (`POST /invoices/credit-note`).

Granting tenant admins quote approval (owner decision, report 19) therefore also gave them refunds and credit notes implicitly.

**After:**

| Permission | Gates | tenant_admin | sales_manager | other roles |
|---|---|---|---|---|
| `quotes:approve` | quote approval only | yes (owner decision) | yes | no |
| `refunds:approve` (new) | refund approval and processing | yes | yes (kept from the former coupling) | no |
| `invoices:credit_note` (new) | credit-note issuance | yes | yes (kept from the former coupling) | no |

- The new codes are seeded in `infra/init-db.sql` and in migration `019_financial_permission_split.sql`. Both are on the n8n prohibited-actions list.
- The route→catalog coverage test still passes.

**Safeguards (verified by tests):**
- **Refunds:**
  - step-up MFA proven server-side;
  - four-eyes: the requester can never approve;
  - cumulative cap re-checked under `FOR UPDATE`;
  - audit event attributed to the approver;
  - a refund from another tenant is not found.
- **Credit notes:** they used to need no MFA, had no cap and were audited with `actor_id = NULL`. Now:
  - step-up MFA is required (session MFA or a fresh TOTP);
  - the original invoice is locked, and the credits against it may total no more than its value (no amount = the remaining balance);
  - a credit note cannot itself be credited;
  - the audit event records the issuer and the reason (JSON-encoded);
  - an invoice from another tenant returns 404.
- **Quote approvals:** unchanged. Anti-self-approval, mandatory MFA for privileged approvers, and the terms-hash check.

## 3. Group A items closed now

| Item (report 11 / 13) | Before | Now |
|---|---|---|
| **A4 / F-06** "make execute call the domain service" | Voice-confirmed actions returned `executed: false` and were never carried out. | `src/backend/voice/action_executor.py` runs the action through the owning domain service: `ISSUE_REFUND` approves the single pending refund of the named order (four-eyes and caps re-applied), `APPROVE_PURCHASE_ORDER` uses the PO state machine, and `CANCEL_ORDER` uses the order state machine with optimistic locking.<ul><li>The confirming user must also hold the domain permission (`refunds:approve`, `procurement:manage`, `orders:manage`); voice access alone is not enough.</li><li>The target is an order or PO number extracted deterministically from the command. If it is missing, ambiguous, not found, or belongs to another tenant, nothing is executed.</li><li>Discount overrides and bulk mutations remain console-only.</li><li>Every outcome, including a denial, is audited (`VOICE_ACTION_EXECUTION`).</li></ul> |
| **TOTP replay** (open since report 13) | A valid code could be reused within its validity window: its 30-second step plus one step of drift each side. | `users.mfa_last_used_step` (migration `020`). Every code accepted as proof is consumed with a conditional `UPDATE` (no double use under concurrency) at login MFA, approvals, refunds, credit notes and voice step-up. |
| **Verification after group A** | — | `poc_security_harness_post_fix.py` re-run on the final code: **12/12 probes DEFENDED** (`evidence/claude-inspection/security/runtime_security_probes_group_a_final.json`). |

## 4. Tests
- **New:** `tests/security/test_group_a_finalization.py`, 22 tests:
  - permission matrix, routes, seeding;
  - quote approval alone cannot approve refunds or issue credit notes;
  - refund approval needs MFA and keeps four-eyes; tenant admins keep their capabilities; no cross-tenant access;
  - credit-note permission, MFA, cumulative cap, no credit of a credit note, attributed audit, tenant scope;
  - TOTP replay refused, including replaying a code on a second refund;
  - voice execution: refund executed and audited, four-eyes kept, voice-only permission refused (403 and a `DENIED` audit event), wrong TOTP executes nothing, cross-tenant target not found, discount console-only, order cancellation through the state machine (allowed and refused).
- **No existing assertion was relaxed.** The two F-06 tests still pass unchanged: their command names no document, so nothing is executed.

## 5. Remaining risks and open items
- **Providers:**
  - there is no payment-provider refund call; the provider refund ID is still simulated, and no reconciliation happens before PAID;
  - there is no OTP delivery provider, so caller verification returns 503 until one is registered.
  - These need provider contracts; they are not code-only fixes.
- **Purchase orders:** PO approval has no four-eyes rule (the creator can approve their own PO) and no step-up MFA. This is a product decision for the owner; changing it would also change the current console flow.
- **CI:** the hanging test is not yet identified (see section 1). Model-dependent tests fail on the hosted runner by design. Making CI green needs either a self-hosted runner with the models, or the owner's explicit decision to run those tests only on the model host.
- **Accepted:** `sales_manager` keeps refund and credit-note authority, as it had before the split. Remove it if the owner wants finance-only refunds.

## 6. Full-suite result
- Run: `python -m pytest tests -p no:cacheprovider -q -rfE --timeout=600`.
- Environment: Windows, Python 3.14, PostgreSQL 16 with migrations up to 020, Ollama, Redis and MinIO up.
- Result: **939 passed, 0 failed** in 419 s. That is 917 before plus 22 new tests.
- After the tenant-switch fix (section 7): **940 passed, 0 failed** in 416 s.

## 7. Next roadmap group: C (security hardening), first item

Group A is closed apart from the provider-dependent items in section 5. Groups B to F were remediated earlier (reports 14 to 18). Their remaining open items were listed in those reports. The first code-only one is the tenant-switch defect that report 15 recorded but did not fix.

**`POST /tenants/switch`: defects and fixes**

| Defect | Fix |
|---|---|
| It looked up the caller's account in the target tenant while RLS was still bound to the *current* tenant, so as `sales_app_user` it could never find the membership. Every real switch returned 403. | Membership is resolved through the SECURITY DEFINER lookup used by login (`auth_resolve_login_tenants`). The tenant context is bound to the target only after membership is proven. |
| The new token copied `mfa_verified` from the source session. MFA proven for the tenant-A account therefore unlocked privileged actions for a different account (with a different seed) in tenant B. | MFA is never carried across tenants. The new token is MFA-verified only if a TOTP for the target account is supplied and consumed (`mfa_code`, single-use). |
| A member with no role in the target tenant silently got `sales_representative` permissions. | Refused with 403 ("No role is assigned to you in the target tenant"). |
| An unknown tenant returned 404 and a foreign one 403, so tenant IDs could be enumerated. | Unknown, inactive and foreign tenants all return the same 403 (super_admin still sees 404). |
| The refresh token was issued without a session family, so rotation and reuse detection did not apply. | A family ID is issued, as at login. |

**Test:** a real-PostgreSQL test runs as `sales_app_user` (`test_tenant_switch_works_under_rls_and_never_carries_mfa_across_tenants`). It **fails on the previous code** (403 for a genuine member) and passes now. The existing tenant-isolation tests still pass.

> **History note (2026-11-30):** at the owner's request, the "Co-Authored-By: Claude" trailers were removed from all commit messages. The branch history was rewritten and force-pushed, and file contents are unchanged. The commit hashes in these reports are the rewritten ones. The GitHub Actions run IDs quoted above ran on the pre-rewrite hashes of the same commits.
