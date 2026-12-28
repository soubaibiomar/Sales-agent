-- =============================================================================
-- 033: Attachment scan verdict (control 21)
-- =============================================================================
-- Records which engine judged which bytes. The second constraint makes "safe" impossible without a
-- clean antivirus verdict, whatever the application code does.
ALTER TABLE message_attachments
    ADD COLUMN IF NOT EXISTS scan_status VARCHAR(20) NOT NULL DEFAULT 'unscanned',
    ADD COLUMN IF NOT EXISTS scan_engine VARCHAR(50),
    ADD COLUMN IF NOT EXISTS scanned_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS sha256 VARCHAR(64);

-- Rows from before 030 may still say TRUE although no file was ever scanned (see 030). Not reversible,
-- and nothing is lost: the old value never meant anything.
UPDATE message_attachments SET is_safe = FALSE WHERE is_safe;

ALTER TABLE message_attachments
    ADD CONSTRAINT chk_attachment_scan_status
        CHECK (scan_status IN ('unscanned', 'clean', 'infected', 'rejected', 'error')),
    ADD CONSTRAINT chk_attachment_safe_needs_clean_scan
        CHECK (NOT is_safe OR (scan_status = 'clean' AND scan_engine IS NOT NULL
                               AND scanned_at IS NOT NULL AND sha256 IS NOT NULL));
