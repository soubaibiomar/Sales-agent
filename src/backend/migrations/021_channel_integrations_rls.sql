-- =============================================================================
-- 021: Row-Level Security on tenant_channel_integrations
-- =============================================================================
-- Found by the local pipeline's migration validation (2026-11-30): this table, which holds
-- every tenant's channel/payment/carrier/telephony integrations and their (encrypted)
-- webhook secrets, never had RLS. Inbound webhooks resolve the owning tenant from the
-- provider asset before any tenant context exists, so the application role could read
-- all tenants' rows.
--
-- Now: FORCE RLS with the standard tenant policy, and pre-tenant routing goes through a
-- narrowly scoped SECURITY DEFINER function that returns only the owning tenant id and
-- the active flag for one (channel_type, provider_asset_id) pair (globally unique).
CREATE OR REPLACE FUNCTION channel_resolve_tenant(p_channel_type TEXT, p_provider_asset_id TEXT)
RETURNS TABLE (tenant_id VARCHAR, is_active BOOLEAN)
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
    SELECT i.tenant_id, i.is_active
    FROM tenant_channel_integrations i
    WHERE i.channel_type = upper(p_channel_type)
      AND i.provider_asset_id = p_provider_asset_id
    LIMIT 2;
$$;

REVOKE ALL ON FUNCTION channel_resolve_tenant(TEXT, TEXT) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION channel_resolve_tenant(TEXT, TEXT) TO sales_app_user;

ALTER TABLE tenant_channel_integrations ENABLE ROW LEVEL SECURITY;
ALTER TABLE tenant_channel_integrations FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation_tenant_channel_integrations ON tenant_channel_integrations;
CREATE POLICY tenant_isolation_tenant_channel_integrations ON tenant_channel_integrations
    AS PERMISSIVE FOR ALL TO PUBLIC
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), ''))
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), ''));
