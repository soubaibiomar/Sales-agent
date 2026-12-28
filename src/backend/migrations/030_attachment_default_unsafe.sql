-- =============================================================================
-- 030: Attachments are unsafe until scanned (control 21)
-- =============================================================================
-- 002 created message_attachments.is_safe with DEFAULT TRUE, so a row written without the column
-- was recorded as safe. No channel scans files, so the default must be FALSE.
-- Existing rows are not changed: rows from before this release may still say TRUE although no file
-- was ever scanned. Nothing reads the column yet; clear them before a feature relies on it.
ALTER TABLE message_attachments ALTER COLUMN is_safe SET DEFAULT FALSE;
