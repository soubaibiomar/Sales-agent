-- Rollback of 027_commercial_ml_governance.sql (manual, owner connection). Drops the C12 governance
-- and run-log tables. Kept outside the migrations directory so the forward runner never executes it.
-- The commercial MLflow registry (:5055) is not touched: registered tenant model versions stay there
-- and are simply no longer referenced by a run log.
BEGIN;
DROP TABLE IF EXISTS commercial_ml_runs;
DROP TABLE IF EXISTS tenant_ml_governance;
DELETE FROM schema_migrations WHERE version = '027';
COMMIT;
