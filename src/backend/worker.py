"""
Platform background worker (inspection finding F-19).

Before this module nothing ever ran outside HTTP requests and tests: outbox events were
never relayed and expired stock reservations were never released. This process runs the
periodic durable jobs, per tenant, under Row-Level Security:

  * outbox relay      - OutboxService.dispatch_pending_events (SKIP LOCKED leases + fencing
                        tokens, so several worker processes can run safely in parallel);
  * reservation expiry - InventoryService.expire_stale_reservations (row locks);
  * data retention   - purge expired recordings/transcripts and voice security state.

Channel delivery (C13): the default dispatcher is the provider registry's
OutboxChannelDispatcher (integrations/providers/registry.py). Each channel follows its configured
mode: a disabled channel still fails closed (events retry, then dead-letter - nothing is reported
as sent), a simulator records SIMULATED, and adapter/sandbox/live channels send through the real
HTTP/SMTP client and record the provider receipt. A custom dispatcher can still be injected with
`PlatformWorker(dispatcher=...)`.

Run:  python -m src.backend.worker            (loop)
      python -m src.backend.worker --once     (single cycle, e.g. cron / tests)
"""
import argparse
import asyncio
import logging
import signal
import uuid
from typing import Awaitable, Callable, Dict, Optional

from sqlalchemy import select

from src.backend.core.database import AsyncSessionLocal, bind_tenant_context, assert_rls_enforced_connection
from src.backend.domains.conversations.outbox import OutboxService
from src.backend.domains.inventory.service import InventoryService
from src.backend.models.entities import OutboxEvent, Tenant

logger = logging.getLogger("SalesAI.Worker")

Dispatcher = Callable[[OutboxEvent], Awaitable[object]]  # bool (legacy) or ProviderReceipt


async def unconfigured_channel_dispatcher(event: OutboxEvent) -> bool:
    """Fails closed: nothing is reported as delivered until a real provider is registered."""
    raise RuntimeError(f"No outbound provider configured for channel '{event.channel_type}'.")


