# Rate-limit policy (F-29)

Implementation: `src/backend/core/rate_limit.py`. Tests: `tests/security/test_group_c_rate_limits.py`
(unit + real TEST-stack Redis) and stage 20 `scripts/local/checks/staging_functional.py` (release image
through the Caddy proxy).

## Limits

| Operation | Dimension | Limit | Store |
|---|---|---|---|
| Failed authentication (401) on login, MFA verify, refresh, tenant switch | client IP + credential subject (e-mail, MFA challenge, refresh token or bearer token) | 10 failures / 5 min | Redis |
| Failed authentication (same endpoints) | client IP overall | 100 failures / 5 min | Redis |
| Wrong password for one account | account, any IP | 5 failures -> 15 min lock | PostgreSQL (`users.locked_until`) |
| Inbound calls | tenant + caller number | 20 / minute, 5 concurrent | Redis |

Successful authentications never count. Once a cap is reached the client gets `429` with
`Retry-After: 300`.

**Shared networks.** Guessing one account from an office NAT blocks only that account from that
address (subject cap), not colleagues behind the same IP. Password spraying across many accounts
is stopped by the per-IP cap, set high enough (100) that ordinary typos of many colleagues do not
reach it. Account-level brute force from many addresses is stopped by the database lockout.

**Client IP.** Only Caddy publishes ports. Caddy discards client-supplied `X-Forwarded-For`
(no `trusted_proxies` configured) and sets it from the real TCP peer; uvicorn `--proxy-headers`
takes it from there. Stage 20 sends forged `X-Forwarded-For`, `X-Real-IP` and `Forwarded`
headers on every attempt and requires the cap to trigger anyway.

**Storage.** Keys are `selia:rl:<environment>:<scope>:<tenant>:<sha256[:24]>`: no e-mail,
phone number or IP in Redis. Every key carries a TTL (window or slot lifetime); counters are
updated atomically by Lua scripts (`INCR` + `EXPIRE`, slot `INCR`/check/`DECR`).

## Redis unavailability

`RATE_LIMIT_REDIS_FAILURE_POLICY` (default `fail_closed` outside development; any unknown value
is treated as `fail_closed`, never as fail-open):

| Policy | Authentication endpoints | Call admission | Guarantee |
|---|---|---|---|
| `fail_closed` (production, staging) | `503` + `Retry-After: 30` | refused as busy (`503` + `Retry-After: 30`) | No attempt is admitted unmetered. Existing access tokens keep working; new logins, MFA, refresh and tenant switches wait for Redis. |
| `local_strict` (development / test, or an explicit operator choice) | per-process counters | per-process counters | Each of P processes (`RATE_LIMIT_LOCAL_PROCESSES` = replicas x workers) enforces `floor(limit / P)` (min 1), so the sum over all processes stays within the configured limit. Counters reset on process restart. |

Slot release never raises: a slot that cannot be released in Redis expires through its TTL
(4 h for calls). Every degraded decision increments `degraded_events`; the first one per outage
is logged at ERROR and recovery is logged when Redis answers again. Redis restart loses the
counters (Redis is ephemeral by design); limits start again from zero.
