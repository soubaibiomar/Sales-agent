-- =============================================================================
-- 019: Financial permission split
-- =============================================================================
-- quotes:approve used to gate quote approvals, refund approvals and credit notes.
-- Refunds and credit notes now have their own permissions, so granting quote
-- approval never grants refund or credit authority. Role grants live in
-- DEFAULT_ROLE_PERMISSIONS (src/backend/core/policy_service.py).
INSERT INTO permissions (id, code, description, domain) VALUES
    ('perm_refunds_approve', 'refunds:approve', 'Approve and process customer refunds (step-up MFA, four-eyes)', 'PAYMENTS'),
    ('perm_invoices_credit_note', 'invoices:credit_note', 'Issue credit notes against invoices (step-up MFA, capped)', 'BILLING')
ON CONFLICT (code) DO NOTHING;
