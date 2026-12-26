# C13 — External Providers: verification report (2026-12-19)

Status: **PASS (Local Wire Lab)**. Every adapter was exercised over real local sockets against dev PostgreSQL
(`sales_app_user`, FORCE RLS). Meta WABA, the SMS aggregator, Stripe/CMI and a sending domain with SPF/DKIM are
**BLOCKED (owner)**: no live or sandbox account was used, and no request left the machine.
Branch `feat/selia-commercial-production`, base `41ae59b`, uncommitted, awaiting owner review.

## 1. The four confirmed defects

| Defect | Before | After | Proof (wire lab, real PostgreSQL) |
|---|---|---|---|
| 1. Fake delivery (`notifications/orchestrator.py`) | Enqueue wrote `DELIVERED` | Enqueue writes `QUEUED`; the worker moves it to `PROCESSING` → `SENT` (provider id stored); only signed callbacks set `DELIVERED` / `READ` / `BOUNCED`; transitions are monotonic | `QUEUED` → `SENT` (`wamid.…`) → forged callback `401` → `DELIVERED` → replay `duplicate_ignored` → `READ` → late `sent` applied 0 → final `READ` |
| 2. Email inbound auth (`integrations/email.py`) | Plain `==` Bearer token; missing SPF/DKIM defaulted to `pass` | HMAC-SHA256 over `"<ts>.<body>"` with `compare_digest` and a 300 s window; SPF and DKIM must both be `pass` | old Bearer `401`, bad HMAC `401`, stale timestamp `401`, missing SPF `403`, DKIM fail `403`, SPF softfail `403`, valid `200` |
| 3. Dedup key (`api/channels.py`, 3 sites) | `hash(raw_body)`: salted per process | `sha256(raw_body)` (`wa_body_…`, `em_…`, `call_…`) | Two subprocesses with different `PYTHONHASHSEED`: SHA-256 equal, `hash()` different |
| 4. Opt-outs in a process-local `set` | Lost on restart; invisible to other workers; STOP could attach to the tenant's first contact | `notification_opt_outs` (migration 028, FORCE RLS, append-only for the app role) plus `channel_identities.is_opted_out`; re-checked at send time | STOP written by a separate OS process: marketing `CANCELLED`, security `SENT`; an opt-out recorded after enqueue cancels the queued marketing message with no provider call |

## 2. Architecture, migration and configuration

- **Providers** (`src/backend/integrations/providers/`):
  - `base.py`: `ProviderReceipt`, modes (`disabled | simulator | adapter | sandbox | live`), and a resilient HTTP client. Connect/read timeouts are explicit. Retries are bounded and only for 429, 5xx and network errors, honouring `Retry-After` with jitter. It also has a circuit breaker, `Idempotency-Key` headers and an outbound endpoint policy (SSRF).
  - `payments.py`: Stripe-shaped gateway using integer minor units and ISO 4217. An ambiguous timeout is reconciled by looking the object up at the provider before the single retry.
  - `messaging.py`: WhatsApp Cloud, Twilio-shaped SMS and SMTP.
  - `registry.py`: outbox dispatcher and `SmsOtpDeliveryAdapter`.
  - `webhook_auth.py`: relay HMAC and Twilio signature.
- **Lifecycle:**
  - `notifications/lifecycle.py` holds the monotonic status ranks.
  - `notifications/callbacks.py` applies verified status updates, tenant-scoped and `FOR UPDATE`.
- **Routes:**
  - `api/channels.py`: WhatsApp `statuses` processing, `POST /channels/webhooks/sms/{tenant}` (Twilio signature) and `POST /channels/webhooks/email-events/{tenant}` (relay HMAC). Hard bounces and complaints record a marketing suppression; soft bounces are ignored.
- **Worker:** `worker.py` now dispatches through the configured adapters instead of the always-failing default. The outbox records the provider receipt. `Retry-After` sets `next_retry_at`. Terminal errors dead-letter at once. Redrive only accepts `DEAD_LETTER` events.
- **Payments:**
  - `domains/payments/service.py`: in networked mode, intents are created at the provider and never start `SUCCEEDED`, and direct confirmation is refused.
  - Refunds keep four-eyes approval, step-up MFA and the ceiling; `PROCESSING` refunds count against the ceiling. `charge.refunded` completes them after an amount check.
  - `payment_failed` no longer downgrades a succeeded intent.
