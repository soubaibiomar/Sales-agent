-- Rollback of 028_external_provider_lifecycle.sql (manual, owner connection). Drops the durable
-- opt-out table and the provider receipt / lifecycle columns. Kept outside the migrations directory
-- so the forward runner never executes it. Opt-outs recorded only in notification_opt_outs are lost
-- on rollback (pre-028 opt-outs remain on channel_identities.is_opted_out).
BEGIN;
DROP TABLE IF EXISTS notification_opt_outs;
DROP INDEX IF EXISTS ix_outbox_provider_message;
ALTER TABLE outbox_events DROP COLUMN IF EXISTS provider_message_id;
ALTER TABLE outbox_events DROP COLUMN IF EXISTS provider_name;
DROP INDEX IF EXISTS ix_notif_logs_outbox_event;
DROP INDEX IF EXISTS ix_notif_logs_provider_message;
-- Lossy by necessity: map post-028 states back onto the pre-028 vocabulary before restoring the check.
ALTER TABLE notification_logs DROP CONSTRAINT IF EXISTS chk_notif_log_status;
UPDATE notification_logs SET status = CASE status
    WHEN 'QUEUED' THEN 'PENDING' WHEN 'PROCESSING' THEN 'PENDING' WHEN 'READ' THEN 'DELIVERED'
    WHEN 'BOUNCED' THEN 'FAILED' WHEN 'SIMULATED' THEN 'SENT' ELSE status END
 WHERE status IN ('QUEUED', 'PROCESSING', 'READ', 'BOUNCED', 'SIMULATED');
ALTER TABLE notification_logs ADD CONSTRAINT chk_notif_log_status
    CHECK (status IN ('PENDING', 'SENT', 'DELIVERED', 'FAILED', 'CANCELLED'));
ALTER TABLE notification_logs ALTER COLUMN status SET DEFAULT 'PENDING';
ALTER TABLE notification_logs DROP COLUMN IF EXISTS failed_at;
ALTER TABLE notification_logs DROP COLUMN IF EXISTS read_at;
ALTER TABLE notification_logs DROP COLUMN IF EXISTS delivered_at;
ALTER TABLE notification_logs DROP COLUMN IF EXISTS provider_status;
ALTER TABLE notification_logs DROP COLUMN IF EXISTS provider_message_id;
ALTER TABLE notification_logs DROP COLUMN IF EXISTS provider_name;
ALTER TABLE notification_logs DROP COLUMN IF EXISTS outbox_event_id;
DELETE FROM schema_migrations WHERE version = '028';
COMMIT;
