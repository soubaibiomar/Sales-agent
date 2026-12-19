-- =============================================================================
-- 022: Recording retention enforcement, legal holds, tenant retention policies
-- =============================================================================
-- F-13 follow-up (Group C): the retention job deleted only recording metadata; the audio
-- objects were left to an object-store lifecycle rule that never existed. The job now
-- deletes the object itself, verifies it is gone, and only then deletes the row, recording
-- an audit event. These columns support that:
--   * legal_hold*: an authorized hold (tenant_admin with MFA, audited) exempts a recording
--     from purging until released;
--   * deletion_attempts / last_deletion_error / next_deletion_attempt_at: a failed storage
--     deletion keeps the row and is retried with backoff (idempotent: deleting an already
--     absent object is a success).
-- tenant_retention_policies lets a tenant SHORTEN its retention (AGENTS.md section 7
-- maxima: audio 90 days, transcripts 365 days); it can never extend beyond them.
ALTER TABLE voice_recordings ADD COLUMN IF NOT EXISTS legal_hold BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE voice_recordings ADD COLUMN IF NOT EXISTS legal_hold_reason TEXT;
ALTER TABLE voice_recordings ADD COLUMN IF NOT EXISTS legal_hold_set_by VARCHAR(36);
ALTER TABLE voice_recordings ADD COLUMN IF NOT EXISTS legal_hold_set_at TIMESTAMPTZ;
ALTER TABLE voice_recordings ADD COLUMN IF NOT EXISTS deletion_attempts INTEGER NOT NULL DEFAULT 0;
ALTER TABLE voice_recordings ADD COLUMN IF NOT EXISTS last_deletion_error TEXT;
ALTER TABLE voice_recordings ADD COLUMN IF NOT EXISTS next_deletion_attempt_at TIMESTAMPTZ;
CREATE INDEX IF NOT EXISTS ix_voice_recordings_retention_due
    ON voice_recordings (tenant_id, expires_at) WHERE legal_hold = FALSE;

CREATE TABLE IF NOT EXISTS tenant_retention_policies (
    tenant_id VARCHAR(36) PRIMARY KEY REFERENCES tenants(id) ON DELETE CASCADE,
    audio_days INTEGER NOT NULL CHECK (audio_days BETWEEN 1 AND 90),
    transcript_days INTEGER NOT NULL CHECK (transcript_days BETWEEN 1 AND 365),
    updated_by VARCHAR(36),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
ALTER TABLE tenant_retention_policies ENABLE ROW LEVEL SECURITY;
ALTER TABLE tenant_retention_policies FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation_tenant_retention_policies ON tenant_retention_policies;
CREATE POLICY tenant_isolation_tenant_retention_policies ON tenant_retention_policies AS PERMISSIVE FOR ALL TO PUBLIC
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), ''))
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), ''));
GRANT SELECT, INSERT, UPDATE ON tenant_retention_policies TO sales_app_user;

INSERT INTO permissions (id, code, description, domain) VALUES
    ('perm_recordings_legal_hold', 'recordings:legal_hold', 'Place or release a legal hold on voice recordings (step-up MFA, audited)', 'VOICE'),
    ('perm_recordings_retention', 'recordings:retention', 'Shorten the tenant recording and transcript retention (step-up MFA, audited)', 'VOICE')
ON CONFLICT (code) DO NOTHING;
