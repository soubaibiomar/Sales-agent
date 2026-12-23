# C14 — Engineering Acceptance, Reliability Hardening, Isolated DR & Outage Drills

**Date:** 2026-12-19, re-measured on the final code 2026-12-22 · **Base:** `af42cbc` · **Commit:** `5ec63dd` on `feat/selia-commercial-production`
**Verdict:** **PARTIAL (Local Lab).** The four carry-overs are fixed, and every pre-declared threshold passes on the
final code: HTTP load, LLM, voice bridge, 30-minute soak, isolated DR and all four outage drills. All 1,184 Python and
51 frontend tests pass. The verdict stays PARTIAL because of spoken SSI-08: PASS in English, PARTIAL in French, and
FAIL in Arabic and Darija, where the intent classifier has no Arabic patterns.

Thresholds were written to `evidence/commercial/c14_engineering_acceptance/declared_thresholds.json` before any run
and were not changed afterwards.

## Hardware and conditions (every measurement)

| Item | Value |
|---|---|
| Host | Windows 11 Home laptop, i7-13620H (10C/16T), 15.8 GB RAM, RTX 4060 Laptop 8 GB |
| Contention (2026-12-22) | `kind` cluster (protected) and an idle `call-center-analysis` stack running; another project's short test runs came and went; MaintiDoc stopped with owner approval. Free RAM is recorded in each evidence file |
| Backend | One uvicorn process (production FastAPI app), `ENVIRONMENT=development`, rate limiter `fail_closed` |
| Data | Dev PostgreSQL 16 as `sales_app_user` (FORCE RLS), dev Redis, disposable fixture tenants removed after each run |
| Load generator | Same host. Threads × keep-alive sync httpx clients (see "generator defect" below) |

## 1. Track A — carry-overs

| Item | Change | Proof |
|---|---|---|
| AudioSocket per-turn deadline | `AUDIOSOCKET_TURN_TIMEOUT_SECONDS` (default 18 s) wraps the turn handler and each streamed reply chunk. On timeout the hung task is cancelled, keep-alive continues, a localized prompt ("répétez / repeat / أعد / عاود … or press 0") is played in the locked language, and `salesai_voice_turn_timeouts_total` is incremented. Prompts are pre-synthesized at startup. | `tests/voice/test_c14_audiosocket_turn_deadline.py` 4/4. **Live drill:** a hung model runtime (TCP accept, no reply) got the fallback at **18.01 s**, max keep-alive gap **0.56 s**, next turn answered, metric +1, no leftover task |
| Refund outside the row lock | `approve_and_process_refund` is now three-phase. (1) Lock, MFA, four-eyes and ceiling check; mark `SUBMITTING` (counted against the ceiling); **commit**. (2) Provider call with the idempotency key `refund-{id}` and no transaction open. (3) Re-lock (fresh read) and finalize COMPLETED / PROCESSING / FAILED. A retryable or ambiguous error leaves `SUBMITTING`, resumed with the same key, and the gateway reconciles by lookup. A refusal is committed as `FAILED` with a `REFUND_FAILED` audit row before the error is returned (see defect 5). The webhook also matches `SUBMITTING` refunds by `selia_ref`. | `tests/integrations/test_c14_refund_two_phase.py` 7/7 on real PG. Two approvals racing for one ceiling → exactly 1 provider refund, 1 refused. During a 2 s provider call another connection took the order and refund locks with `NOWAIT`. A double approval of the same refund → 1 provider refund, 1 ledger row. A webhook overtaking phase 3 → completed once. A refused refund is durably `FAILED` and frees the ceiling. A timeout is reconciled by provider lookup without a second refund. An unknown outcome (400 or 409 after an ambiguous first attempt) stays reserved |
| DLQ audit PII | Dead-letter `audit_logs` (hash-chained, immutable) now hold `recipient_masked` (`***4567`, `A***@client.ma`) plus `recipient_hmac`: HMAC-SHA256 keyed by a label-derived key from `INTEGRATION_SECRET_KEY`, tenant-scoped. The error text is redacted. | `tests/integrations/test_c14_dlq_pii.py` 2/2. A whole-row scan of `audit_logs` (`row_to_json`) for the tenant finds no phone digits and no e-mail |
| Spoken Manager Copilot (SSI-08) | `/voice/copilot/command` now really transcribes `audio_base64` (WAV or PCM16; 30 s cap; CPU Whisper; 400/413/422/503 errors with no internal detail). Before, audio was ignored and a default revenue question ran. Optional `language` hint; response carries `transcript*`. | `tests/voice/test_c14_copilot_audio_command.py` 2/2, plus the live harness below |

