-- Rollback of 033_attachment_scan_verdict.sql (manual, owner connection). Kept outside the migrations
-- directory so the forward runner never executes it. The scan verdicts are lost, so every file goes back
-- to quarantine: without the verdict columns nothing could prove that a file is safe.
BEGIN;
ALTER TABLE message_attachments DROP CONSTRAINT IF EXISTS chk_attachment_safe_needs_clean_scan;
ALTER TABLE message_attachments DROP CONSTRAINT IF EXISTS chk_attachment_scan_status;
UPDATE message_attachments SET is_safe = FALSE WHERE is_safe;
ALTER TABLE message_attachments DROP COLUMN IF EXISTS sha256;
ALTER TABLE message_attachments DROP COLUMN IF EXISTS scanned_at;
ALTER TABLE message_attachments DROP COLUMN IF EXISTS scan_engine;
ALTER TABLE message_attachments DROP COLUMN IF EXISTS scan_status;
DELETE FROM schema_migrations WHERE version = '033';
COMMIT;
