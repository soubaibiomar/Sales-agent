# Selia: Final Release Acceptance (C15)

**Assessed:** 2026-12-23 · **Release:** `selia/sales-ai-platform:4159ca0` · **Commit:** `4159ca0cfbf4e103fa85ab3a6461f8214d197fb8`

**What changed since 2026-12-22 (release `73c5143`):** three security branches were merged, their follow-up gaps were closed, and the voice
callback list now needs a permission. The full pipeline passed on this commit and `RELEASE_MANIFEST.json` signs it. The upgrade,
rollback and incident drills were **not repeated**: their results below belong to `73c5143`. The manifest, signature, report and
control register signed for `73c5143` are kept in `evidence/commercial/c15_post_merge_requalification/signed-73c5143/`.

> This report replaces the 2026-11-19 document "ACCEPTED & APPROVED FOR PRODUCTION DEPLOYMENT". That approval is
> **withdrawn**: its "82/82 controls verified", "RPO 0.00 s" and five role sign-offs were not backed by evidence.

## Verdict

| Question | Verdict |
|---|---|
| Can this release be built, tested and deployed to a staging stack on this machine? | **PASS** |
| Can it be backed up, upgraded and rolled back? | **PASS** for `73c5143`; **NOT TESTED** on this release |
| Is it ready for an incident on this machine? | **PARTIAL**: the response works with the corrected runbook, but nobody is alerted |
| **Local production qualification overall** | **PARTIAL** |
| **Public production, real customers, real payments** | **NOT APPROVED** |

The signature is a local lab key, not a person's approval. The owner's decision is still open.

## What was qualified

| Area | Verdict | Result | Evidence |
|---|---|---|---|
| Local pipeline | **PASS** | 21/21 stages; 1,495 tests, 0 failed, 0 skipped; 66/66 staging checks, 13 of them on the web chat through the proxy | `evidence/local-pipeline/20261223T105106Z-4159ca0/summary.md` |
| Vulnerability scan of the image | **PASS** (gate) | 0 HIGH or CRITICAL findings that have a fix. **53 HIGH findings (16 CVEs) in Debian base packages have no fix yet** | `evidence/commercial/c15_post_merge_requalification/trivy_summary.json` |
| Mobile and desktop packages | **PASS** | 546 locked packages, 0 findings (stage 7) | `evidence/local-pipeline/20261223T105106Z-4159ca0/trivy-native-lockfiles.json` |
| Server routes | **PASS** | 210 HTTP routes need a login; 0 of them accept a login alone without a role check or an own-account limit | `evidence/commercial/c15_post_merge_requalification/route_audit.txt` |
| Software inventory (SBOM) | **PASS** | SPDX 2.3, 149 packages | `evidence/local-pipeline/20261223T105106Z-4159ca0/sbom.spdx.json` |
| Release signature | **PASS** (local lab) | `RELEASE_MANIFEST.json` signed and verified with OpenSSL 3.5.7 (`local-lab-openssl`). It shows that files did not change, not who built them. Check it with `scripts/generate_release_manifest.py --verify` | `evidence/commercial/c15_local_production_qualification/RELEASE_MANIFEST.json.sig` |
| Upgrade with automatic backup (`73c5143`) | **PASS** | 23.1 s, service away for 5.1 s | `rollback_drill.json` |
| Rollback v2 → v1 (`73c5143`) | **PASS** | 31.9 s, service away for **19.4 s** (3.8 s in the rehearsal), same database, `/health` and `/ready` 200 | `rollback_drill.json` |
| Incident response (`73c5143`) | **PARTIAL** | 16 steps worked and 7 did not: 4 outdated runbook steps, now corrected, and 3 real gaps (no alert, no audit entry for a refused cross-tenant attempt, and a refusal that reveals the injection filter) | `incident_drill.json` |

Unless a full path is given, evidence is in `evidence/commercial/c15_local_production_qualification/`.

**Limits of these results**
- Everything ran on one Windows laptop, on 127.0.0.1, with payments and all other external providers disabled.
- Rollback version v1 (`5ec63dd`) was built for the drill. It never passed the pipeline.
- Free memory fell to 114 MB during the `73c5143` run and to 139 MB during this one. Other projects share this machine.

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

The first run on the merged code (`20261223T101545Z-f7ec722`) was also REJECTED: a metrics test failed when a random timing value
contained the digits it searched for. The test now checks metric labels only (`ebdaf12`), and that run passed. The review then found the open voice callback list, so the fix
(`4159ca0`) was qualified by one more full run.

## Security: 82 controls

| | PASS | PARTIAL | FAIL | BLOCKED | NOT VERIFIED | N/A | Total |
|---|---|---|---|---|---|---|---|
| Baseline 01-70 | 44 | 23 | 0 | 0 | 0 | 3 | 70 |
| SAI-01 to SAI-12 | 5 | 6 | 0 | 0 | 1 | 0 | 12 |
| **Total** | **49** | **29** | **0** | **0** | **1** | **3** | **82** |

Of the 53 P0 controls, 33 are PASS, 20 PARTIAL and 0 FAIL. On 2026-11-24 the inspection found 14 PASS and 36 FAIL overall.

The full register, with the evidence and the gap for each control, is `security/evidence/final-control-matrix.md`.

**Changes on 2026-12-23**

| Control | Before | Now | Why |
|---|---|---|---|
| 34, trusted IDs | PARTIAL | **PASS** | The web chat takes its tenant from a token signed by the server |
| 37, dependencies | FAIL | **PARTIAL** | The Android flaw is fixed and scanned on every run; Debian findings without a fix and unscanned Gradle packages remain |
| 05, authorization | PARTIAL | **PARTIAL** | Analytics, alerts, subscription and voice callback routes are closed. A sales rep can still add up all orders of the tenant, refused requests are not recorded, and there are no limits per site |
| 21, uploads | PARTIAL | **PARTIAL** | Every channel now stores attachments as unsafe; there is still no antivirus scan |
| 28, rate limits | PARTIAL | **PARTIAL** | The web chat is limited; public quote pages are not |
| 16, input validation | PARTIAL | **PARTIAL** | The web chat body is strict; most other schemas ignore unknown fields |

**Fix these first, before anyone outside this machine can reach Selia:**
1. **Attachments (21):** no antivirus scan exists, so no received file can be cleared for opening.
2. **Public quote pages (28):** no rate limit.
3. **Detection (05, 42, 43):** refused requests, cross-tenant attempts and login attacks are not recorded or raise no alert, and no
   alert has a receiver.
4. **Sessions (25):** no command ends the sessions of one user or one tenant only.
5. **Backups (44):** no schedule, no point-in-time recovery and no real off-site copy.
6. **Order visibility (05):** decide whether a sales rep should see every order of the tenant or only their own.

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
| Public web chat | **PASS** (server, local) | Signed sessions, exact origins, limits and unsafe attachments checked through the proxy. No widget exists in this repository yet, and one on a customer's own domain needs its own CORS rule |
| Android app on a device (C10) | **NOT TESTED** | The APK builds with the fixed packages; never run on a phone or emulator |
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
