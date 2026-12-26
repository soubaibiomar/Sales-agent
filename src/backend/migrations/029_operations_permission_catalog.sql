-- =============================================================================
-- 029: Operations permission catalog (control 05, function-level authorization)
-- =============================================================================
-- The analytics, observability and subscription routes used to need only a login. They now
-- require analytics:read / analytics:manage, observability:read / observability:manage and
-- tenant:read / saas:manage.
--
-- Two of these codes were missing from the catalog: observability:manage is new (no existing
-- code covered acknowledging or resolving an alert) and tenant:read was already granted to
-- tenant_admin in code but never seeded.
--
-- Role grants live in DEFAULT_ROLE_PERMISSIONS (src/backend/core/policy_service.py), as for
-- 019 and 022. Do NOT insert them into role_permissions here: a role with any row in that
-- table stops receiving its defaults (PolicyService.get_user_permissions_from_db), so a
-- single grant would silently drop every other permission from its users' tokens.
INSERT INTO permissions (id, code, description, domain) VALUES
    ('perm_observability_manage', 'observability:manage', 'Acknowledge and resolve system alerts', 'OBSERVABILITY'),
    ('perm_tenant_read', 'tenant:read', 'View tenant settings, subscription plan, usage and quotas', 'IAM')
ON CONFLICT (code) DO NOTHING;
