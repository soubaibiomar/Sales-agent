-- =============================================================================
-- 032: Order ownership and per-site scoping (control 05)
-- =============================================================================
-- Before: orders:read showed every order of the tenant to a sales representative, and
-- organization_sites existed but no user or record pointed at it, so access could not be
-- limited to a site.
--
-- Sites. users.site_id NULL means "every site of the tenant": all existing users keep the
-- access they have. Quotes and orders created before this migration keep site_id NULL and stay
-- visible to tenant-wide users only; a user limited to a site never sees a row without a site.
-- A site that is still referenced cannot be deleted: SET NULL would silently turn a user
-- limited to that site into a tenant-wide one.
--
-- Order ownership. An order belongs to the user who created it (sales_orders.created_by_user_id,
-- the key the sales leaderboard already uses) and to the user its account is assigned to
-- (accounts.assigned_user_id).
--
-- Enforcement. The API filters its own queries. The RESTRICTIVE policies below apply the same
-- limits to every other statement of the request (invoices, payments, shipments, returns,
-- aggregates, AI tools). They read two transaction-local settings that the API sets from the
-- verified user, and are neutral when these are empty (workers, webhooks, tenant-wide users).
-- They can only narrow what the tenant_isolation_* policies already allow.
--
-- Additive and safe to run again: no existing row, column or policy is changed or removed.
BEGIN;

INSERT INTO permissions (id, code, description, domain) VALUES
    ('perm_orders_read_all', 'orders:read_all', 'View and total the orders of every sales representative', 'ORDERS'),
    ('perm_sites_read', 'sites:read', 'View the sites of the organization', 'IAM'),
    ('perm_sites_write', 'sites:write', 'Create sites and assign users to a site', 'IAM'),
    ('perm_sites_access_all', 'sites:access_all', 'Work across every site, even when assigned to one', 'IAM')
ON CONFLICT (code) DO NOTHING;
-- As in 029 and 031, role grants stay in DEFAULT_ROLE_PERMISSIONS (policy_service.py).

ALTER TABLE users ADD COLUMN IF NOT EXISTS site_id VARCHAR(36);
ALTER TABLE quotes ADD COLUMN IF NOT EXISTS site_id VARCHAR(36);
ALTER TABLE sales_orders ADD COLUMN IF NOT EXISTS site_id VARCHAR(36);

DO $$
DECLARE
    t TEXT;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'uq_organization_sites_tenant_id_id') THEN
        ALTER TABLE organization_sites ADD CONSTRAINT uq_organization_sites_tenant_id_id UNIQUE (tenant_id, id);
    END IF;
    -- (tenant_id, site_id): a row can never point at another tenant's site.
    FOREACH t IN ARRAY ARRAY['users', 'quotes', 'sales_orders'] LOOP
        IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'fk_same_tenant_' || t || '_site_id') THEN
            EXECUTE format('ALTER TABLE %I ADD CONSTRAINT %I FOREIGN KEY (tenant_id, site_id) '
                           'REFERENCES organization_sites (tenant_id, id)', t, 'fk_same_tenant_' || t || '_site_id');
        END IF;
    END LOOP;
END;
$$;

CREATE INDEX IF NOT EXISTS ix_users_tenant_site ON users (tenant_id, site_id) WHERE site_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_quotes_tenant_site ON quotes (tenant_id, site_id);
CREATE INDEX IF NOT EXISTS ix_sales_orders_tenant_site ON sales_orders (tenant_id, site_id);
CREATE INDEX IF NOT EXISTS ix_sales_orders_tenant_creator ON sales_orders (tenant_id, created_by_user_id);
CREATE INDEX IF NOT EXISTS ix_accounts_tenant_assignee ON accounts (tenant_id, assigned_user_id);

-- Quotes: site only. Reps keep reading each other's quotes, as before.
DROP POLICY IF EXISTS access_scope_quotes ON quotes;
CREATE POLICY access_scope_quotes ON quotes AS RESTRICTIVE FOR ALL TO PUBLIC
    USING (coalesce(current_setting('app.scope_site_id', true), '') = ''
           OR site_id = current_setting('app.scope_site_id', true));

-- Orders: site and owner.
DROP POLICY IF EXISTS access_scope_sales_orders ON sales_orders;
CREATE POLICY access_scope_sales_orders ON sales_orders AS RESTRICTIVE FOR ALL TO PUBLIC
    USING ((coalesce(current_setting('app.scope_site_id', true), '') = ''
            OR site_id = current_setting('app.scope_site_id', true))
           AND (coalesce(current_setting('app.scope_order_owner_id', true), '') = ''
                OR created_by_user_id = current_setting('app.scope_order_owner_id', true)
                OR account_id IN (SELECT a.id FROM accounts a
                                   WHERE a.assigned_user_id = current_setting('app.scope_order_owner_id', true))));

-- Records that hang off a quote, an order or an invoice are visible when their parent is: the
-- subquery runs under the parent's own policies.
DO $$
DECLARE
    r RECORD;
BEGIN
    FOR r IN SELECT * FROM (VALUES
        ('quote_items', 'quote_id', 'quotes'),
        ('quote_approvals', 'quote_id', 'quotes'),
        ('quote_documents', 'quote_id', 'quotes'),
        ('order_items', 'order_id', 'sales_orders'),
        ('payment_intents', 'order_id', 'sales_orders'),
        ('payment_transactions', 'order_id', 'sales_orders'),
        ('refund_requests', 'order_id', 'sales_orders'),
        ('invoices', 'order_id', 'sales_orders'),
        ('shipments', 'order_id', 'sales_orders'),
        ('warranty_claims', 'order_id', 'sales_orders'),
        ('return_authorizations', 'order_id', 'sales_orders'),
        ('invoice_items', 'invoice_id', 'invoices')
    ) AS v(child, fk, parent) LOOP
        EXECUTE format('DROP POLICY IF EXISTS %I ON %I', 'access_scope_' || r.child, r.child);
        EXECUTE format(
            'CREATE POLICY %I ON %I AS RESTRICTIVE FOR ALL TO PUBLIC USING ('
            '(coalesce(current_setting(''app.scope_site_id'', true), '''') = '''' '
            ' AND coalesce(current_setting(''app.scope_order_owner_id'', true), '''') = '''') '
            'OR %I IN (SELECT p.id FROM %I p))',
            'access_scope_' || r.child, r.child, r.fk, r.parent);
    END LOOP;
END;
$$;

COMMIT;
