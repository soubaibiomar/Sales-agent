"""
Single source of the PostgreSQL target used by the real-database tests.

Defaults are the historical development database (127.0.0.1:5432/sales_ai_db), so running
pytest by hand behaves exactly as before. The local pipeline (scripts/local) sets these
variables to the isolated TEST stack (separate container, port and database) so automated
and destructive tests never touch development or production data.

    SELIA_TEST_PG_HOST  (default 127.0.0.1)
    SELIA_TEST_PG_PORT  (default 5432)
    SELIA_TEST_PG_DB    (default sales_ai_db)
"""
import os

PG_HOST = os.environ.get("SELIA_TEST_PG_HOST", "127.0.0.1")
PG_PORT = os.environ.get("SELIA_TEST_PG_PORT", "5432")
PG_DB = os.environ.get("SELIA_TEST_PG_DB", "sales_ai_db")
PG_TARGET = f"{PG_HOST}:{PG_PORT}/{PG_DB}"
