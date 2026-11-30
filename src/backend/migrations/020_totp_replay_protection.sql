-- =============================================================================
-- 020: TOTP replay protection
-- =============================================================================
-- A TOTP code stays valid for its 30-second step plus one step of clock drift each
-- side. Without a record of the last consumed step, a captured code could be replayed
-- (login MFA, approvals, refunds, credit notes, voice step-up). The application
-- advances this column with a conditional UPDATE and rejects any step <= it.
ALTER TABLE users ADD COLUMN IF NOT EXISTS mfa_last_used_step BIGINT;
