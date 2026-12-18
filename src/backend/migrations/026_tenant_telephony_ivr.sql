-- =============================================================================
-- 026: Per-tenant DTMF language-selection IVR for inbound SIP calls (C05 extension)
-- =============================================================================
-- Opt-in per tenant (ivr_enabled defaults to false: existing destinations keep their behaviour).
-- ivr_language_map NULL = platform default {"1":"en-US","2":"fr-FR","3":"ar-MA"}; keys 1-9 only
-- ('0' human transfer and '*' replay are reserved and enforced in src/backend/voice/language_ivr.py).
-- Rollback: src/backend/migrations/rollback/026_tenant_telephony_ivr.down.sql
ALTER TABLE tenant_telephony_configs
    ADD COLUMN IF NOT EXISTS ivr_enabled BOOLEAN NOT NULL DEFAULT false,
    ADD COLUMN IF NOT EXISTS ivr_language_map JSONB,
    ADD COLUMN IF NOT EXISTS ivr_default_language VARCHAR(16) NOT NULL DEFAULT 'fr-FR',
    ADD COLUMN IF NOT EXISTS ivr_timeout_ms INTEGER NOT NULL DEFAULT 5000;

ALTER TABLE tenant_telephony_configs DROP CONSTRAINT IF EXISTS ck_ttc_ivr_language_map_object;
ALTER TABLE tenant_telephony_configs ADD CONSTRAINT ck_ttc_ivr_language_map_object
    CHECK (ivr_language_map IS NULL OR (jsonb_typeof(ivr_language_map) = 'object'
           AND NOT (ivr_language_map ?| ARRAY['0', '*', '#'])));
ALTER TABLE tenant_telephony_configs DROP CONSTRAINT IF EXISTS ck_ttc_ivr_default_language;
ALTER TABLE tenant_telephony_configs ADD CONSTRAINT ck_ttc_ivr_default_language
    CHECK (ivr_default_language IN ('fr-FR', 'en-US', 'ar-MA', 'ary-Arab'));
ALTER TABLE tenant_telephony_configs DROP CONSTRAINT IF EXISTS ck_ttc_ivr_timeout_ms;
ALTER TABLE tenant_telephony_configs ADD CONSTRAINT ck_ttc_ivr_timeout_ms
    CHECK (ivr_timeout_ms BETWEEN 2000 AND 15000);

-- The SECURITY DEFINER destination lookup now also returns the IVR settings (return type changes,
-- so the function is dropped and recreated; privileges are re-applied exactly as in 024).
DROP FUNCTION IF EXISTS resolve_telephony_destination(TEXT);
CREATE FUNCTION resolve_telephony_destination(p_destination TEXT)
RETURNS TABLE (
    id VARCHAR(36),
    tenant_id VARCHAR(36),
    endpoint_name VARCHAR(64),
    assigned_agent_role VARCHAR(64),
    is_enabled BOOLEAN,
    max_concurrent_calls INTEGER,
    human_escalation_ext VARCHAR(32),
    recording_enabled BOOLEAN,
    recording_retention_days INTEGER,
    config_version INTEGER,
    ivr_enabled BOOLEAN,
    ivr_language_map JSONB,
    ivr_default_language VARCHAR(16),
    ivr_timeout_ms INTEGER
)
LANGUAGE sql
SECURITY DEFINER
SET search_path = public
AS $$
    SELECT
        t.id, t.tenant_id, t.endpoint_name, t.assigned_agent_role, t.is_enabled,
        t.max_concurrent_calls, t.human_escalation_ext, t.recording_enabled,
        t.recording_retention_days, t.config_version,
        t.ivr_enabled, t.ivr_language_map, t.ivr_default_language, t.ivr_timeout_ms
    FROM tenant_telephony_configs t
    WHERE t.inbound_destination = p_destination
      AND t.is_enabled = true
    LIMIT 1;
$$;

REVOKE ALL ON FUNCTION resolve_telephony_destination(TEXT) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION resolve_telephony_destination(TEXT) TO sales_app_user;