- **n8n** (`integrations/n8n.py`): sends a real signed POST, but only to the configured URL; a destination supplied by the caller is refused, which closes a pre-existing SSRF. The denylist is checked before any network call.
- **Migration 028** (`src/backend/migrations/028_external_provider_lifecycle.sql`, rollback in `migrations/rollback/`, mirrored in `infra/init-db.sql`):
  - Adds provider receipt and lifecycle columns to `notification_logs` and `outbox_events`.
  - Widens `chk_notif_log_status`. The wire lab found that the pre-028 check rejected `QUEUED`.
  - Adds the `notification_opt_outs` table and backfills it from `channel_identities`.
  - `python -m scripts.c13.migration_028_cycle`: reset → up → down → up, `cycle_ok: true` (`evidence/commercial/c13_migration_028_cycle.json`). The rollback is lossy by necessity: it maps the new states back onto the pre-028 vocabulary.
- **Config** (`core/config.py`, `.env.example`): each channel has a mode, credentials (`SecretStr`), a base URL and an `*_OWNER_ACTIVATED` flag, following the C03 ElevenLabs pattern. Outside development, startup fails closed on:
  - `simulator` or `adapter` mode;
  - `sandbox`/`live` without owner activation;
  - missing or placeholder credentials;
  - non-https endpoints;
  - plain SMTP.

  Settings errors no longer echo raw input values. Before this change, a refused startup printed part of the settings dict, including credentials. Messaging defaults to `disabled`; payments default to `simulator`, which is accepted in development only.

## 3. Wire-level channel matrix

`python -m scripts.c13.live_external_providers_wire` → `evidence/commercial/c13_external_providers_wire_live.json`: 14 tests passed.

| Channel | Wire tests | Faults covered | Status |
|---|---|---|---|
| Payments | PaymentIntent create, provider search, refund, Stripe-signed webhooks through `/payments/webhook` | Late answer (ambiguous timeout) → reconciled, created once; forged `403`, stale `403`, amount mismatch `400`, replay `duplicate_ignored`; self-approval and no-MFA refused; ceiling counts `PROCESSING` | adapter (wire-verified local); sandbox/live **BLOCKED (owner)** |
| WhatsApp | Graph `/{id}/messages` → `wamid`; `X-Hub-Signature-256` statuses | Forged, replayed and out-of-order callbacks; media URL to a private host refused before the network; 429 + `Retry-After: 1` retried inline with the same key | adapter (wire-verified local); WABA **BLOCKED (owner)** |
| SMS / OTP | Twilio-shaped `Messages.json` → `SM…`; `X-Twilio-Signature` status callback; voice OTP through `VoiceSessionService` | Forged `401`, replay ignored; OTP delivered and verified; OTP with SMS disabled → `OtpDeliveryUnavailableError` (fail closed) | adapter (wire-verified local); aggregator **BLOCKED (owner)** |
| Email | SMTP to a local ESMTP sink (Message-ID matches); signed relay events | Forged event `401`; hard bounce → `BOUNCED` + suppression; marketing then `CANCELLED`, transactional still `QUEUED` | adapter (wire-verified local); SPF/DKIM domain **BLOCKED (owner)** |
| n8n | Signed POST verified by the receiver | 6 prohibited actions blocked with 0 requests sent; caller-chosen URL refused | adapter (wire-verified local) |
| Outbox / DLQ | Worker → adapters → receipts | 429 `Retry-After: 5` → retry scheduled +5.5 s, early pass skipped, then `SENT`; sustained 503 → breaker open → DLQ after 3 rounds (4 HTTP calls) → `FAILED` + 1 audit → redrive → `SENT`, same idempotency key on all 5 attempts, second redrive refused | PASS (local) |
| Production validator | 6 negative cases + 2 accepted | simulator, adapter, no activation, placeholder, http endpoint, plain SMTP | PASS |

## 4. Residual risks and open items

- Meta and Twilio do not document request idempotency. Selia sends a key, but a duplicate message after an ambiguous timeout is possible on those providers.
- Twilio and WhatsApp callbacks carry no signed timestamp. Replays are absorbed by dedup and monotonic transitions.
- The provider refund call runs inside the approval transaction while the order row is locked, bounded by the client timeouts.
- Rows marked `DELIVERED` before 028 cannot be told apart from real deliveries except by `provider_status IS NULL`.
- The payment lifecycle keeps the existing intent statuses rather than a full `CREATED → … → SETTLED` model: **PARTIAL**.
- The local production stack's git-ignored env must set `PAYMENT_PROVIDER_MODE=disabled` (or an activated sandbox), otherwise startup now fails closed. This affects C15.
- The DLQ audit payload still contains the recipient (existing behaviour).