**Spoken SSI-08 (11 intents × 5 languages, real Piper audio → real HTTP → server Whisper `small` int8 CPU):**

| Language | Intent matches | Mean WER | Latency p50 | Verdict |
|---|---|---|---|---|
| en-US | 11/11 | 0.00 | 1.4 s | **PASS** |
| fr-FR | 9/11 | 0.14 | 1.5 s | **PARTIAL**: "Quels devis attendent" heard as "Quelle devia tente", "Pourquoi avons-nous perdu" heard as "Pourquoi vous nous perdez". 10/11 on 2026-12-19: Piper audio varies between runs |
| ar-MA | 0/11 | 0.15 | 1.7 s | **FAIL**: ASR is good, but the SSI-08 classifier has French/English patterns only |
| ary-Arab | 0/11 | 0.52 | 1.7 s | **FAIL**: same classifier gap; Darija read by the `ar_JO` (Levantine/MSA) voice, not native |
| ary-Latn | 4/11 | 1.05 | 1.4 s | **NOT TESTED**: no Arabizi TTS voice (read by the French voice) |

The audio is synthetic, clean and single-speaker, so these are upper bounds, not field accuracy. No LLM is on this
path. Rerun on 2026-12-22 on the final code. Evidence: `spoken_copilot_ssi08.json`.

## 2. Track B — load, LLM, voice

**Generator defect found and fixed first.** httpx's `AsyncClient` on Windows saturated at about 60–180 req/s, and
throughput *fell* as concurrency rose, even against a bare FastAPI app on either event loop. With 50 threads ×
sync clients the same bare app does about 1,700 req/s. The first load run, which used the async client, was
discarded as invalid.

| Track | Workload | Result | Threshold | Verdict |
|---|---|---|---|---|
| Cold start | first 50 sequential authenticated reads | first 243.2 ms, p50 14.8 ms, p95 20.1 ms | recorded only | — |
| HTTP read | `GET /crm/accounts` (50 rows, JWT + revocation lookup + Redis limiter + RLS), 20 users, 60 s | **121.5 rps**, p50 158 / p95 **217** / p99 262 ms, 0 errors (7,301 req) | p95 ≤ 250, p99 ≤ 500, ≥ 50 rps, err ≤ 1 % | **PASS** |
| HTTP write | `POST /crm/accounts`, 10 users, 60 s | **127.9 rps**, p50 74 / p95 109 / p99 149 ms, 0 errors (7,682 req) | p95 ≤ 400, p99 ≤ 800, ≥ 20 rps | **PASS** |
| Liveness | `GET /health`, 50 users, 30 s | **2,096 rps**, p95 46 ms, 0 errors of 62,902 (the generator used 117 % of one core) | p95 ≤ 100 | **PASS** |
| LLM | `qwen3.5:4b`, 1 generation at a time, 5 prompts | warm TTFT p50 **417 ms**, **64.2 tok/s** mean; cold load 7.4 s; 4.97 GB VRAM; unloaded afterwards | TTFT ≤ 1,500 ms, ≥ 20 tok/s | **PASS** |
| Voice bridge | 20 concurrent AudioSocket calls × 3 turns, fixed reply | turn reply p95 **71 ms**, max frame gap 0.57 s, 0 failed calls | p95 ≤ 1,500 ms, gap < 1 s | **PASS** (bridge only: ASR/LLM/TTS excluded) |

**Three HTTP load runs exist, and all are disclosed.** The outcome depends on what else the laptop is doing:

| Run | Conditions | Read p95 | Verdict |
|---|---|---|---|
| 2026-12-19 | Academic MLOps stack running, 205–1,689 MB free RAM | 262 ms | FAIL (+12 ms); one undiagnosed write 503 |
| 2026-12-21 (`load_contended_run_20261221.json`) | Another project's QA run; Docker VM in full memory stall about half the time | 916 ms, 29 % errors (Redis limiter timeouts, fail-closed) | FAIL, not a valid measurement of the backend |
| 2026-12-22 (`load.json`, final code) | MaintiDoc stopped with owner approval, 2.3 GB free at start | **217 ms** | **PASS** |

The margin on read p95 is about 13 % on a quiet host and disappears under memory contention, so this is a pass for
the lab, not proof of production headroom. The thresholds were never changed.

Read throughput is one CPU-bound Python process: about 11 ms of serial work per request (JWT verification,
revocation lookup, RLS query, serializing 50 rows). The obvious lever is more uvicorn workers, which C15 should
measure on the production compose stack (Linux containers), not on Windows-native Python.

