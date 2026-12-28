# ADR-014: Local RS256 Identity Issuer with Rotating Keys and JWKS

## Status
Accepted (Group C remediation, 2026-12-03). Refines ADR-006, which named "Keycloak or equivalent IdP".

## Date
2026-12-03

## Context
Tokens were HS256 JWTs signed with one shared secret (`JWT_SECRET_KEY`). Every verifier
therefore held the signing secret, there was no key identifier, no published verification
key and no rotation. ADR-006 and Step 02 require OIDC-style RS256 tokens verified with public
keys (JWKS) and automated rotation.

Constraints: everything runs locally (AGENTS.md section 9, owner decision 2026-11-30); the
16 GB host is already memory-bound (the sixth pipeline run failed on Docker VM memory), so a
Keycloak container (~0.7-1 GB) is a real cost; MFA (TOTP with replay protection), tenant
switching, session families and refresh-token reuse detection already live in the platform
and must be preserved.

## Decision
1. **The platform is its own local issuer.** `src/backend/core/signing_keys.py` signs access,
   refresh and MFA-pending tokens with RS256 (3072-bit). Public keys are published at
   `/.well-known/jwks.json`, discovery at `/.well-known/openid-configuration`. No cloud service.
2. **Keys in PostgreSQL** (`identity_signing_keys`, migration 023), shared by every API worker
   and the worker process; private keys AES-256-GCM encrypted with a key derived from
   `JWT_SECRET_KEY` (no new secret; it no longer signs anything). Retired and revoked keys keep
   no private key. Partial unique indexes allow one `active` and one `next` key.
3. **Rotation**: `next` (published, not signing) -> `active` -> `retired` (verifies until
   retirement + refresh lifetime) -> dropped from JWKS. The worker rotates every
   `JWT_KEY_ROTATION_DAYS` (30), publishing the next key at least one hour before promotion.
   Emergency: `python -m src.backend.core.signing_keys rotate --now` / `revoke <kid>`; revocation
   reaches every worker within the 60 s key-ring refresh, an unknown kid triggers an immediate
   reload.
4. **Strict verification**: alg pinned to RS256 (HS256, `none` and algorithm confusion
   rejected), known usable kid required, `iss`, `aud`, `exp` (no leeway), `iat`, `sub`, `jti`
   required. Only `type=access` tokens authenticate API calls.
5. **MFA-pending tokens** (password verified, TOTP not yet) get `type=mfa_pending` and are
   accepted only by `/auth/mfa/verify`. Before this change they were ordinary access tokens
   carrying the user's roles, so role-based permission checks accepted them without MFA.
6. **Preserved**: TOTP with replay protection, session families, refresh rotation and reuse
   revocation, jti / family revocation table, tenant switching and RLS binding: all claims and
   checks are unchanged apart from the signature algorithm.
7. **Fail closed**: outside development the key ring refuses to issue or accept tokens until
   it has loaded its keys; API startup fails if they cannot be loaded. Development and tests
   without a database use an ephemeral in-process key.

## Consequences
- Deployment invalidates every outstanding HS256 token: users sign in again once.
- A separate component (voice gateway, reporting service, an external IdP bridge) can verify
  tokens from the JWKS without any secret.
- An external OIDC provider (Keycloak) can be added later as a second trusted issuer without
  changing the verification rules; it is not needed for a local single-platform deployment.
- Verified by `tests/security/test_group_c_identity_rs256.py` (unit + real PostgreSQL rotation)
  and pipeline stage 20 (release image through the proxy: JWKS verification, algorithm
  confusion, `alg=none`, MFA-pending confinement).
