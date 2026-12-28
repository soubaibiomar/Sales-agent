# Selia: Final Release Acceptance (C16)

**Assessed:** 2026-12-26 · **Release:** `selia/sales-ai-platform:6464c7e` · **Commit:** `6464c7ea8d015ade2d7015e297590591871f4e7a`

**What changed since `2139f6e`:** the serious defects that the audit of 2026-12-26 and the incident drill found in it were fixed (list below, migration
034); smaller ones are still open. The full pipeline, the upgrade, rollback and incident drills and the live control probe were all run again on this release. `RELEASE_MANIFEST.json`
signs it. The files signed for the earlier releases are kept in `evidence/commercial/c16_final_qualification/signed-2139f6e/` and `evidence/commercial/c16_final_qualification/signed-4159ca0/`.

## Verdict

| Question | Verdict |
|---|---|
| Can this release be built, tested and deployed to a staging stack on this machine? | **PASS** |
| Can it be backed up, upgraded and rolled back? | **PASS** |
| Is it ready for an incident on this machine? | **PARTIAL**: the response works with the runbook, but nobody is alerted |
| **Local production qualification overall** | **PARTIAL** |
| **Public production, real customers, real payments** | **NOT APPROVED** |

The signature is a local lab key, not a person's approval. The owner's decision is still open.

## What was qualified

| Area | Verdict | Result | Evidence |
|---|---|---|---|
| Local pipeline | **PASS** | 21/21 stages; 2,541 Python tests, 0 failed, 0 skipped; 66/66 staging checks, 13 of them on the web chat through the proxy | `evidence/local-pipeline/20261226T183737Z-6464c7e/summary.md` |
| Frontend tests | **PASS** | 161 passed, 0 failed | `node_tests.txt` |
| Secret scan of the Git history | **PASS** | 171 regular and 17 merge commits read, 0 leaks. Earlier runs read none (see corrections) | `evidence/local-pipeline/20261226T183737Z-6464c7e/08-gitleaks.log` |
| Database migrations | **PASS** | 35 files, 000 to 034 without a gap; built from empty, and upgraded from 031 with data kept | `migration_check.json` |
| Vulnerability scan of the image | **PASS** (gate) | 0 high or critical findings that have a fix. **3 high findings (2 CVEs) have no fix yet** (53 on `4159ca0`) | `trivy_summary.json` |
| Mobile and desktop packages | **PASS** (gate) | 546 npm and Cargo packages and 65 shipping Android packages: no finding(s) of any severity. **51 high or critical findings in Android build tools**, not in the app: reported only, by the owner's decision | `evidence/local-pipeline/20261226T183737Z-6464c7e/07-sca.log` |
| Server routes | **PASS** | 215 of 246 HTTP routes need a login; 0 of them accept a login alone | `route_audit.txt` |
| Software inventory (SBOM) | **PASS** | SPDX 2.3, 113 packages | `evidence/local-pipeline/20261226T183737Z-6464c7e/sbom.spdx.json` |
| Release signature | **PASS** (local lab) | `local-lab-openssl`: shows that files did not change, not who built them. Check it with `scripts/generate_release_manifest.py --verify` | `RELEASE_MANIFEST.json.sig` |
| Upgrade with automatic backup | **PASS** | 24.5 s, service away for 4.1 s | `rollback_drill.json` |
| Rollback to `2139f6e` | **PASS** | 20.1 s, service away for **3.8 s**, same database, `/health` and `/ready` 200, image digest back to v1 | `rollback_drill.json` |
| Incident response | **PARTIAL** | 19 steps worked, 2 did not (listed below) | `incident_drill.json` |
| Live control probe | **PARTIAL** | 10 checks passed, 1 did not: the proxy and Prometheus containers have no memory limit | `live_control_probe.json` |

Unless a full path is given, evidence is in `evidence/commercial/c16_final_qualification/`.

**Limits of these results**
- Everything ran on one Windows laptop, on 127.0.0.1, with payments and all other external providers disabled.
- The rollback drill put back the application, not the database: v1 (`2139f6e`) ran on the database that v2 had already upgraded to 034.
- The rollback figure in the dossier of `4298ced` (17.9 s) was measured on the image before migration 034. The figure above is new.
- The image was built from the committed source without mounted code. Its base and dependency layers came from Docker's build cache; the
  application layer is new. The vulnerability scan read the finished image.
- Other projects share this machine and leave little free memory, so timings are not performance figures.

