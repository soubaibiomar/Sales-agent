"""
82-control security register (70 workbook controls + SAI-01..SAI-12).

The verdicts below are the assessor's, written by hand from the current code and evidence. This
script does not decide them: it checks that every piece of evidence a verdict cites is real, then
renders the register. It fails, and writes nothing, when
  * a cited test did not run or did not pass in the given pipeline run (read from its JUnit file),
  * a cited pipeline stage is not PASS in that run, or a cited file does not exist,
  * a PASS cites no executed evidence (test, stage or evidence file),
  * the control list is not exactly the 82 controls of CONTROL_INDEX.md and SAI_EXTENSION.md.

    .venv/Scripts/python.exe scripts/security_audit_runner.py --run <accepted pipeline run id>

It replaces the November 19 version, which printed "82/82 VERIFIED" unconditionally.

Verdicts: PASS (verified by executed evidence, in this local environment) | PARTIAL (the main
protection works, a named gap remains) | FAIL | BLOCKED (needs something only the owner can
provide) | NOT VERIFIED (no evidence either way) | N/A (the feature does not exist here).
"""
import argparse
import collections
import csv
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MATRIX = ROOT / "security/evidence/final-control-matrix.md"
CSV_OUT = ROOT / "evidence/commercial/c16_final_qualification/security_controls_82.csv"
NOV24 = ROOT / "reports/claude-inspection/security_control_assessment.csv"
VERDICTS = ["PASS", "PARTIAL", "FAIL", "BLOCKED", "NOT VERIFIED", "N/A"]

S, V, A = "tests/security/", "tests/voice/", "tests/ai/"
EV = "evidence/commercial/c16_final_qualification/"  # drills, live probe, scans and route audit of the assessed release
OPS = "evidence/commercial/c16_ops_latency_qa/"
GA, GAF, GC, GE, GF = (S + f for f in ("test_group_a_p0_regressions.py", "test_group_a_finalization.py",
                                       "test_group_c_regressions.py", "test_group_e_regressions.py", "test_group_f_regressions.py"))
C05F, C05M = S + "test_control05_function_level_authorization.py", S + "test_control05_menu_permissions.py"
C05V = S + "test_control05_voice_callbacks.py"
C05S = S + "test_control05_scoping_and_refusals.py"
C21T, C21S = S + "test_control21_attachment_safety.py", S + "test_control21_attachment_scanner.py"
CHAT, CORS = S + "test_webchat_sessions.py", S + "test_c16_webchat_cors.py"
AUTH, RS = S + "test_auth_and_rbac.py", S + "test_group_c_identity_rs256.py"
HARD, RACES = S + "test_c16_drill_and_order_hardening.py", "tests/concurrency/test_c16_order_and_invoice_races.py"
STREAMS = V + "test_c16_voice_stream_resources.py"
WIRE = "tests/integrations/test_c13_providers_wire.py"
DRILL, LIVE = EV + "incident_drill.json", EV + "live_control_probe.json"

