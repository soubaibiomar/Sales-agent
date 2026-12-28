-- =============================================================================
-- 028: External provider lifecycle (C13) - provider receipts on the outbox and notification
-- logs, callback-driven delivery timestamps, and a durable tenant-scoped opt-out table.
--
-- * notification_logs gains the provider receipt (provider_name, provider_message_id,
--   provider_status) and delivered_at / read_at / failed_at, set only from verified provider
--   callbacks. New rows default to QUEUED (the old default PENDING and the old orchestrator's
--   enqueue-time DELIVERED are no longer written). Historical rows are left untouched; a
--   pre-028 "DELIVERED" row is recognisable by provider_status IS NULL.
-- * outbox_events records which provider accepted the event and its message id.
-- * notification_opt_outs replaces the per-process in-memory opt-out set: every worker and API
--   process reads the same rows under FORCE ROW LEVEL SECURITY. It does not need a contact, so
--   an unknown sender's STOP is never attached to another contact. The application role may
--   insert and read, never update or delete (erasure runs under the owner connection).
-- * Existing opted-out channel identities are copied in (idempotent).
-- Rollback: src/backend/migrations/rollback/028_external_provider_lifecycle.down.sql
-- =============================================================================
ALTER TABLE notification_logs ADD COLUMN IF NOT EXISTS outbox_event_id VARCHAR(36);
ALTER TABLE notification_logs ADD COLUMN IF NOT EXISTS provider_name VARCHAR(40);
ALTER TABLE notification_logs ADD COLUMN IF NOT EXISTS provider_message_id VARCHAR(255);
ALTER TABLE notification_logs ADD COLUMN IF NOT EXISTS provider_status VARCHAR(40);
ALTER TABLE notification_logs ADD COLUMN IF NOT EXISTS delivered_at TIMESTAMPTZ;
ALTER TABLE notification_logs ADD COLUMN IF NOT EXISTS read_at TIMESTAMPTZ;
ALTER TABLE notification_logs ADD COLUMN IF NOT EXISTS failed_at TIMESTAMPTZ;
ALTER TABLE notification_logs ALTER COLUMN status SET DEFAULT 'QUEUED';
-- Truthful lifecycle states (QUEUED -> PROCESSING -> SENT/FAILED -> DELIVERED/READ/BOUNCED; SIMULATED for
-- simulator mode). 'PENDING' stays valid for rows written before 028.
ALTER TABLE notification_logs DROP CONSTRAINT IF EXISTS chk_notif_log_status;
ALTER TABLE notification_logs ADD CONSTRAINT chk_notif_log_status CHECK (status IN (
    'PENDING', 'QUEUED', 'PROCESSING', 'SENT', 'DELIVERED', 'READ', 'FAILED', 'BOUNCED', 'SIMULATED', 'CANCELLED'));
CREATE INDEX IF NOT EXISTS ix_notif_logs_provider_message ON notification_logs (tenant_id, provider_message_id);
CREATE INDEX IF NOT EXISTS ix_notif_logs_outbox_event ON notification_logs (tenant_id, outbox_event_id);

ALTER TABLE outbox_events ADD COLUMN IF NOT EXISTS provider_name VARCHAR(40);
ALTER TABLE outbox_events ADD COLUMN IF NOT EXISTS provider_message_id VARCHAR(255);
CREATE INDEX IF NOT EXISTS ix_outbox_provider_message ON outbox_events (tenant_id, provider_message_id);

CREATE TABLE IF NOT EXISTS notification_opt_outs (
    id VARCHAR(36) PRIMARY KEY,
    tenant_id VARCHAR(36) NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    channel_type VARCHAR(30) NOT NULL,
    recipient_identifier VARCHAR(255) NOT NULL,
    scope VARCHAR(20) NOT NULL DEFAULT 'MARKETING' CHECK (scope IN ('MARKETING')),
    reason VARCHAR(40) NOT NULL DEFAULT 'STOP' CHECK (reason IN ('STOP', 'COMPLAINT', 'HARD_BOUNCE', 'ADMIN')),
    keyword VARCHAR(40),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_notification_opt_out UNIQUE (tenant_id, channel_type, recipient_identifier, scope)
);
CREATE INDEX IF NOT EXISTS ix_notification_opt_outs_tenant ON notification_opt_outs (tenant_id);

ALTER TABLE notification_opt_outs ENABLE ROW LEVEL SECURITY;
ALTER TABLE notification_opt_outs FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation_notification_opt_outs ON notification_opt_outs;
CREATE POLICY tenant_isolation_notification_opt_outs ON notification_opt_outs
    USING (tenant_id = current_setting('app.current_tenant_id', true))
    WITH CHECK (tenant_id = current_setting('app.current_tenant_id', true));

-- Schema default privileges grant arwd on new tables: narrow them explicitly.
REVOKE UPDATE, DELETE, TRUNCATE ON notification_opt_outs FROM sales_app_user;
GRANT SELECT, INSERT ON notification_opt_outs TO sales_app_user;

INSERT INTO notification_opt_outs (id, tenant_id, channel_type, recipient_identifier, scope, reason, created_at)
SELECT md5(ci.tenant_id || ':' || ci.channel_type || ':' || ci.identifier)::uuid::text,
       ci.tenant_id, ci.channel_type, ci.identifier, 'MARKETING', 'STOP', COALESCE(ci.opt_out_at, now())
FROM channel_identities ci
WHERE ci.is_opted_out
ON CONFLICT ON CONSTRAINT uq_notification_opt_out DO NOTHING;