**Incident steps that did not work**

| Step | Seen |
|---|---|
| detection: does an alert exist for it? | 25 alert rules, 3 about logins or refused requests ['CrossTenantAttempt', 'LoginFailuresBurst', 'LoginLockouts']; no Alertmanager receiver |
| detection (P1): does anybody get told about the attack? | alert rules about logins or refused requests: ['CrossTenantAttempt', 'LoginFailuresBurst', 'LoginLockouts']; no receiver is configured |

The four outdated steps of the first drill are no longer in the runbook, so they are not part of this drill. A refused cross-tenant
attempt is now in the audit log, which the first drill missed.

## Defects of `2139f6e` fixed in this release

| Before | Now | Proof: tests that passed in this run |
|---|---|---|
| A cancelled order became paid when its payment arrived | Only an order waiting for payment becomes paid. Money captured for a cancelled order is kept, audited and refundable | `tests/security/test_c16_drill_and_order_hardening.py`: `test_only_an_order_waiting_for_payment_becomes_paid`, `test_confirming_a_payment_for_a_cancelled_order_writes_nothing`, `test_money_captured_for_a_cancelled_order_is_kept_and_refundable` |
| No order ever became `FULFILLED`, so the return rate was always 0 | A paid order is fulfilled when every unit is in a delivered shipment | `tests/security/test_c16_drill_and_order_hardening.py`: `test_pay_deliver_return_refund_moves_the_return_rate`, `test_the_last_two_parcels_delivered_at_once_fulfil_the_order` |
| A blocked prompt injection was told which filter rule matched | One generic answer; the rule is only in the server log | `tests/security/test_c16_drill_and_order_hardening.py`: `test_refused_injection_hides_the_rule_and_logs_it` |
| No alert for cross-tenant attempts or login attacks | Three alert rules on new counters. There is still no receiver | `tests/security/test_c16_drill_and_order_hardening.py`: `test_cross_tenant_refusals_are_counted_without_identifiers`, `test_failed_sign_ins_are_counted_by_outcome` |
| 29 idle voice streams of one user stopped the platform for every tenant | An open stream holds no database connection between messages, closes after 180 s of silence, and is limited to 5 per user and 50 per tenant | `tests/voice/test_c16_voice_stream_resources.py`: `test_an_open_stream_holds_no_connection_between_messages`, `test_a_silent_stream_is_closed_but_not_during_a_turn`, `test_a_user_has_a_limited_number_of_streams` |
| The same order sent 20 times at once created 10 to 19 orders | One order per tenant and key (migration 034); a key reused for another request answers 409 | `tests/concurrency/test_c16_order_and_invoice_races.py`: `test_twenty_identical_orders_at_once_make_one`, `test_a_key_never_shows_somebody_elses_order` |
| 27 of 30 simultaneous invoices were refused | Each gets its own number | `tests/concurrency/test_c16_order_and_invoice_races.py`: `test_thirty_invoices_at_once_get_thirty_numbers` |
| An unknown product answered 500, or 502 through the proxy | It answers 422, and an unhandled error closes its connection | `tests/concurrency/test_c16_order_and_invoice_races.py`: `test_an_unknown_product_is_the_clients_error`, `test_an_unhandled_error_tells_the_proxy_not_to_reuse_the_connection` |

## Corrections to the dossier signed for `2139f6e`

- **The secret scan read nothing.** Stage 8 reported PASS, but since 2026-12-03 every pipeline run in a separate worktree read 0 commits, because
  the scanner could not open the Git directory. That includes the signed run of `2139f6e`. The stage now fails when it reads no commit, and it can
  read the history again. This first real scan found nothing beyond the 12 fingerprints already reviewed.
- **Controls 58 and 70 were PASS, and they were wrong.** The audit reproduced duplicated orders and refused invoices (58), and one user stopping the
  platform with idle voice streams (70, and 64). It also lowered 57, because a cancelled order could become paid. The verdicts below count only the
  fixed code and the tests of this run.

## Merged in C16