# id: (verdict, what was verified, [evidence], remaining gap)
R = {
 "01": ("PASS", "The database publishes no host port and the app connects as a least-privilege role. Production refuses to start with the committed development passwords.",
        [GA + "::test_f10_insecure_defaults_refused_outside_development", "stage:20"], "Development defaults stay in the repository by design; they only work in development."),
 "02": ("PASS", "Only .env.example is tracked; real env files are ignored and left out of the image.",
        [GF + "::test_dockerfile_is_non_root_and_excludes_secrets", "tests/step01/test_repo_hygiene.py"], ""),
 "03": ("PASS", "The secret scan read @GLREG@ regular and @GLMERGE@ merge commits of the full history: clean apart from 12 reviewed exact fingerprints. Production secrets are generated per stack and required.",
        ["stage:8", GF + "::test_stack_requires_secrets_and_exposes_only_the_proxy", S + "test_local_pipeline_guards.py::test_gitleaks_stage_fails_when_a_scan_proves_nothing"],
        "The pipeline scans from 2026-12-03 up to release 2139f6e read 0 commits and still passed; this one read them all."),
 "04": ("PASS", "Route audit: @LOGIN@ of @ROUTES@ HTTP routes need a login. The other @OPEN@ are login, health, signed links, signed webhooks, voice-session tokens and the public web chat (see 34).",
        [AUTH, GA + "::test_f01_client_tenant_header_never_authenticates", "stage:20", EV + "route_audit.txt"], ""),
 "05": ("PARTIAL", "Route audit: of the @LOGIN@ HTTP routes that need a login, @ROLE@ also check a permission or role on the server and @OWN@ act only on the caller's own account; a test fails if any route needs only a login. A sales rep now lists, opens and totals only its own orders. A user can be limited to one site for quotes, orders and everything that hangs on them, in the queries and in the database rules. Every refused request of a known caller goes to the audit log.",
        [S + "test_permission_catalog_coverage.py", GA + "::test_f01_permissions_required_on_operator_apis", C05F, C05V, C05M, C05S, EV + "route_audit.txt", DRILL],
        "The workbook asks for tenant and site limits everywhere. Customers, conversations and stock are still limited by tenant only, and a sales rep can read colleagues' quotes. If the owner decides that these are shared on purpose, this control can become PASS."),
 "06": ("PASS", "Forced row-level security plus tenant checks in the services; cross-tenant reads and writes are refused on real PostgreSQL.",
        ["stage:10", S + "test_tenant_isolation.py", "tests/integration/test_postgres_rls.py"], ""),
 "07": ("PASS", "The app role is neither superuser nor allowed to bypass RLS; readiness fails if it is.",
        [GC + "::test_f12_least_privilege_and_tamper_evident_audit", "stage:20"], ""),
 "08": ("PARTIAL", "No Firebase or Supabase. Object storage is private by default, not published, and recordings are encrypted by the app before upload.",
        ["stage:11", S + "test_group_c_recording_retention.py", LIVE], "No bucket lifecycle rule as a second safety net, and buckets are not encrypted by the object store itself."),
 "09": ("PASS", "Admin routes need the permission and, for sensitive actions, a second factor.",
        [AUTH + "::test_privileged_actions_require_step_up_mfa", S + "test_c07_telephony_admin_and_rls.py"], ""),
 "10": ("PASS", "API docs and metrics return 404 from outside; docs exist only in development.", ["stage:20", GF], ""),
 "11": ("PASS", "This run's pipeline logs and artifacts were scanned for secrets.", [EV + "gitleaks_evidence_scan.txt"], ""),
 "12": ("PARTIAL", "Readiness and unhandled errors do not leak internals. A blocked prompt injection gets one generic answer; the rule that matched is only in the server log.",
        [GF + "::test_liveness_checks_nothing_and_leaks_nothing", HARD + "::test_refused_injection_hides_the_rule_and_logs_it", LIVE, DRILL], "About 135 handlers return the text of the domain error, 6 of them for any exception."),
 "13": ("PARTIAL", "No live secret found in the reachable history.", ["stage:8", GC + "::test_f22_no_database_dumps_tracked"],
        "An old development database dump and the academic demo key are still in Git history, and that key is still used by a localhost-only stack. Removing them needs a history rewrite."),
 "14": ("PASS", "No secret, tenant or token is hard-coded in the web pages.", [GE + "::test_no_hardcoded_tenant_or_tokens", "stage:8"], ""),
 "15": ("PASS", "Prices, permissions, MFA and refunds are decided on the server.",
        [GE + "::test_quote_builder_never_computes_money_client_side", GA + "::test_f04_step_up_requires_real_totp"], ""),
 "16": ("PARTIAL", "Request bodies use typed schemas with limits. The public web chat refuses unknown fields and bodies over 64 KB.", ["tests/contract/test_inbox_and_channel_apis.py", CHAT, "stage:20"],
        "Unknown fields are ignored rather than refused in most other schemas."),
 "17": ("PASS", "Queries go through SQLAlchemy with bound values; static analysis is clean.", ["stage:6", "stage:15"], ""),
 "18": ("N/A", "No NoSQL database is used.", [], ""),
 "19": ("PASS", "Strict content security policy without inline scripts, and escaped page templates.",
        [GE + "::test_template_interpolations_are_escaped", GE + "::test_served_app_sends_strict_csp", "stage:20"], ""),
 "20": ("PASS", "Sessions use a bearer header and no cookies, so a forged cross-site request carries no login.",
        [GE + "::test_api_client_strips_client_identity_headers", AUTH + "::test_auth_missing_or_malformed_header"], ""),
 "21": ("PARTIAL", "There is no file upload route. Every web chat, email and WhatsApp attachment goes through one scan: size, name, real content type, archive limits, then an antivirus engine. The database refuses to mark a file safe without a clean verdict on its real bytes; no scanner, a timeout or an error keeps it quarantined.",
        [S + "test_channel_security.py::test_insecure_file_upload_validation", C21T, C21S, "stage:20"],
        "The scanner is switched off by default and was only tested against a simulated ClamAV service; the real one never ran. No channel downloads the file itself yet, so every real attachment stays quarantined."),
 "22": ("PASS", "Recording paths must stay under the tenant's prefix; no route takes a file path.", [S + "test_group_c_recording_retention.py"], ""),
 "23": ("PASS", "Outbound addresses are restricted; private and metadata addresses are refused.",
        [S + "test_channel_security.py::test_anti_ssrf_media_url_protection", WIRE + "::test_outbound_endpoint_policy_ssrf"], ""),
 "24": ("N/A", "There is no password-reset flow to attack.", [], "Product gap: a user who forgets a password has no self-service way back. Assess this control when the flow is built."),
 "25": ("PARTIAL", "Refresh tokens rotate, reuse revokes the session, logout and disabled accounts take effect at once.",
        [GC + "::test_f21_refresh_rotation_and_reuse_detection", AUTH + "::test_immediate_session_revocation_on_logout", DRILL],
        "No command ends all sessions of one user or tenant. The drill had to suspend the tenant or revoke the signing key for everyone."),
 "26": ("PASS", "RS256 only, with key rotation, issuer, audience and expiry checks.", [RS, "stage:20"], ""),
 "27": ("PASS", "Only listed origins are allowed; the production stack allows its own address only. The web chat allows exactly the sites listed in its widget token, without credentials.", [LIVE, CORS], ""),
 "28": ("PARTIAL", "Shared limits on login failures, tenant API traffic, calls, the public web chat (per address and per session, checked through the proxy) and live voice streams (5 per user, 50 per tenant); they refuse when Redis is down.",
        [S + "test_group_c_rate_limits.py", S + "test_c02_tenant_api_rate_limit.py", CHAT, STREAMS + "::test_a_user_has_a_limited_number_of_streams", "stage:20", DRILL], "Public quote pages have no limit."),
 "29": ("PASS", "Test and staging stacks listen on 127.0.0.1 only and use throwaway secrets and data.", ["stage:2", "stage:20", S + "test_local_pipeline_guards.py"], ""),
 "30": ("PASS", "Production refuses the known development values.", [GA + "::test_f10_insecure_defaults_refused_outside_development", "stage:20"], ""),
 "31": ("PASS", "Payment, carrier, telephony, WhatsApp, email and SMS callbacks all need a valid signature.",
        [S + "test_payment_security_and_webhooks.py::test_webhook_cryptographic_hmac_signature_verification", S + "test_carrier_webhooks_and_logistics_security.py", GA + "::test_f13_telephony_requires_signature_and_derives_tenant", WIRE], "Checked with local signatures only; no live provider account."),
 "32": ("PASS", "An order is only paid after a signed server-side event for the right amount.", [GA + "::test_f02_forged_payment_webhooks_rejected_and_genuine_accepted"], "Payments are disabled in the qualified stack."),
 "33": ("PASS", "Object access is checked against the caller's tenant; quote links are bound to one quote and version.",
        [S + "test_tenant_isolation.py", "tests/security/test_group_b_regressions.py::test_f14_quote_link_binding", "stage:15"], ""),
 "34": ("PASS", "Tenant, role and MFA state come from the verified token. The public web chat takes its tenant from a token the server signs, and refuses a tenant or session sent by the visitor.",
        [GA + "::test_f01_client_tenant_header_never_authenticates", S + "test_group_d_regressions.py::test_f18_api_ignores_client_supplied_roles", CHAT, "stage:20"],
        "A script can forge the Origin header; it then only reaches the tenant of that public widget, within the rate limits."),
 "35": ("PASS", "Logs mask passwords, tokens, emails, cards and phone numbers, including in tracebacks.", [GF + "::test_redacting_filter_covers_args_and_exceptions", GF + "::test_app_and_worker_install_redaction"], ""),
 "36": ("PASS", "No source map is tracked, and the image contains only src/.", [GF + "::test_dockerfile_is_non_root_and_excludes_secrets", LIVE], ""),
 "37": ("PARTIAL", "No known CVE in the Python packages or in the @NPM@ locked mobile and desktop packages, none in the @SHIP@ Android packages that ship in the app, and no high or critical finding in the image that has a fix. The pipeline scans all of them, and the image no longer contains the system packages that the service does not use.",
        ["stage:7", "stage:18", EV + "trivy_summary.json", "evidence/commercial/c15_native_dependency_remediation.json", "tests/unit/test_native_lockfile_scan.py"],
        "@DEBIAN@ The Android build tools, which are not in the app, have @BUILD@ high or critical findings with a fix; they are reported and do not block. tar 8 and plist 5 are newer than the versions Capacitor asks for; the debug APK builds with them but has never run on a device."),
 "38": ("PARTIAL", "Every Python package has an exact version.", ["stage:3"], "No package hashes, so a replaced upload with the same version would not be noticed."),
 "39": ("PARTIAL", "Known injection phrases are blocked, and an injected model still cannot change data.",
        ["tests/adversarial_ai/test_adversarial_ai.py", S + "test_group_d_regressions.py::test_f17_disallowed_or_invented_tool_calls_give_no_evidence", DRILL], "Detection is mostly keyword-based and the attack set is small."),
 "40": ("PASS", "Tools run with the caller's server-side permissions and an allowlist per role.", [A + "test_tool_gateway.py", GA + "::test_f07_tools_answer_from_domain_data_only"], ""),
 "41": ("PASS", "The app role cannot delete tenants, create roles or change the audit log.", [GC + "::test_f12_least_privilege_and_tamper_evident_audit"], ""),
 "42": ("PASS", "Business and security changes go to a hash-chained, append-only audit log. So does every refused request of a known caller, cross-tenant attempts included.",
        [GC + "::test_f12_least_privilege_and_tamper_evident_audit", C05S, DRILL],
        "A refusal without a proven identity (failed login, unsigned webhook) belongs to no tenant, so it is only logged and counted. During a flood, repeated refusals are summed up in one entry."),
 "43": ("PARTIAL", "Prometheus evaluates @ALERTS@ alert rules for availability, errors, latency, queues, database, backups and voice; each rule has a test. Three of them cover refused cross-tenant attempts, bursts of failed sign-ins and account lockouts.",
        [GF + "::test_alert_rules_and_scrape_config", "infra/observability/alerts_test.yml", HARD + "::test_cross_tenant_refusals_are_counted_without_identifiers", HARD + "::test_failed_sign_ins_are_counted_by_outcome", OPS + "live_metrics_audit.json", DRILL],
        "No receiver is configured, so an alert reaches nobody."),
 "44": ("PARTIAL", "An encrypted backup was restored into an isolated database with matching data. Recovery to a point in time was drilled: @RPO@ s of data lost, recovered in @RTO@ s (small database). The production backup command is tested and runs before each deployment.",
        ["evidence/commercial/c14_engineering_acceptance/dr_isolated_restore.json", OPS + "pitr_restore_drill.json", "tests/integration/test_c15_production_backup_restore.py", EV + "rollback_drill.json"],
        "The scheduled backup tasks exist but are not installed, continuous archiving is optional and off by default, and there is no real off-site copy. Until then the possible data loss is unbounded."),
 "45": ("PASS", "Prometheus and the database have no published port; metrics need a token.", ["stage:20", GF + "::test_metrics_token_required_outside_development"], ""),
 "46": ("PASS", "Content policy, HSTS, frame, type and referrer headers are sent.", ["stage:20", GE + "::test_served_app_sends_strict_csp"], ""),
 "47": ("N/A", "The application sets no cookie.", [LIVE], "Assess again if cookies are introduced (see 68)."),
 "48": ("PARTIAL", "HTTPS at the proxy; secrets, MFA seeds, signing keys, recordings and backups are encrypted.", [GC + "::test_f30_integration_secrets_encrypted_at_rest_and_carrier_secret_per_tenant", "stage:20"],
        "The certificate comes from a local authority, traffic inside the Docker network is not encrypted, and disk encryption was not checked."),
 "49": ("PASS", "Every table with a tenant column has forced row-level security, checked again on the live stack.", ["stage:10", DRILL, "tests/integration/test_postgres_rls.py"], ""),
 "50": ("PARTIAL", "A 21-stage gate blocks untested code; it has rejected earlier candidates.", ["stage:9", S + "test_local_pipeline_guards.py"], "No recorded review by a second person."),
 "51": ("PASS", "Handlers copy named fields from typed schemas; extra fields never reach the database models.", [S + "test_group_d_regressions.py::test_f18_api_ignores_client_supplied_roles", S + "test_permission_catalog_coverage.py"], ""),
 "52": ("PASS", "No shell execution or eval in the application.", ["stage:6"], ""),
 "53": ("PASS", "No unsafe deserialisation in the application.", ["stage:6"], "The separate MLflow service loads model files it trained itself."),
 "54": ("PASS", "The platform's own issuer and public keys verify independently. There is no external or social login.", [RS + "::test_discovery_documents", "stage:20"], ""),
 "55": ("PASS", "Privileged roles must complete a second factor; each code works once.", [AUTH + "::test_privileged_role_creation_requires_mfa", GAF + "::test_totp_code_cannot_be_replayed", "stage:20"], ""),
 "56": ("PARTIAL", "Same message and similar timing for unknown accounts and wrong passwords.", [AUTH + "::test_account_enumeration_timing_defense"],
        "After five failures an existing account answers 'locked' and an unknown one does not, which reveals that the account exists."),
 "57": ("PARTIAL", "Refunds, credit notes, discounts and stock have caps, two-person approval and second-factor rules. Only an order that waits for payment can become paid; money captured for a cancelled order is kept, audited and refundable.", [HARD + "::test_only_an_order_waiting_for_payment_becomes_paid", HARD + "::test_confirming_a_payment_for_a_cancelled_order_writes_nothing", GA + "::test_f03_refund_mfa_cumulative_cap_idempotency_and_four_eyes", GAF],
        "A purchase order can be approved by the person who created it, without a second factor."),
 "58": ("PASS", "Concurrent approvals, stock reservations, orders and refunds keep consistent results. Identical orders sent at once make one order (unique key, migration 034) and simultaneous invoices each get their own number.", [RACES, "tests/concurrency/test_hot_sku_and_reservations.py", "tests/concurrency/test_approval_races.py", "tests/concurrency/test_order_and_quote_acceptance_races.py"], "The audit of 2026-12-26 disproved the PASS of release 2139f6e: retried orders were duplicated and simultaneous invoices refused. Both are fixed and tested here. Quote numbers have 6 hex digits, so two can collide."),
 "59": ("PASS", "Repeated or old webhooks are ignored.", [S + "test_payment_security_and_webhooks.py::test_webhook_replay_deduplication", GC + "::test_f29_telephony_replay_rejected_from_durable_nonce", WIRE], ""),
 "60": ("PASS", "The release pipeline is local and holds no cloud credential; the hosted workflows are read-only.", [S + "test_local_pipeline_guards.py"], ""),
 "61": ("PARTIAL", "The release does not depend on hosted actions.", [S + "test_local_pipeline_guards.py"], "The optional GitHub workflows pin actions by tag, not by commit."),
 "62": ("PARTIAL", "Python packages and pipeline tools have exact versions.", ["stage:3", S + "test_local_pipeline_guards.py::test_trivy_pin_is_the_same_everywhere"],
        "Base images are pinned by tag, not digest. The lab Asterisk image uses 'latest'."),
 "63": ("PASS", "Rate limits, output guard, payment mode, signing keys and speech quota all refuse when their check is unavailable.",
        [GA + "::test_f08_guard_fails_closed", S + "test_group_c_rate_limits.py", V + "test_tts_elevenlabs_provider.py", S + "test_local_pipeline_guards.py::test_stack_passes_every_provider_mode_and_defaults_to_disabled"], ""),
 "64": ("PARTIAL", "API, worker, database, Redis and object storage have CPU and memory limits; requests are capped at 10 MB. An open voice stream holds no database connection between messages, is closed after 180 s of silence and is limited per user and tenant. API and worker use at most 25 database connections.", ["stage:20", LIVE, STREAMS],
        "The proxy and Prometheus have no limit. Voice turns over REST and telephone still hold a database connection while the model answers. The 25-connection limit counts on a single API process."),
 "65": ("PARTIAL", "Output is masked, knowledge is scoped to the tenant, and order details need a verified caller.", [A + "test_claim_verifier_and_guard.py", V + "test_customer_voice_security.py", "stage:13"], "Leakage from the live model was only tested on a small set."),
 "66": ("PASS", "Prices, stock and discounts in a reply must match database evidence, or the reply is replaced.", [A + "test_claim_verifier_and_guard.py", "tests/security/test_group_b_regressions.py::test_agent_output_is_grounded_or_rejected"], ""),
 "67": ("PASS", "The model can only propose; sensitive actions need the right person and a second factor.", [GA + "::test_f06_manager_action_needs_real_totp_and_same_user", GAF + "::test_voice_without_valid_totp_executes_nothing", S + "test_group_d_regressions.py"], ""),
 "68": ("PARTIAL", "Tokens are kept per browser tab, and the strict content policy limits script theft.", [GE + "::test_served_app_sends_strict_csp"], "Access and refresh tokens are readable by page scripts (sessionStorage)."),
 "69": ("PASS", "The page to open after login must be a local .html page name.", [LIVE], "Checked by running the page's own rule against hostile addresses; no automated regression test."),
 "70": ("PASS", "The voice WebSocket needs a signed session token; a forged one is refused. Open streams are limited per user and per tenant, and silent ones are closed.", [GA + "::test_f13_websocket_requires_session_token", STREAMS, "stage:20"], "No GraphQL endpoint exists. In release 2139f6e, 29 idle streams of one user could stop the platform."),
 "SAI-01": ("PARTIAL", "Order details stay closed until a one-time code is verified; there is no fixed code.", [GA + "::test_f05_static_otp_rejected_and_delivered_otp_accepted", GC + "::test_f29_otp_is_hashed_single_use_and_shared_across_workers"],
            "Real delivery of the code is BLOCKED until there is an SMS account, so no real caller can be verified yet."),
 "SAI-02": ("PASS", "Spoken manager actions need the same user, the permission and a valid single-use code.", [V + "test_manager_copilot_and_mfa.py", GAF, V + "test_task01_02_03_reliability_mfa_and_lifecycle.py"], ""),
 "SAI-03": ("PARTIAL", "The caller number is never trusted, and replayed calls or codes are refused.", [V + "test_customer_voice_security.py::test_customer_voice_caller_id_anti_spoofing_gate", GC + "::test_f29_telephony_replay_rejected_from_durable_nonce"], "Synthetic or cloned voices are not detected."),
 "SAI-04": ("PARTIAL", "Disclosure comes before any audio, recording needs consent, and audio and transcripts are purged on time.", [V + "test_c05_language_ivr.py", S + "test_group_c_recording_retention.py", GC + "::test_f13_worker_applies_retention"], "No evidence of a CNDP declaration or legal review of the wording."),
 "SAI-05": ("PARTIAL", "Web voice is encrypted and signed; calls are limited per tenant and caller, web voice streams per user and tenant.", ["stage:20", STREAMS, V + "test_telephony_adapter_and_security.py", V + "test_c05_c07_live_admission_routing_dtmf.py"], "The lab telephone leg is plain SIP and RTP without encryption."),
 "SAI-06": ("PASS", "Knowledge search is limited to the tenant and the document's allowed roles.", ["stage:13", A + "test_rag_pipeline.py", "stage:20"], ""),
 "SAI-07": ("PASS", "Tools have typed inputs, a role allowlist, a deadline and server-side permission checks.", [A + "test_tool_gateway.py", S + "test_group_d_regressions.py::test_f17_model_proposed_tool_call_is_executed_and_grounds_the_answer"], ""),
 "SAI-08": ("PASS", "Amounts, stock and discounts are checked against the domain services before they are said.", [A + "test_claim_verifier_and_guard.py", "tests/sales_intel/test_ssi_agent_scenarios.py", GA + "::test_f08_guard_fails_closed"], ""),
 "SAI-09": ("NOT VERIFIED", "Models run locally by default, and ElevenLabs is off for customer data unless the owner approves.", [V + "test_tts_elevenlabs_provider.py"], "No provider assessment covers retention, geography and subprocessors."),
 "SAI-10": ("PARTIAL", "Injection phrases are tested in French, English, Arabic, Darija and Arabizi on every run.", ["tests/adversarial_ai/test_adversarial_ai.py", "tests/sales_intel/test_ssi_conversation_quality.py"], "Mostly fixed phrases; no native Darija review and no large live-model attack set."),
 "SAI-11": ("PASS", "A human takes over with recorded ownership; a real local call was bridged to a person.", ["tests/concurrency/test_conversation_races.py", "tests/agents/test_supervisors_and_handoffs.py", "evidence/commercial/c05_human_handoff_received.wav"], ""),
 "SAI-12": ("PARTIAL", "Every release passes the AI regression, and speech models are pinned by SHA-256.", ["stage:9", "stage:12", "infra/models/speech-models.manifest.json"], "Language models are pinned by name only, so a re-pulled tag could change without notice."),
}