The Nov-19 Step 12 figures (14,398 "RPS" from in-process calls; 5.8 tok/s marked PASS) are superseded.
`scripts/benchmark_full_platform_load.py` now enforces its declared targets (tok/s and RPS included), labels its
in-process scopes, and reports `FAIL` instead of `DEGRADED`. `reports/step-12-report.md` carries a superseded banner.

## 3. Track B — 30-minute soak

**PASS** (`soak.json`, 2026-12-22, 59 samples at 30 s intervals; free RAM 23–2,490 MB during the run). Workload: paced at about
15 req/s (70 % reads, 20 % account writes, 10 % EMAIL notifications through the PostgreSQL outbox relayed by the real
worker process; EMAIL provider in simulator mode, so no network send).

| Measure | Observed | Threshold |
|---|---|---|
| Requests / error rate | 27,001 / **0.081 %** (17 × 503, 5 × 401, explained below) | ≤ 1 % |
| Latency | p50 16.0 / p95 37.3 / p99 163 ms | recorded |
| Backend RSS | 144.8 → 164.5 MB; growth after warm-up **+3.1 MB** | ≤ 150 MB |
| Backend handles | 229 → 269; growth after warm-up **+39** | ≤ 300 |
| Worker RSS | 88.6 → 106.0 MB, max 116.5 | recorded |
| PostgreSQL app connections | max **17** | ≤ 30 |
| Outbox | 2,697 relayed (all `SIMULATED`), backlog max 9, oldest pending max **7.1 s**, **0** stuck leases, 0 dead letters, 0 left at the end | backlog ≤ 200, lag ≤ 120 s, 0 stuck |
| Ollama | container up throughout | recorded |
| `/ready` | 200 in every sample | — |

**The errors, now that failures are recorded:**
- **17 × 503** in one burst of about 3 s (14:32:12–14:32:14 UTC). Redis did not answer within the limiter's 0.5 s
  timeout, so requests were refused as designed (`fail_closed`). The next sample was normal. What stalled Redis is
  **not determined**: its log and Docker events show nothing, and other projects were active on the host.
- **5 × 401** in the last seconds: "Token has expired". The soak uses one 30-minute token for a 30-minute run, so this
  is the harness, not the backend. The three captured samples say so; it very likely explains the three 401s of the
  2026-12-19 soak as well.

The first soak attempt (2026-12-19) was stopped after about 1 minute: it exposed defect 3 in section 5 (every notification send
returned 500 under RLS). The full run on 2026-12-19 after that fix also passed.

## 4. Track C — isolated encrypted DR and outage drills

**DR (`scripts/c14/dr_isolated_restore_drill.py`) — PASS.**
- **Backup:** AES-256-GCM (SAIBK2) via `pg_backup.py` with an ephemeral in-memory key; 581 KB; 96 tables; PG 16.15.
- **Restore:** into a new `postgres:16-alpine` container on a free local port (separate container and data directory).
- **Verification:**
  - 0 row-count mismatches over 1,591 rows.
  - Migration 024–028 signature objects present.
  - 90 FORCE-RLS tables, 90 policies and 241 functions, all equal to the source.
  - The 25-row marker checksum is equal.
  - As `sales_app_user`: 0 marker rows visible without a tenant binding, 25 with it, 0 rows of other tenants.
  - A wrong key, a tampered file and a truncated file are all refused.
- **RTO:** **5.43 s** (backup 0.40 + container 2.14 + decrypt/restore 2.62 + verify 0.26). This is a small dev
  database; the figure does not extrapolate to production volume.
- **RPO is not measured.** There is no WAL archiving or PITR, so RPO equals the backup interval: hourly by design in
  the runbook, but **no schedule is installed on this host**. The legacy `dr_backup_restore_drill.py` no longer
  hard-codes `rpo_measured_seconds: 0.0`.
- **Cleanup:** container removed, backup files deleted, 0 marker rows left.
- **First attempt on 2026-12-22 failed:** another project's test database held the fixed port 55432. The drill now
  picks a free port, removes the container even when `docker run` fails, and no longer puts the throwaway database
  password on a command line that could be echoed in an error. A forced port conflict confirmed all three.

**Outage drills (`scripts/c14/outage_drills.py`, `/ready` polled every 0.25 s) — 4/4 PASS.**