| Work | Result | Evidence |
|---|---|---|
| Order, site and refusal rules (control 05, migration 032) | Sales reps see only their own orders; a user can be limited to one site; every refused request of a known caller is logged | `tests/security/test_control05_scoping_and_refusals.py` |
| Attachment scan (control 21, migration 033) and smaller image (control 37) | A file is safe only after a clean antivirus verdict. The scanner is off by default and the real engine never ran | `tests/security/test_control21_attachment_scanner.py` |
| Spoken Manager Copilot | Synthetic voices: French 11/11 (was 9), English 11/11 (was 11), Arabic 11/11 (was 0), Darija 8/11 (was 0). The rules were tuned on these sentences | `evidence/commercial/c16_ssi08_multilingual/` |
| Customer order reads by voice | Closed to other customers' orders | `5fe8d5a` |
| 13 main pages, refund queue, order history | 213 browser checks passed, 0 failed | `evidence/commercial/c16_ui_phase_a/` |
| 20 secondary pages, web chat widget | 362 browser checks passed, 0 failed | `evidence/commercial/c16_ui_phase_b/` |
| Backups, alerts, latency, voice page, Windows sign-in | See `reports/c16-ops-latency-qa.md` | `evidence/commercial/c16_ops_latency_qa/` |

All six C16 prompts were completed and merged; none was skipped.

**Fixed while merging:** the new order history and refund queue ignored the new owner and site limits (`ebd098f`), refused web chat
preflights skipped the audit count (`5fd649c`), and a web chat test page was being served to visitors (`e751d0b`).

**Earlier pipeline runs of the merged code**
- `20261226T101025Z-e751d0b`: ACCEPTED, all stages passed; replaced by a later commit; its secret scan read 0 commits
- `20261226T102759Z-5e17de4`: REJECTED, failed: test `test_transcribe_audio_chunk_empty_vs_valid`; its secret scan read 0 commits
- `20261226T103805Z-2139f6e`: REJECTED, failed: stage 20, Local deployment verification (ephemeral staging stack); its secret scan read 0 commits
- `20261226T104809Z-2139f6e`: ACCEPTED, all stages passed; replaced by a later commit; its secret scan read 0 commits

The failed voice test checks that Whisper recognises a sentence spoken by a synthetic voice. Whisper wrote "l'ivraison" for "livraison" once,
and not again in 60 recorded tries (`voice_recheck.json`). The test now compares the letters only (`2139f6e`); both words must still be heard.

Stage 20 failed because the laptop ran out of memory while copying the speech model (`Cannot allocate memory`), before the staging stack
started. Test containers and an idle model were unloaded, and the same commit was run again without a code change.

The browser checks ran on the separate branches, before the merge, and were not repeated on the merged code.

## Security: 82 controls

| | PASS | PARTIAL | FAIL | BLOCKED | NOT VERIFIED | N/A | Total |
|---|---|---|---|---|---|---|---|
| Baseline 01-70 | 45 | 22 | 0 | 0 | 0 | 3 | 70 |
| SAI-01 to SAI-12 | 5 | 6 | 0 | 0 | 1 | 0 | 12 |
| **Total now** | 50 | 28 | 0 | 0 | 1 | 3 | 82 |
| Total signed for `2139f6e` | 50 | 28 | 0 | 0 | 1 | 3 | 82 |
| Total at `418d675` | 49 | 29 | 0 | 0 | 1 | 3 | 82 |

Of the 53 P0 controls, 34 are PASS, 19 PARTIAL and 0 FAIL. The full register is `security/evidence/final-control-matrix.md`.

**Changed since `2139f6e`:** no verdict. 58 and 70 are PASS again, now with tests for the defects that the audit found; 57 and 64 stay PARTIAL.

**Changed since `418d675`:** 42 missing audit logs: PARTIAL → **PASS**.

**Improved, but still PARTIAL**

| Control | What is still open |
|---|---|
| 05, missing server-side authorization | The workbook asks for tenant and site limits everywhere. Customers, conversations and stock are still limited by tenant only, and a sales rep can read colleagues' quotes. If the owner decides that these are shared on purpose, this control can become PASS. |
| 21, insecure file uploads | The scanner is switched off by default and was only tested against a simulated ClamAV service; the real one never ran. No channel downloads the file itself yet, so every real attachment stays quarantined. |
| 37, vulnerable or abandoned dependencies | The server image has 3 high findings (2 distinct CVEs, in libacl1, libc-bin, libc6) that Debian has not fixed yet. The Android build tools, which are not in the app, have 51 high or critical findings with a fix; they are reported and do not block. tar 8 and plist 5 are newer than the versions Capacitor asks for; the debug APK builds with them but has never run on a device. |
| 43, no security monitoring or alerts | No receiver is configured, so an alert reaches nobody. |
| 44, no tested backup / restore plan | The scheduled backup tasks exist but are not installed, continuous archiving is optional and off by default, and there is no real off-site copy. Until then the possible data loss is unbounded. |
| 57, business-logic abuse | A purchase order can be approved by the person who created it, without a second factor. |
| 64, missing resource limits | The proxy and Prometheus have no limit. Voice turns over REST and telephone still hold a database connection while the model answers. The 25-connection limit counts on a single API process. |

