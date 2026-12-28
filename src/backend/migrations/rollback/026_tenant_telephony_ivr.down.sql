-- Rollback of 026_tenant_telephony_ivr.sql (manual, owner connection). Restores the 024 function signature,
-- then drops the IVR columns. Kept outside the migrations directory so the forward runner never executes it.
BEGIN;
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
    config_version INTEGER
)
LANGUAGE sql
SECURITY DEFINER
SET search_path = public
AS $$
    SELECT
        t.id, t.tenant_id, t.endpoint_name, t.assigned_agent_role, t.is_enabled,
        t.max_concurrent_calls, t.human_escalation_ext, t.recording_enabled,
        t.recording_retention_days, t.config_version
    FROM tenant_telephony_configs t
    WHERE t.inbound_destination = p_destination
      AND t.is_enabled = true
    LIMIT 1;
$$;
REVOKE ALL ON FUNCTION resolve_telephony_destination(TEXT) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION resolve_telephony_destination(TEXT) TO sales_app_user;
ALTER TABLE tenant_telephony_configs
    DROP CONSTRAINT IF EXISTS ck_ttc_ivr_language_map_object,
    DROP CONSTRAINT IF EXISTS ck_ttc_ivr_default_language,
    DROP CONSTRAINT IF EXISTS ck_ttc_ivr_timeout_ms,
    DROP COLUMN IF EXISTS ivr_enabled,
    DROP COLUMN IF EXISTS ivr_language_map,
    DROP COLUMN IF EXISTS ivr_default_language,
    DROP COLUMN IF EXISTS ivr_timeout_ms;
DELETE FROM schema_migrations WHERE version = '026';
COMMIT;
