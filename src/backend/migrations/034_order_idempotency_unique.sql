-- =============================================================================
-- 034: One order per idempotency key
-- =============================================================================
-- Until now two identical requests that arrived together each created an order. No order is deleted here:
-- the first order of a key keeps it, and each later one gets the key plus ":duplicate:" and its own id, so
-- the duplicates stay visible and can be cancelled by hand:
--     SELECT tenant_id, order_number, status FROM sales_orders WHERE idempotency_key LIKE '%:duplicate:%';
UPDATE sales_orders o
SET idempotency_key = left(o.idempotency_key, 200) || ':duplicate:' || o.id
FROM (SELECT id, row_number() OVER (PARTITION BY tenant_id, idempotency_key ORDER BY created_at, id) AS place
      FROM sales_orders WHERE idempotency_key IS NOT NULL) ranked
WHERE ranked.id = o.id AND ranked.place > 1;

CREATE UNIQUE INDEX IF NOT EXISTS uq_sales_orders_tenant_idempotency ON sales_orders (tenant_id, idempotency_key) WHERE idempotency_key IS NOT NULL;
