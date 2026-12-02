# 21 — Group C follow-up: shared rate limits (F-29)

- **Branch:** `fix/group-a-p0-remediation`, after the local-pipeline reliability commit `c541bdb`.
- **Why now:** report 15 ("Still open after group C") left two F-29 gaps: the voice call-flood
  limiter was in memory and per process, and there was no limit on failed authentication.
  The other open items of that list are done (tenant switch: fixed and now exercised end to end
  in staging; local CI: ADR-013 pipeline) or larger work still open (OIDC/JWKS RS256, object
  storage lifecycle rule for recordings).

## What changed
| Area | Change |
|---|---|
| Shared counters | `src/backend/core/rate_limit.py`: Redis counters via atomic Lua (`INCR` + `EXPIRE` windows, bounded concurrency slots with a TTL that frees crashed holders). Keys `selia:rl:<environment>:<scope>:<tenant>:<sha256(identifier)[:24]>`: namespaced per environment and tenant; phone numbers, IPs and e-mails are never stored in clear. |
| Redis outage | Degrades to per-process counters (logged once) instead of blocking everyone or dropping the protection. Redis stays ephemeral (AGENTS.md 1.3): losing it only resets counters. |
| Voice call flood | `VoiceCallRateLimiter.acquire_call_slot_shared / release_call_slot_shared`, tenant-scoped, used by `/telephony/inbound` and `/telephony/status`. A call whose session creation fails releases its slot. |
| Authentication | `AuthFailureLimitMiddleware`: at most 30 failed (401) attempts per client IP per 5 minutes on login, MFA verify, refresh and tenant switch, across all workers; 429 with `Retry-After`. Successes never count (an office behind one NAT is not penalised by its own traffic). It sits inside `SecurityHeadersMiddleware`, so 429 answers keep the security headers. Per-account lockout (5 attempts) is unchanged. Behind Caddy the client IP is the peer address Caddy writes into `X-Forwarded-For` (uvicorn trusts it only from the internal network). |
| Dependency | `redis==8.2.0` pinned (pip-audit clean). The application had no Redis client package at all before. |
| Tests | `tests/security/test_group_c_rate_limits.py` (7): counters shared by two limiter instances on the TEST stack's real Redis, expiry, slots, tenant independence of call-flood limits, key privacy, Redis-down degradation, failed-login cap (successes do not count, 429 + Retry-After, other paths unaffected), middleware order. `tests/conftest.py` gives every test fresh in-process counters (no leakage between tests, no writes to a developer's Redis). Stage 20 checks the cap through the proxy and that the API did not fall back to process counters. |

## Still open
- OIDC/JWKS (RS256) identity; local HS256 JWTs remain.
- Object-storage lifecycle rule for recording objects (only metadata rows are purged).
- No general per-tenant API quota beyond SaaS quotas; only authentication and telephony are rate limited.
