-- =============================================================================
-- 024: Persistent Multi-Tenant Telephony Configuration (Phase C07 — Task 04)
-- =============================================================================
CREATE TABLE IF NOT EXISTS tenant_telephony_configs (
    id VARCHAR(36) PRIMARY KEY,
    tenant_id VARCHAR(36) NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    endpoint_name VARCHAR(64) NOT NULL,
    inbound_destination VARCHAR(32) NOT NULL UNIQUE,
    assigned_agent_role VARCHAR(64) NOT NULL DEFAULT 'customer_voice_agent',
    is_enabled BOOLEAN NOT NULL DEFAULT true,
    supported_languages JSONB NOT NULL DEFAULT '["fr-FR","en-US","ar-MA"]'::jsonb,
    business_hours_start_hour INTEGER NOT NULL DEFAULT 8 CHECK (business_hours_start_hour >= 0 AND business_hours_start_hour <= 23),
    business_hours_end_hour INTEGER NOT NULL DEFAULT 19 CHECK (business_hours_end_hour >= 1 AND business_hours_end_hour <= 24),
    timezone VARCHAR(64) NOT NULL DEFAULT 'Africa/Casablanca',
    max_concurrent_calls INTEGER NOT NULL DEFAULT 5 CHECK (max_concurrent_calls >= 1 AND max_concurrent_calls <= 100),
    human_escalation_ext VARCHAR(32) NOT NULL DEFAULT '2000',
    allow_outbound_calls BOOLEAN NOT NULL DEFAULT false,
    recording_enabled BOOLEAN NOT NULL DEFAULT false,
    recording_retention_days INTEGER NOT NULL DEFAULT 90 CHECK (recording_retention_days >= 1 AND recording_retention_days <= 90),
    config_version INTEGER NOT NULL DEFAULT 1 CHECK (config_version >= 1),
    updated_by VARCHAR(36),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS ix_tenant_telephony_configs_tenant_id
    ON tenant_telephony_configs (tenant_id);

ALTER TABLE tenant_telephony_configs ENABLE ROW LEVEL SECURITY;
ALTER TABLE tenant_telephony_configs FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS tenant_telephony_configs_isolation ON tenant_telephony_configs;
CREATE POLICY tenant_telephony_configs_isolation ON tenant_telephony_configs
    USING (tenant_id = current_setting('app.current_tenant_id', true))
    WITH CHECK (tenant_id = current_setting('app.current_tenant_id', true));

-- Authoritative SECURITY DEFINER destination lookup for inbound SIP/AudioSocket routing
-- (resolves destination -> tenant_id before tenant session context is set, without exposing other rows).
CREATE OR REPLACE FUNCTION resolve_telephony_destination(p_destination TEXT)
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

GRANT SELECT, INSERT, UPDATE, DELETE ON tenant_telephony_configs TO sales_app_user;
REVOKE ALL ON FUNCTION resolve_telephony_destination(TEXT) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION resolve_telephony_destination(TEXT) TO sales_app_user;
