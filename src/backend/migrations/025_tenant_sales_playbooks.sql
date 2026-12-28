-- =============================================================================
-- 025: Persistent, versioned tenant sales playbooks (SSI-04)
-- Append-only version history; the active pointer lives in tenant_sales_playbooks.
-- Mandatory safeguards (opt-out, rejection, discount authority, quote confirmation,
-- claim verification, AI disclosure, human transfer) are enforced in code and are
-- NOT stored as configurable fields.
-- =============================================================================
CREATE TABLE IF NOT EXISTS tenant_sales_playbooks (
    id VARCHAR(36) PRIMARY KEY,
    tenant_id VARCHAR(36) NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    playbook_key VARCHAR(40) NOT NULL CHECK (playbook_key IN ('b2c_retail','b2c_consultative','b2b_smb','b2b_enterprise','customer_retention')),
    active_version INTEGER NOT NULL DEFAULT 1 CHECK (active_version >= 1),
    is_default BOOLEAN NOT NULL DEFAULT false,
    updated_by VARCHAR(36),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_sales_playbook_tenant_key UNIQUE (tenant_id, playbook_key)
);
CREATE INDEX IF NOT EXISTS ix_tenant_sales_playbooks_tenant_id ON tenant_sales_playbooks (tenant_id);
-- at most one default playbook per tenant
CREATE UNIQUE INDEX IF NOT EXISTS uq_sales_playbook_one_default ON tenant_sales_playbooks (tenant_id) WHERE is_default;

CREATE TABLE IF NOT EXISTS tenant_sales_playbook_versions (
    id VARCHAR(36) PRIMARY KEY,
    tenant_id VARCHAR(36) NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    playbook_key VARCHAR(40) NOT NULL,
    version INTEGER NOT NULL CHECK (version >= 1),
    config_json JSONB NOT NULL,
    config_sha256 VARCHAR(64) NOT NULL,
    change_note VARCHAR(300),
    created_by VARCHAR(36),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_sales_playbook_version UNIQUE (tenant_id, playbook_key, version)
);
CREATE INDEX IF NOT EXISTS ix_tenant_sales_playbook_versions_tenant_id ON tenant_sales_playbook_versions (tenant_id);

ALTER TABLE tenant_sales_playbooks ENABLE ROW LEVEL SECURITY;
ALTER TABLE tenant_sales_playbooks FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation_tenant_sales_playbooks ON tenant_sales_playbooks;
CREATE POLICY tenant_isolation_tenant_sales_playbooks ON tenant_sales_playbooks
    USING (tenant_id = current_setting('app.current_tenant_id', true))
    WITH CHECK (tenant_id = current_setting('app.current_tenant_id', true));

ALTER TABLE tenant_sales_playbook_versions ENABLE ROW LEVEL SECURITY;
ALTER TABLE tenant_sales_playbook_versions FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation_tenant_sales_playbook_versions ON tenant_sales_playbook_versions;
CREATE POLICY tenant_isolation_tenant_sales_playbook_versions ON tenant_sales_playbook_versions
    USING (tenant_id = current_setting('app.current_tenant_id', true))
    WITH CHECK (tenant_id = current_setting('app.current_tenant_id', true));

-- Version history is append-only for the application role: no UPDATE / DELETE grant.
GRANT SELECT, INSERT, UPDATE ON tenant_sales_playbooks TO sales_app_user;
-- Schema default privileges grant arwd on new tables: revoke explicitly to make history append-only.
REVOKE UPDATE, DELETE, TRUNCATE ON tenant_sales_playbook_versions FROM sales_app_user;
REVOKE DELETE, TRUNCATE ON tenant_sales_playbooks FROM sales_app_user;
GRANT SELECT, INSERT ON tenant_sales_playbook_versions TO sales_app_user;

-- Align the C07 telephony policy with the platform naming convention (tenant_isolation_<table>),
-- checked by the RLS coverage test; same expression, migration 024 left immutable.
DROP POLICY IF EXISTS tenant_telephony_configs_isolation ON tenant_telephony_configs;
DROP POLICY IF EXISTS tenant_isolation_tenant_telephony_configs ON tenant_telephony_configs;
CREATE POLICY tenant_isolation_tenant_telephony_configs ON tenant_telephony_configs
    USING (tenant_id = current_setting('app.current_tenant_id', true))
    WITH CHECK (tenant_id = current_setting('app.current_tenant_id', true));
