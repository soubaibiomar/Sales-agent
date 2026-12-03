-- =============================================================================
-- 023: RS256 identity signing keys (Group C: OIDC/RS256)
-- =============================================================================
-- Tokens move from one shared HS256 secret to RS256 keys identified by kid and published as
-- JWKS (/.well-known/jwks.json). Platform-level table (no tenant_id): keys sign tokens for
-- every tenant; tenant isolation stays in the token claims, the auth middleware and RLS.
-- Private keys are AES-256-GCM encrypted by the application (src/backend/core/signing_keys.py);
-- retired and revoked keys keep no private key at all. At most one active and one next key.
CREATE TABLE IF NOT EXISTS identity_signing_keys (
    kid VARCHAR(64) PRIMARY KEY,
    algorithm VARCHAR(16) NOT NULL DEFAULT 'RS256' CHECK (algorithm = 'RS256'),
    state VARCHAR(16) NOT NULL CHECK (state IN ('next', 'active', 'retired', 'revoked')),
    public_key_pem TEXT NOT NULL,
    private_key_encrypted TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    activated_at TIMESTAMPTZ,
    retired_at TIMESTAMPTZ,
    verify_until TIMESTAMPTZ,
    CHECK (state IN ('next', 'active') OR private_key_encrypted IS NULL)
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_identity_signing_keys_one_active ON identity_signing_keys (state) WHERE state = 'active';
CREATE UNIQUE INDEX IF NOT EXISTS ux_identity_signing_keys_one_next ON identity_signing_keys (state) WHERE state = 'next';
GRANT SELECT, INSERT, UPDATE ON identity_signing_keys TO sales_app_user;
