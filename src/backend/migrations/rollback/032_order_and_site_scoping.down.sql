-- Rollback of 032. Site assignments are lost and sales representatives see every order of the
-- tenant again. Deploy the previous application version first.
BEGIN;
DO $$
DECLARE
    t TEXT;
BEGIN
    FOREACH t IN ARRAY ARRAY['quotes', 'sales_orders', 'quote_items', 'quote_approvals', 'quote_documents', 'order_items',
                             'payment_intents', 'payment_transactions', 'refund_requests', 'invoices', 'shipments',
                             'warranty_claims', 'return_authorizations', 'invoice_items'] LOOP
        EXECUTE format('DROP POLICY IF EXISTS %I ON %I', 'access_scope_' || t, t);
    END LOOP;
END;
$$;
DROP INDEX IF EXISTS ix_accounts_tenant_assignee;
DROP INDEX IF EXISTS ix_sales_orders_tenant_creator;
ALTER TABLE users DROP COLUMN IF EXISTS site_id;
ALTER TABLE quotes DROP COLUMN IF EXISTS site_id;
ALTER TABLE sales_orders DROP COLUMN IF EXISTS site_id;
ALTER TABLE organization_sites DROP CONSTRAINT IF EXISTS uq_organization_sites_tenant_id_id;
DELETE FROM permissions WHERE code IN ('orders:read_all', 'sites:read', 'sites:write', 'sites:access_all');
DELETE FROM schema_migrations WHERE version = '032';
COMMIT;
