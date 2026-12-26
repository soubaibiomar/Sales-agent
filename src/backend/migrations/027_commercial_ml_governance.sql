-- =============================================================================
-- 027: Commercial ML governance (C12) - tenant opt-in, eligibility floors and an
-- append-only training / promotion run log. Both tables are tenant-scoped under
-- FORCE ROW LEVEL SECURITY.
--
-- * Training is opt-in and fails closed: ml_training_authorized defaults to false and
--   cannot be true without an authorising actor, a timestamp and a consent version.
-- * Eligibility thresholds are configurable per tenant but CHECK constraints keep them
--   at or above the platform floors: a tenant can make its gate stricter, never weaker.
-- * commercial_ml_runs is append-only for the application role: a promotion or a
--   rollback is a new row that points at the trained run (parent_run_id), never an UPDATE.
-- Rollback: src/backend/migrations/rollback/027_commercial_ml_governance.down.sql
-- =============================================================================
CREATE TABLE IF NOT EXISTS tenant_ml_governance (
    tenant_id VARCHAR(36) PRIMARY KEY REFERENCES tenants(id) ON DELETE CASCADE,
    ml_training_authorized BOOLEAN NOT NULL DEFAULT false,
    authorized_by VARCHAR(36),
    authorized_at TIMESTAMPTZ,
    consent_version VARCHAR(40),
    min_lead_closed INTEGER NOT NULL DEFAULT 30 CHECK (min_lead_closed >= 30),
    min_lead_class_count INTEGER NOT NULL DEFAULT 5 CHECK (min_lead_class_count >= 5),
    min_churn_accounts INTEGER NOT NULL DEFAULT 25 CHECK (min_churn_accounts >= 25),
    min_churn_observed_days INTEGER NOT NULL DEFAULT 60 CHECK (min_churn_observed_days >= 60),
    min_churn_class_count INTEGER NOT NULL DEFAULT 5 CHECK (min_churn_class_count >= 5),
    min_forecast_sales_days INTEGER NOT NULL DEFAULT 14 CHECK (min_forecast_sales_days >= 14),
    min_roc_auc NUMERIC(4,3) NOT NULL DEFAULT 0.600 CHECK (min_roc_auc >= 0.600 AND min_roc_auc <= 0.990),
    updated_by VARCHAR(36),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT ck_tmg_authorization_is_attributed CHECK (
        NOT ml_training_authorized
        OR (authorized_by IS NOT NULL AND authorized_at IS NOT NULL AND consent_version IS NOT NULL)
    )
);

CREATE TABLE IF NOT EXISTS commercial_ml_runs (
    id VARCHAR(36) PRIMARY KEY,
    tenant_id VARCHAR(36) NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    model_family VARCHAR(32) NOT NULL CHECK (model_family IN ('lead_scoring', 'churn', 'forecast_backtest')),
    data_source VARCHAR(32) NOT NULL CHECK (data_source IN ('tenant_historical', 'synthetic_bootstrap')),
    parent_run_id VARCHAR(36),
    dataset_sha256 VARCHAR(64),
    feature_schema_sha256 VARCHAR(64),
    row_count INTEGER CHECK (row_count IS NULL OR row_count >= 0),
    window_start TIMESTAMPTZ,
    window_end TIMESTAMPTZ,
    split_strategy VARCHAR(16) NOT NULL DEFAULT 'temporal' CHECK (split_strategy = 'temporal'),
    metrics_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    baseline_metrics_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    gate_passed BOOLEAN NOT NULL DEFAULT false,
    gate_reasons JSONB NOT NULL DEFAULT '[]'::jsonb,
    mlflow_run_id VARCHAR(64),
    mlflow_model_name VARCHAR(200),
    mlflow_model_version VARCHAR(16),
    status VARCHAR(16) NOT NULL CHECK (status IN ('trained', 'rejected_gate', 'promoted', 'rolled_back')),
    reason VARCHAR(256),
    triggered_by VARCHAR(36) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    -- a promoted / rolled-back event always points at a version that passed the gate
    CONSTRAINT ck_cmr_lifecycle_needs_passed_gate CHECK (status NOT IN ('promoted', 'rolled_back') OR gate_passed),
    CONSTRAINT ck_cmr_rejected_means_failed_gate CHECK (status <> 'rejected_gate' OR NOT gate_passed)
);
CREATE INDEX IF NOT EXISTS ix_commercial_ml_runs_tenant_family_created
    ON commercial_ml_runs (tenant_id, model_family, created_at DESC);

ALTER TABLE tenant_ml_governance ENABLE ROW LEVEL SECURITY;
ALTER TABLE tenant_ml_governance FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation_tenant_ml_governance ON tenant_ml_governance;
CREATE POLICY tenant_isolation_tenant_ml_governance ON tenant_ml_governance
    USING (tenant_id = current_setting('app.current_tenant_id', true))
    WITH CHECK (tenant_id = current_setting('app.current_tenant_id', true));

ALTER TABLE commercial_ml_runs ENABLE ROW LEVEL SECURITY;
ALTER TABLE commercial_ml_runs FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation_commercial_ml_runs ON commercial_ml_runs;
CREATE POLICY tenant_isolation_commercial_ml_runs ON commercial_ml_runs
    USING (tenant_id = current_setting('app.current_tenant_id', true))
    WITH CHECK (tenant_id = current_setting('app.current_tenant_id', true));

-- Schema default privileges grant arwd on new tables: narrow them explicitly.
REVOKE DELETE, TRUNCATE ON tenant_ml_governance FROM sales_app_user;
GRANT SELECT, INSERT, UPDATE ON tenant_ml_governance TO sales_app_user;
REVOKE UPDATE, DELETE, TRUNCATE ON commercial_ml_runs FROM sales_app_user;
GRANT SELECT, INSERT ON commercial_ml_runs TO sales_app_user;
