-- Rollback of 034_order_idempotency_unique.sql (manual, owner connection). Kept outside the migrations
-- directory so the forward runner never executes it. The keys that 034 renamed (":duplicate:") stay renamed:
-- giving duplicates their shared key back would make every retry of that key fail again.
BEGIN;
DROP INDEX IF EXISTS uq_sales_orders_tenant_idempotency;
DELETE FROM schema_migrations WHERE version = '034';
COMMIT;
