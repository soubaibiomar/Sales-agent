# Selia: Final Release Acceptance (C15)

**Assessed:** 2026-12-22 · **Release:** `selia/sales-ai-platform:73c5143` · **Commit:** `73c5143a03fa6438ddbbb84e7790a10bb5dd23ae`

> This report replaces the 2026-11-19 document "ACCEPTED & APPROVED FOR PRODUCTION DEPLOYMENT". That approval is
> **withdrawn**: its "82/82 controls verified", "RPO 0.00 s" and five role sign-offs were not backed by evidence.

## Verdict

| Question | Verdict |
|---|---|
| Can this release be built, tested, deployed, backed up and rolled back on this machine? | **PASS** |
| Is it ready for an incident on this machine? | **PARTIAL**: the response works with the corrected runbook, but nobody is alerted |
| **Local production qualification overall** | **PARTIAL** |
| **Public production, real customers, real payments** | **NOT APPROVED** |

No person has signed this release. The owner's decision is still open.

## What was qualified

| Area | Verdict | Result | Evidence |
|---|---|---|---|
| Local pipeline | **PASS** | 21/21 stages; 1,361 tests passed, 0 failed, 0 skipped; 52/52 staging checks | `evidence/local-pipeline/20261222T163745Z-73c5143/summary.md` |
| Vulnerability scan of the image | **PASS** (gate) | 0 HIGH or CRITICAL findings that have a fix. **53 HIGH findings (16 CVEs) in Debian base packages have no fix yet** | `trivy_summary.json` |
| Software inventory (SBOM) | **PASS** | SPDX 2.3, 149 packages | `sbom.spdx.json` |
| Release signature | **PASS** (local lab) | `RELEASE_MANIFEST.json` signed and verified with OpenSSL 3.5.7. It shows that files did not change, not who built them | `RELEASE_MANIFEST.json.sig` |
| Upgrade with automatic backup | **PASS** | 23.1 s, service away for 5.1 s | `rollback_drill.json` |
| Rollback v2 → v1 | **PASS** | 31.9 s, service away for **19.4 s** (3.8 s in the rehearsal), same database, `/health` and `/ready` 200 | `rollback_drill.json` |
| Incident response | **PARTIAL** | 16 steps worked and 7 did not: 4 outdated runbook steps, now corrected, and 3 real gaps (no alert, no audit entry for a refused cross-tenant attempt, and a refusal that reveals the injection filter) | `incident_drill.json` |

Unless a full path is given, evidence is in `evidence/commercial/c15_local_production_qualification/`.

**Limits of these results**
- Everything ran on one Windows laptop, on 127.0.0.1, with payments and all other external providers disabled.
- Rollback version v1 (`5ec63dd`) was built for the drill. It never passed the pipeline.
- Free memory fell to 114 MB during the final run. Other projects share this machine.

## What C15 found and fixed

1. **Production backup, restore and upgrade had never worked.** The commands gave the backup tool no database address, and
   `deploy.ps1` refuses to upgrade without a backup. Fixed in `73c5143`, with a test that runs the real commands.
2. **`filelock` 4.2.1 had 30 published CVEs.** Upgraded in `c5aab69`.
3. **An outdated test and four tests tied to the development Redis** made the first pipeline run fail. Fixed in `c5aab69`.
4. **Production would not have started**, because the payment mode never reached the containers. Fixed in `4a57544`.
5. **One HTTP 402 payment decline could block every payment through that provider**, by opening its circuit breaker. Fixed in `4a57544`.
6. **Four incident runbook steps did not work when executed.** `docs/runbooks/incident-response.md` now has the drilled commands.

The first pipeline run (`20261222T155403Z-4a57544`) was REJECTED, and the first rollback attempt failed. Both are kept as evidence:
`pipeline_runs.json` and `rollback_drill_attempt1_failed.json`.

## Security: 82 controls

| | PASS | PARTIAL | FAIL | BLOCKED | NOT VERIFIED | N/A | Total |
|---|---|---|---|---|---|---|---|
| Baseline 01-70 | 43 | 23 | 1 | 0 | 0 | 3 | 70 |
| SAI-01 to SAI-12 | 5 | 6 | 0 | 0 | 1 | 0 | 12 |
| **Total** | **48** | **29** | **1** | **0** | **1** | **3** | **82** |

Of the 53 P0 controls, 32 are PASS, 20 PARTIAL and 1 FAIL. On 2026-11-24 the inspection found 14 PASS and 36 FAIL overall.

The full register, with the evidence and the gap for each control, is `security/evidence/final-control-matrix.md`.

**Fix these first, before anyone outside this machine can reach Selia:**
1. **Android app (37, FAIL):** `@capacitor/android` 7.1.0 has a CRITICAL flaw, CVE-2026-103922, fixed in 7.6.9.
2. **Web chat (28, 34):** anyone who knows a tenant ID can post messages into that tenant's inbox. The required
   `WEBCHAT_SHARED_TOKEN` is never checked and there is no rate limit.
3. **Analytics and alerts (05):** any signed-in user of a tenant can read revenue and resolve alerts, whatever their role.
4. **Detection (42, 43):** refused cross-tenant attempts and login attacks raise no alert, and no alert has a receiver.
5. **Sessions (25):** no command ends the sessions of one user or one tenant only.
6. **Backups (44):** no schedule, no point-in-time recovery and no real off-site copy.

## Capabilities that are not complete

| Capability | Verdict | State |
|---|---|---|
| Spoken Manager Copilot, Arabic and Darija | **FAIL** | 0/11 intents each (C14, synthetic audio) |
| Spoken Manager Copilot, French | **PARTIAL** | 9/11 (English 11/11) |
| Spoken Manager Copilot, Arabizi | **NOT TESTED** | 4/11, but read by a French voice; no Arabizi voice exists |
| Real-time voice latency (C04) | **FAIL against target** | 8.65 s to first audio in the C04 benchmark; target 600 ms |
| Moroccan phone number (C06) | **BLOCKED** | Needs an operator contract or gateway |
| ElevenLabs in production, native Darija voice (C03) | **BLOCKED** | Needs the owner's voice choice and customer-data approval |
| Live WhatsApp, SMS, email and payment accounts (C13) | **BLOCKED** | Adapters pass on local sockets only; no live provider account was ever used |
| Apple iOS and macOS (C10, C11) | **BLOCKED** | No Apple hardware |
| Android app on a device (C10) | **NOT VERIFIED** | APK builds; never run on a phone or emulator |
| Windows desktop window (C11) | **PARTIAL** | Installs, starts and uninstalls; the interface itself was not tested |
| Secondary pages in the new design (C08) | **PARTIAL** | Home, voice, copilot, clients and analytics are done; other pages use the shell only |
| Real improvement in sales conversion (C12) | **NOT VERIFIED** | Models work on test data; no real outcomes exist |
| Production-grade signing | **NOT VERIFIED** | Local OpenSSL key; no KMS or Cosign |
| Data-loss limit (RPO) | **FAIL** | Unbounded: backups run only before a deployment or by hand |
| Load capacity | **PARTIAL** | C14 thresholds pass on a quiet laptop (read p95 217 ms, limit 250); not measured on this Linux container stack |

## Needed from the owner

- **Accounts and contracts:** Moroccan phone operator, WhatsApp Business, SMS sender, payment provider, email domain.
- **Decisions:** ElevenLabs voice and customer-data approval; CNDP declaration and legal wording of the call notice.
- **Hardware:** an Android phone, and a Mac for iOS and macOS.
- **Infrastructure:** a real domain and certificate, off-site backup storage, managed signing keys, and somebody to receive alerts.
