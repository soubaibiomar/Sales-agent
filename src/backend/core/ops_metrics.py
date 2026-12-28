"""
Operational gauges behind the C16 alert rules (infra/observability/alerts.yml): outbox lag, dead letters, database
connections, WAL archiving and backup age. Refreshed when /metrics is scraped, at most every MIN_INTERVAL_S.

* Totals only: no tenant, channel or recipient label ever reaches /metrics.
* The application role is under FORCE RLS, so the outbox is read tenant by tenant with each tenant bound in turn
  (as the worker does). Two short statements per active tenant and refresh.
* When a refresh fails or exceeds its budget the old values stay and salesai_ops_metrics_up drops to 0, which has
  its own alert: a frozen gauge must not look like a healthy one.
* A backup kind with no recorded success exports 0, so "never backed up" alerts instead of being absent.
"""
import asyncio
import json
import logging
import time
from typing import Optional

from prometheus_client import Gauge
from sqlalchemy import select, text

from src.backend.core.config import settings
from src.backend.core.operations import REGISTRY

logger = logging.getLogger("SalesAI.OpsMetrics")

MIN_INTERVAL_S = 10.0
BUDGET_S = 3.0
BACKUP_KINDS = ("logical", "base", "wal")


def _gauge(name: str, doc: str, labels=()) -> Gauge:
    return Gauge(name, doc, list(labels), registry=REGISTRY)


OPS_UP = _gauge("salesai_ops_metrics_up", "1 when the last refresh of the operational gauges succeeded")
OUTBOX_BACKLOG = _gauge("salesai_outbox_backlog", "Outbox events waiting to be sent or retried, all tenants")
OUTBOX_OLDEST = _gauge("salesai_outbox_oldest_pending_seconds", "Age of the oldest outbox event not yet sent")
OUTBOX_STUCK = _gauge("salesai_outbox_expired_leases", "Outbox events claimed by a worker whose lease has expired")
OUTBOX_DEAD = _gauge("salesai_outbox_dead_letters", "Outbox events that exhausted their retries, all tenants")
DB_CONNECTIONS = _gauge("salesai_db_connections", "PostgreSQL connections held by the application role")
DB_MAX = _gauge("salesai_db_max_connections", "PostgreSQL max_connections")
WAL_ARCHIVING = _gauge("salesai_wal_archive_enabled", "1 when PostgreSQL archive_mode is on")
WAL_FAILING = _gauge("salesai_wal_archive_failing", "1 when the latest WAL archive attempt failed")
BACKUP_LAST = _gauge("salesai_backup_last_success_timestamp_seconds",
                     "Unix time of the last successful backup run, 0 if none is recorded", ["kind"])

_lock = asyncio.Lock()
_last: float = float("-inf")
_task: Optional[asyncio.Task] = None

_OUTBOX_SQL = text("""
    SELECT count(*) FILTER (WHERE status IN ('PENDING','FAILED')),
           coalesce(extract(epoch FROM now() - min(created_at) FILTER (WHERE status IN ('PENDING','FAILED'))), 0),
           count(*) FILTER (WHERE status = 'PROCESSING' AND claim_expires_at < now()),
           count(*) FILTER (WHERE status = 'DEAD_LETTER')
    FROM outbox_events WHERE tenant_id = :tenant_id""")
_SERVER_SQL = text("""
    SELECT (SELECT count(*) FROM pg_stat_activity WHERE usename = current_user),
           current_setting('max_connections')::int, current_setting('archive_mode') <> 'off',
           coalesce(last_failed_time > coalesce(last_archived_time, '-infinity'), false)
    FROM pg_stat_archiver""")


def refresh_backup_gauges() -> None:
    """The scheduled backup job writes this file (scripts/ops/scheduled_backup.py); the API only reads it."""
    try:
        with open(settings.backup_status_file, encoding="utf-8") as f:
            status = json.load(f)
    except (OSError, ValueError):
        status = {}
    for kind in BACKUP_KINDS:
        entry = status.get(kind) if isinstance(status, dict) else None
        value = entry.get("last_success_unix", 0) if isinstance(entry, dict) else 0
        BACKUP_LAST.labels(kind).set(value if isinstance(value, (int, float)) else 0)


async def _refresh_database(session_factory) -> None:
    from src.backend.models.entities import Tenant
    async with session_factory() as s:
        if s.bind.dialect.name != "postgresql":
            raise RuntimeError("operational gauges need PostgreSQL")
        tenants = (await s.execute(select(Tenant.id).where(Tenant.is_active.is_(True)))).scalars().all()
        backlog = stuck = dead = 0
        oldest = 0.0
        for tenant_id in tenants:
            # transaction-local on purpose, and never written to the request context variable
            await s.execute(text("SELECT set_config('app.current_tenant_id', :t, true)"), {"t": tenant_id})
            b, age, st, d = (await s.execute(_OUTBOX_SQL, {"tenant_id": tenant_id})).one()
            backlog, oldest, stuck, dead = backlog + b, max(oldest, float(age)), stuck + st, dead + d
        connections, maximum, archiving, failing = (await s.execute(_SERVER_SQL)).one()
        await s.rollback()
    OUTBOX_BACKLOG.set(backlog)
    OUTBOX_OLDEST.set(oldest)
    OUTBOX_STUCK.set(stuck)
    OUTBOX_DEAD.set(dead)
    DB_CONNECTIONS.set(connections)
    DB_MAX.set(maximum)
    WAL_ARCHIVING.set(1 if archiving else 0)
    WAL_FAILING.set(1 if archiving and failing else 0)


async def refresh_operational_gauges(session_factory=None) -> None:
    """Never raises and never blocks a scrape beyond BUDGET_S, even on a frozen database (see readiness())."""
    global _last, _task
    if session_factory is None:
        from src.backend.core.database import AsyncSessionLocal as session_factory
    async with _lock:
        if time.monotonic() - _last < MIN_INTERVAL_S:
            return
        refresh_backup_gauges()
        if _task is not None and not _task.done():
            OPS_UP.set(0)  # the previous query is still hanging: do not pile up connections
            return
        _task = asyncio.ensure_future(_refresh_database(session_factory))
        done, _ = await asyncio.wait({_task}, timeout=BUDGET_S)
        error = "timeout" if not done else type(_task.exception()).__name__ if _task.exception() else None
        if not done:
            _task.cancel()
            _task.add_done_callback(lambda t: t.cancelled() or t.exception())
        OPS_UP.set(0 if error else 1)
        if error:
            logger.warning("operational gauges not refreshed: %s", error)
        _last = time.monotonic()