class PlatformWorker:
    def __init__(self, session_factory=None, dispatcher: Optional[Dispatcher] = None,
                 poll_interval_seconds: float = 5.0, worker_id: Optional[str] = None):
        self.session_factory = session_factory or AsyncSessionLocal
        if dispatcher is None:
            from src.backend.integrations.providers.registry import OutboxChannelDispatcher, get_provider_registry
            dispatcher = OutboxChannelDispatcher(get_provider_registry())
        self.dispatcher = dispatcher
        self.poll_interval = poll_interval_seconds
        self.worker_id = worker_id or f"platform_worker_{uuid.uuid4().hex[:8]}"
        self.recording_store = None  # default S3 store, created lazily by the retention service
        self._stop = asyncio.Event()

    async def _active_tenants(self):
        # `tenants` is the tenant registry itself and is not tenant-scoped.
        async with self.session_factory() as s:
            return [row[0] for row in (await s.execute(select(Tenant.id).where(Tenant.is_active.is_(True)))).all()]

    async def _relay_outbox(self, tenant_id: str) -> int:
        async with self.session_factory() as s:
            events = await OutboxService.dispatch_pending_events(
                session=s, tenant_id=tenant_id, dispatcher_callable=self.dispatcher, worker_id=self.worker_id
            )
            return len(events)

    async def _expire_reservations(self, tenant_id: str) -> int:
        async with self.session_factory() as s:
            await bind_tenant_context(s, tenant_id)
            count = await InventoryService(s).expire_stale_reservations(tenant_id=tenant_id)
            await s.commit()
            return count

    async def _apply_retention(self, tenant_id: str) -> int:
        """
        F-13 / AGENTS.md section 7: delete recordings past their (tenant) retention from the
        object store - verified absent - then their rows, with a hash-chained audit event;
        legal holds are respected and failed deletions retried (storage/recordings.py).
        Also purges transcripts past retention and expired voice security state.
        """
        from datetime import datetime, timezone
        from sqlalchemy import delete
        from src.backend.models.entities import VoiceOtpChallenge, ManagerActionPreview, TelephonyReplayNonce
        from src.backend.storage.recordings import RecordingRetentionService
        now = datetime.now(timezone.utc)
        async with self.session_factory() as s:
            result = await RecordingRetentionService(s, self.recording_store).purge_due(tenant_id, now)
            purged = result.deleted + result.transcripts_deleted
            await bind_tenant_context(s, tenant_id)
            for stmt in (
                delete(VoiceOtpChallenge).where(VoiceOtpChallenge.tenant_id == tenant_id, VoiceOtpChallenge.expires_at < now),
                delete(ManagerActionPreview).where(ManagerActionPreview.tenant_id == tenant_id, ManagerActionPreview.expires_at < now),
                delete(TelephonyReplayNonce).where(TelephonyReplayNonce.tenant_id == tenant_id, TelephonyReplayNonce.expires_at < now),
            ):
                purged += (await s.execute(stmt)).rowcount or 0
            await s.commit()
        if result.failed or result.refused_cross_tenant:
            # Surfaced as a cycle error: the rows stay and are retried with backoff.
            raise RuntimeError(f"recording retention incomplete: {result.as_dict()}")
        return purged

    async def run_cycle(self) -> Dict[str, int]:
        """One pass over every active tenant. A failure in one tenant never blocks the others."""
        totals = {"tenants": 0, "outbox_processed": 0, "reservations_expired": 0, "retention_purged": 0, "errors": 0}
        # ADR-011: scheduled RS256 key rotation (publish next -> promote -> retire), platform-wide.
        try:
            from src.backend.core.config import settings
            from src.backend.core.signing_keys import keyring
            async with self.session_factory() as s:
                step = await keyring.rotate_if_due(s, settings.jwt_key_rotation_days)
            if any(step.values()):
                logger.info(f"[{self.worker_id}] signing key rotation: {step}")
        except Exception as exc:  # noqa: BLE001
            totals["errors"] += 1
            logger.error(f"[{self.worker_id}] signing key rotation failed: {exc}")
        for tenant_id in await self._active_tenants():
            totals["tenants"] += 1
            for key, job in (("outbox_processed", self._relay_outbox),
                             ("reservations_expired", self._expire_reservations),
                             ("retention_purged", self._apply_retention)):
                try:
                    totals[key] += await job(tenant_id)
                except Exception as exc:  # noqa: BLE001 - logged and counted, cycle continues
                    totals["errors"] += 1
                    logger.error(f"[{self.worker_id}] {key} failed for tenant {tenant_id}: {exc}")
        return totals

    async def run_forever(self) -> None:
        logger.info(f"[{self.worker_id}] started (poll {self.poll_interval}s)")
        while not self._stop.is_set():
            totals = await self.run_cycle()
            if any(totals[k] for k in ("outbox_processed", "reservations_expired", "retention_purged", "errors")):
                logger.info(f"[{self.worker_id}] cycle: {totals}")
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self.poll_interval)
            except asyncio.TimeoutError:
                pass
        logger.info(f"[{self.worker_id}] stopped")

    def stop(self) -> None:
        self._stop.set()


async def _main(once: bool, poll: float) -> None:
    warning = await assert_rls_enforced_connection()
    if warning:
        logger.warning(f"[SECURITY] {warning}")
    worker = PlatformWorker(poll_interval_seconds=poll)
    if once:
        print(await worker.run_cycle())
        return
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, worker.stop)
        except (NotImplementedError, RuntimeError):
            pass  # Windows: Ctrl+C raises KeyboardInterrupt instead
    await worker.run_forever()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Sales AI platform background worker")
    parser.add_argument("--once", action="store_true", help="run a single cycle and exit")
    parser.add_argument("--poll", type=float, default=5.0, help="seconds between cycles")
    args = parser.parse_args()
    from src.backend.core.operations import configure_logging
    configure_logging()  # F-26: redacted (JSON outside development) logs
    try:
        asyncio.run(_main(args.once, args.poll), loop_factory=asyncio.SelectorEventLoop)
    except KeyboardInterrupt:
        pass