**Fix these first, before anyone outside this machine can reach Selia:**
1. **Alerts (43):** name a person who receives them and configure the receiver.
2. **Attachments (21):** run the real antivirus engine and download the files that channels announce.
3. **Public quote pages (28):** no rate limit.
4. **Backups (44):** install the scheduled tasks and use a second, off-site disk.
5. **Sessions (25):** no command ends the sessions of one user or one tenant only.

## Known defects and follow-ups, not fixed in this release

Left open on purpose by the fixes above:

1. A product stocked in two warehouses makes an order that names no warehouse fail with 500.
2. Quote numbers still use 6 hex digits, so two quotes can draw the same number. Order numbers now use 10 and are drawn again when taken.
3. Voice turns over REST and telephone still hold a database connection while the model answers. Only the live web stream was fixed.
4. The 25-connection limit counts on one API process. A second one adds up to 20: lower the pool size or raise the alert limit first.
5. With payments disabled, approving a refund answers 502 (refused by the provider). 503 (service unavailable) would be correct.

Also open:

6. The Web Chat API has no route for a visitor to read replies, so an answer from staff never reaches the site.
7. The installed `node_modules` hold Capacitor 7.1.0 while the lockfile asks for 7.6.11. Run `npm ci` and regenerate the Android project before building a new APK.
8. The Windows app must be rebuilt to contain `9d76672` (web voice fixes) and `8a2c160` (sign-in fixes).
9. The backup tasks are not registered, and no alert has a recipient.
10. Speech was tested with synthetic voices and a fake microphone only. Real speakers, and echo from loudspeakers, are not tested.
11. Speed under load: the audit measured about 80 requests per second on one API process of `2139f6e`. The response-time targets were met with 5 users and missed with 25 (orders read in 384 ms at p95, target 250 ms). Not measured again.

## Capabilities that are not complete

| Capability | Verdict | State |
|---|---|---|
| Spoken Manager Copilot with real speakers | **NOT VERIFIED** | Synthetic voices only, no native Darija voice. On newly written phrases the first try matched 37/99, 34/66, 40/66 before tuning |
| Spoken Manager Copilot, Arabizi | **NOT TESTED** | No Arabizi voice exists; the text rules pass |
| Real-time voice latency (C04) | **FAIL against target** | 1.5 s to first audio for a rule-based answer, 4.7 s with the language model; target 0.6 s (`reports/c16-ops-latency-qa.md`) |
| Moroccan phone number (C06) | **BLOCKED** | Needs an operator contract or gateway |
| ElevenLabs in production, native Darija voice (C03) | **BLOCKED** | Needs the owner's voice choice and customer-data approval |
| Live WhatsApp, SMS, email and payment accounts (C13) | **BLOCKED** | Adapters pass on local sockets only; no live provider account was ever used |
| Apple iOS and macOS (C10, C11) | **BLOCKED** | No Apple hardware |
| Android app on a device (C10) | **NOT TESTED** | Never run on a phone or emulator |
| Windows desktop app (C11) | **PARTIAL** | Sign-in works in a development build; a release build needs an HTTPS backend |
| Linux desktop app (C11) | **NOT TESTED** | The build file was corrected, but the package server refused this machine |
| Real improvement in sales conversion (C12) | **NOT VERIFIED** | Models work on test data; no real outcomes exist |
| Production-grade signing | **NOT VERIFIED** | Local OpenSSL key; no KMS or Cosign |
| Data-loss limit (RPO) | **PARTIAL** | 52 s in the recovery drill, but continuous archiving is off by default and no backup task is installed: unbounded until then |

## Needed from the owner

- **Accounts and contracts:** Moroccan phone operator, WhatsApp Business, SMS sender, payment provider, email domain.
- **Decisions:** whether customers, conversations and stock are shared between sites (control 05); ElevenLabs voice and customer-data approval; CNDP declaration and legal wording of the call notice.
- **Hardware:** an Android phone, and a Mac for iOS and macOS.
- **Infrastructure:** a real domain and certificate, off-site backup storage, managed signing keys, and somebody to receive alerts.