| Drill | `/ready` → 503 | Authenticated API during the outage | `/ready` → 200 after restart | After recovery |
|---|---|---|---|---|
| PostgreSQL stop/start | 3.01 s | client ReadTimeout (8 s): requests hang, they are not refused | 0.36 s (0.52 s from `docker start`) | read 200, write 201 |
| Redis stop/start | 1.03 s | **503** (fail_closed) | 0.04 s (0.21 s from `docker start`) | 200 |
| Ollama hang (hung TCP runtime; shared container untouched) | stays **200**, Ollama `DOWN` (optional by design), answered in 2.0 s | AudioSocket fallback at 18.01 s, call kept, next turn answered | — | — |
| Provider outage (C13 wire lab: sustained 503 → breaker → DLQ → redrive; 429 Retry-After; half-open) | not a readiness dependency | 3/3 tests pass in 7.0 s, no duplicate side effects | — | — |

## 5. Defects found by C14 and fixed

1. **Redis unreachable from the backend on Windows (`localhost`).** `redis://localhost` tries `::1` first, and Docker
   publishes Redis on IPv4 only, so every connect stalled about 2 s. The limiter's 0.5 s connect timeout never
   succeeded: under `fail_closed` every request would be refused, and under `local_strict` (the dev default) it
   silently fell back to per-process counters. The default and `.env.example` now use `127.0.0.1`.
2. **`/ready` ignored Redis.** It is now a readiness dependency, required when the rate-limit policy is `fail_closed`
   (`tests/security/test_group_f_regressions.py`).
3. **Commit-then-refresh under RLS (found by the soak).** The tenant GUC is transaction-local, so 8 endpoints that
   `commit()` then `refresh()` ran the refresh with no tenant bound. FORCE RLS hid the row and the request failed
   with 500; every `POST /notifications/send` failed on PostgreSQL. SQLite tests could not see this.
   `get_db_session` now re-binds the verified tenant at every transaction start (`after_begin`).
   `tests/integrations/test_c14_session_rls_rebind.py` fails on the old code and passes with the fix.
4. **Spoken copilot audio was ignored** (see Track A).
5. **A refused refund was never recorded.** `FAILED` was set and then an error raised, so the request rolled back: the
   refund stayed `SUBMITTING` and kept blocking the order's refund ceiling. The refusal is now committed first.
   Resuming a refund whose earlier outcome is unknown asks the provider before it can be marked `FAILED`, because
   freeing the ceiling too early could allow a second refund. The new test fails on the old code.
6. **Backup, restore and outage scripts named containers that no longer exist** after the canonical Docker rename.
   Names now default to `selia-postgres` / `selia-redis` and can be overridden with `SELIA_PG_CONTAINER` /
   `SELIA_REDIS_CONTAINER`.
7. **The load benchmark could not be shown to fail.** `tests/unit/test_c14_benchmark_verdict.py` now proves that runs
   below target report `FAIL` and exit non-zero.

## 6. Verification counts (2026-12-22, final code)

| Check | Result |
|---|---|
| Python: `pytest` over `tests/{security,unit,voice,analytics,sales_intel,integrations,notifications,contract,ml}` and `tests/step01/test_repo_hygiene.py` | **PASS**: 1,184 passed, 0 failed, 0 skipped |
| — per suite | security 724, sales_intel 131, voice 110, unit 94, contract 44, analytics 29, integrations 28, ml 15, notifications 5, repo hygiene 4 |
| Frontend: `node --test tests/frontend/test_*.mjs` | **PASS**: 51 passed, 0 failed, exit 0 |
| Secrets: `zricethezav/gitleaks:v8.30.1 dir`, `--network none`, all changed and new files | **PASS**: no leaks, exit 0 |

The first security run had 5 setup errors (the `selia-minio` container was stopped) and 1 failure: the voice suite ran
in parallel, and model leases are counted across processes in one shared file. With MinIO up and the suite run alone,
all 724 passed. The suites need PostgreSQL, Redis, MinIO and Ollama running, and voice must not run beside security.

## 7. Open items

- HTTP read p95 has little headroom and fails under memory contention: measure multi-worker throughput on the Linux
  compose stack in C15.
- One HTTP 402 from a payment provider opens the circuit breaker for that provider, because the shared client treats
  402 like a credentials error. Observed while writing the refund tests; fixed in C15 (`4a57544`).
- SSI-08 Arabic and Darija intent patterns are missing from `sales_intel/sales_analytics.py`. Tuning them needs
  phrases from real managers, not this harness's own scripts.
- No Darija or Arabizi TTS voice; no field (human, noisy) ASR measurement.
- No backup schedule installed; no WAL/PITR (RPO unbounded on this host).
- During a PostgreSQL outage, authenticated requests hang until the client times out instead of failing fast.
- While Redis takes longer than 0.5 s to answer, rate-limited API requests are refused (`fail_closed`). That is the
  intended security choice, but production should alert on it.
- The single write 503 of the 2026-12-19 load run was never diagnosed; it did not recur.