def names() -> dict:
    out = {}
    for path in ("security/CONTROL_INDEX.md", "security/SAI_EXTENSION.md"):
        for line in (ROOT / path).read_text(encoding="utf-8").splitlines():
            m = re.match(r"\| (\d\d|SAI-\d\d) \| ([^|]+) \| (P\d) \|", line)
            if m:
                out[m[1]] = (m[2].strip(), m[3])
    return out


def product_priorities() -> dict:
    """Priority of each baseline control for this product (security/control-mapping.md)."""
    text = (ROOT / "security/control-mapping.md").read_text(encoding="utf-8")
    return dict(re.findall(r"^\| \*\*(\d\d)\*\* \|(?:[^|]*\|){5} \*\*(P\d|N/A)\*\* \|", text, re.M))


def figures(run: Path) -> dict:
    """Every number used in the texts above, read from the evidence of the assessed release."""
    routes = [int(x) for x in re.findall(r"\d+", " ".join((ROOT / EV / "route_audit.txt").read_text(encoding="utf-8").splitlines()[:2]))]
    sca = (run / "07-sca.log").read_text(encoding="utf-8")
    secrets = [int(x) for x in re.findall(r"(\d+) commits scanned", (run / "08-gitleaks.log").read_text(encoding="utf-8"))]
    if len(secrets) != 2 or 0 in secrets:
        raise SystemExit(f"REFUSED: the secret scan read {secrets} commits; expected regular and merge commits")
    pitr = json.loads((ROOT / OPS / "pitr_restore_drill.json").read_text(encoding="utf-8"))
    return {"ROUTES": routes[0], "LOGIN": routes[1], "OPEN": routes[2], "ROLE": routes[3] + routes[4], "OWN": routes[5], "GLREG": secrets[0], "GLMERGE": secrets[1],
            "NPM": sum(int(n) for n in re.findall(r"(?:package-lock\.json|Cargo\.lock): (\d+) locked packages", sca)),
            "SHIP": re.search(r"distinct packages, (\d+) of them in the release app", sca)[1],
            "BUILD": re.search(r"(\d+) fixable HIGH/CRITICAL in \d+ Android build tools", sca)[1],
            "ALERTS": len(re.findall(r"^\s*- alert:", (ROOT / "infra/observability/alerts.yml").read_text(encoding="utf-8"), re.M)),
            "RPO": f"{pitr['rpo']['data_volume_lost_s']:.0f}", "RTO": f"{pitr['recoveries']['data_volume_lost']['rto_s']['total']:.1f}"}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True, help="ACCEPTED pipeline run id under evidence/local-pipeline/")
    run = ROOT / "evidence/local-pipeline" / ap.parse_args().run
    summary = json.loads((run / "summary.json").read_text(encoding="utf-8"))
    stages = {s["stage"]: s["status"] for s in summary["stages"]}
    cases = collections.defaultdict(list)
    for t in ET.parse(run / "regression-junit.xml").getroot().iter("testcase"):
        ok = not any(t.find(x) is not None for x in ("failure", "error", "skipped"))
        cases[t.get("classname").replace(".", "/") + ".py"].append((t.get("name").split("[")[0], ok))
    debian = json.loads((ROOT / EV / "trivy_summary.json").read_text(encoding="utf-8"))["register_text"]
    index, problems, prio = names(), [], product_priorities()
    tokens = {**figures(run), "DEBIAN": debian}
    for name, key in (("rollback_drill", lambda d: d["v2"]["tag"]), ("incident_drill", lambda d: d["image"]), ("live_control_probe", lambda d: d["image"])):
        tag = key(json.loads((ROOT / EV / f"{name}.json").read_text(encoding="utf-8")))
        if tag != summary["image_tag"]:
            problems.append(f"{name}.json is about {tag}, not {summary['image_tag']}")
    drill = json.loads((ROOT / DRILL).read_text(encoding="utf-8"))
    if not any(x["ok"] and "recorded in the audit log" in x["action"] for x in drill["steps"]):
        problems.append("42: the drill did not find the refused attempt in the audit log")
    if len(prio) != 70:
        problems.append(f"control-mapping.md: {len(prio)} priorities read, expected 70")
    if summary["verdict"] != "ACCEPTED":
        problems.append(f"run {run.name} is {summary['verdict']}, not ACCEPTED")
    if set(index) != set(R) or len(R) != 82:
        problems.append(f"control list mismatch: {sorted(set(index) ^ set(R))}")

    def check(cid, ref):
        if ref.startswith("stage:"):
            n = int(ref[6:])
            if stages.get(n) != "PASS":
                problems.append(f"{cid}: pipeline stage {n} is {stages.get(n)}")
            return f"pipeline stage {n}"
        path, _, name = ref.partition("::")
        if path.startswith("tests/"):
            hit = [c for c in cases.get(path, []) if not name or c[0] == name]
            if not hit or not all(ok for _, ok in hit):
                problems.append(f"{cid}: {ref}: {len(hit)} matching, {sum(not ok for _, ok in hit)} not passed")
            return f"`{path}`" + (f" `{name}`" if name else f" ({len(hit)} passed)")
        if not (ROOT / path).exists():
            problems.append(f"{cid}: missing file {path}")
        return f"`{path}`"

    rows, nov = [], {r["control_id"]: r["inspection_status"] for r in csv.DictReader(NOV24.open(encoding="utf-8"))}
    for cid in index:
        if cid not in R:
            continue
        verdict, what, refs, gap = R[cid]
        for k, v in tokens.items():
            what, gap = what.replace(f"@{k}@", str(v)), gap.replace(f"@{k}@", str(v))
        if re.search(r"@[A-Z]+@", what + gap):
            problems.append(f"{cid}: unknown figure in the text")
        if verdict not in VERDICTS or (verdict == "PASS" and not refs) or (verdict in ("PARTIAL", "FAIL", "BLOCKED", "NOT VERIFIED") and not gap):
            problems.append(f"{cid}: verdict {verdict} without the evidence or gap it needs")
        rows.append([cid, index[cid][0], index[cid][1], prio.get(cid, index[cid][1]), verdict, what,
                     "; ".join(check(cid, r) for r in refs) or "code reading", gap, nov.get(cid, "")])
    if problems:
        print("REFUSED, nothing written:\n  " + "\n  ".join(problems))
        return 1

    count = collections.Counter(r[4] for r in rows)
    base, sai = [r for r in rows if not r[0].startswith("SAI")], [r for r in rows if r[0].startswith("SAI")]
    p0 = collections.Counter(r[4] for r in rows if r[3] == "P0")
    old = collections.Counter(nov.values())

    def line(label, rs):
        c = collections.Counter(r[4] for r in rs)
        return f"| {label} | " + " | ".join(str(c[v]) for v in VERDICTS) + f" | {len(rs)} |"
    md = ["# Security control register: 70 baseline controls + SAI-01 to SAI-12", "",
          f"- **Assessed:** {summary['generated_utc'][:10]}, on commit `{summary['source']['commit']}`",
          f"- **Pipeline run:** `{run.name}` ({summary['verdict']})",
          f"- **Drills:** the rollback and incident drills and the live control probe were run on this release (`{summary['image_tag']}`).",
          "- **Scope:** the local production stack on one Windows machine. A PASS here is not a public-production approval.",
          "- **Replaces:** the 2026-11-19 matrix (\"82/82 verified\"). That version was written by a script that always printed the same result, "
          "gave every control the same evidence sentence, cited two test files that do not exist, and used wrong names for controls 55-64 and 68-69.", "",
          "## Totals", "", "| | " + " | ".join(VERDICTS) + " | Total |", "|---|" + "---|" * (len(VERDICTS) + 1),
          line("Baseline 01-70", base), line("SAI-01 to SAI-12", sai), line("**All controls**", rows), line("of which P0 (reassessed)", [r for r in rows if r[3] == "P0"]), "",
          "2026-11-24 inspection, for comparison: " + ", ".join(f"{v} {old[v]}" for v in VERDICTS if old[v]) + ".", "",
          "**How to read it:** PASS means executed evidence on this commit. PARTIAL means the main protection works and the named gap is open. "
          "Every cited test passed in the run above; `scripts/security_audit_runner.py` refuses to write this file otherwise.", "",
          "## Open gaps", "", "| ID | Priority | Verdict | Gap |", "|---|---|---|---|"]
    order = {v: i for i, v in enumerate(["FAIL", "BLOCKED", "NOT VERIFIED", "PARTIAL"])}
    for r in sorted((r for r in rows if r[4] in order), key=lambda r: (r[3], order[r[4]], r[0])):
        md.append(f"| {r[0]} | {r[3]} | {r[4]} | {r[7]} |")
    md += ["", "## Full register", "", "| ID | Control | Workbook priority | Priority here | Verdict | Verified | Evidence | Limits | 2026-11-24 |", "|---|---|---|---|---|---|---|---|---|"]
    md += ["| " + " | ".join([r[0], r[1], r[2], r[3], f"**{r[4]}**", r[5], r[6], r[7] or "-", r[8]]) + " |" for r in rows]
    MATRIX.write_text("\n".join(md) + "\n", encoding="utf-8", newline="\n")
    CSV_OUT.parent.mkdir(parents=True, exist_ok=True)
    with CSV_OUT.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(["control_id", "control", "workbook_priority", "priority_here", "verdict", "verified", "evidence", "limits", "verdict_2026_11_24"])
        w.writerows(rows)
    print(json.dumps({"total": len(rows), **{v: count[v] for v in VERDICTS}, "p0": dict(p0)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
