"""Adds the secondary-module data of C16 Phase B (invoices, shipments, purchases, tickets, bookings, workflows,
notifications, web chat widgets) to a database already seeded by seed_ui_stack.py.

Usage: SEED_DATABASE_URL=postgresql+psycopg://postgres:...@127.0.0.1:PORT/DB python scripts/c16/seed_phase_b.py SEED.json SITE_ORIGIN
Adds {"widgets": {"active", "disabled"}} to SEED.json. SITE_ORIGIN is the only origin the widgets allow.
"""
import asyncio
import json
import os
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from sqlalchemy import select  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from src.backend.models.entities import (Account, Appointment, AutomationRule, Invoice, KnowledgeDocument, NotificationLog,  # noqa: E402
                                         NotificationTemplate, OutboxEvent, PurchaseOrder, ReturnAuthorization, SalesOrder, Shipment, Supplier,
                                         SupportTicket, TenantChannelIntegration, User, Warehouse, WorkflowExecution)

NOW = datetime.now(timezone.utc)


def days(n: float) -> datetime:
    return NOW + timedelta(days=n)


async def seed(url: str, data: dict, origin: str) -> None:
    engine = create_async_engine(url)
    async with async_sessionmaker(engine, expire_on_commit=False)() as s:
        tid = (await s.get(User, data["users"]["admin"]["id"])).tenant_id

        async def rows(model):
            return (await s.execute(select(model).where(model.tenant_id == tid).order_by(model.created_at))).scalars().all()

        def add(model, **values):
            row = model(id=str(uuid.uuid4()), tenant_id=tid, **values)
            s.add(row)
            return row

        orders, accounts, wh = await rows(SalesOrder), await rows(Account), (await rows(Warehouse))[0]
        for i, (due, paid, currency) in enumerate(((20, None, "MAD"), (-6, None, "MAD"), (12, -1, "MAD"), (30, None, "EUR"))):
            o = orders[i]
            add(Invoice, order_id=o.id, invoice_number=f"FAC-2026-{i + 1:04d}", currency=currency, subtotal_cents=o.subtotal_cents, tax_total_cents=o.tax_total_cents,
                grand_total_cents=o.grand_total_cents, terms_hash="0" * 64, invoice_hash=f"{i:064d}", issued_at=days(-10 + i), due_date=days(due), paid_at=days(paid) if paid else None)
        for i, (status, carrier) in enumerate((("DELIVERED", "AMANA"), ("IN_TRANSIT", "DHL"), ("PICKING", "AMANA"), ("FAILED", "ARAMEX"))):
            add(Shipment, shipment_number=f"EXP-2026-{i + 1:04d}", order_id=orders[i].id, warehouse_id=wh.id, carrier_code=carrier, carrier_service="Standard",
                tracking_number=f"MA{700000 + i * 137}", status=status, estimated_delivery_at=days(2 + i))
        suppliers = [add(Supplier, supplier_code=f"F-{i + 1:03d}", name=name, contact_name=contact, email=f"contact{i}@fournisseur.example.com", phone=f"+21252230000{i}")
                     for i, (name, contact) in enumerate((("Bois & Métal Fès", "Rachid Alami"), ("Électro Import Tanger", "Sofia Berrada")))]
        await s.flush()
        for i, (status, cents, currency) in enumerate((("DRAFT", 1840000, "MAD"), ("ISSUED", 5620000, "MAD"), ("RECEIVED", 930000, "MAD"), ("ISSUED", 410000, "EUR"))):
            add(PurchaseOrder, po_number=f"BC-2026-{i + 1:04d}", supplier_id=suppliers[i % 2].id, warehouse_id=wh.id, status=status, currency=currency, grand_total_cents=cents,
                expected_delivery_date=days(6 + i))
        for i, (subject, priority, status) in enumerate((("Lampe livrée avec un pied tordu", "HIGH", "OPEN"), ("Demande de facture rectifiée", "MEDIUM", "IN_PROGRESS"),
                                                         ("Garantie du bureau assis-debout", "LOW", "RESOLVED"))):
            add(SupportTicket, ticket_number=f"TK-2026-{i + 1:04d}", account_id=accounts[i].id, subject=subject, description=subject, priority=priority, status=status)
        add(ReturnAuthorization, rma_number="RMA-2026-0001", order_id=orders[1].id, reason="Plateau rayé", requested_action="REFUND", status="AUTHORIZED", refund_amount_cents=120000)
        for i, (note, status, hours) in enumerate((("Présentation du devis", "CONFIRMED", 2), ("Visite du site", "SCHEDULED", 26), ("Installation des écrans", "COMPLETED", -30))):
            start = NOW + timedelta(hours=hours)
            add(Appointment, booking_number=f"RDV-{i + 1:04d}", account_id=accounts[i].id, service_type="SALES_DEMO", status=status, start_time=start,
                end_time=start + timedelta(hours=1), location_type=["VIDEO_CALL", "ON_SITE", "ON_SITE"][i], notes=note)
        for i, (kind, status, step) in enumerate((("CHECKOUT", "COMPLETED", "confirm_order"), ("REFUND", "RUNNING", "call_provider"), ("PROCUREMENT", "FAILED", "notify_supplier"))):
            add(WorkflowExecution, workflow_type=kind, correlation_id=f"c16b-{i}", idempotency_key=f"c16b-{uuid.uuid4().hex}", status=status, current_step=step,
                retry_count=i, completed_at=NOW if status == "COMPLETED" else None)
        add(AutomationRule, name="Relancer un devis sans réponse après 3 jours", trigger_event="quote.sent", action_type="FOLLOW_UP")
        add(NotificationTemplate, template_code="order_shipped_fr", channel_type="WHATSAPP", language="fr", body_template="Votre commande est partie.")
        for i, (status, subject) in enumerate((("DELIVERED", "Commande expédiée"), ("FAILED", "Rappel de rendez-vous"), ("CANCELLED", "Offre de fin d’année"))):
            add(NotificationLog, recipient_identifier=f"+21261234500{i}", channel_type="WHATSAPP", subject=subject, content=subject, status=status, sent_at=days(-i) if status == "DELIVERED" else None,
                message_class="MARKETING" if status == "CANCELLED" else "TRANSACTIONAL",
                error_reason="Suppressed: Recipient has Opted out via STOP directive" if status == "CANCELLED" else None)
        add(KnowledgeDocument, title="Politique de retour", source_type="POLICY", document_hash=uuid.uuid4().hex * 2, acl_roles=["public"], status="INDEXED")
        add(OutboxEvent, event_type="NOTIFICATION", channel_type="WHATSAPP", recipient_identifier="+212612345001", payload_json="{}", status="DEAD_LETTER", retry_count=3,
            last_error="Numéro injoignable")
        data["widgets"] = {}
        for key, active in (("active", True), ("disabled", False)):
            data["widgets"][key] = f"wgt_c16b_{key}_{uuid.uuid4().hex[:8]}"
            add(TenantChannelIntegration, channel_type="WEB_CHAT", provider_asset_id=data["widgets"][key], is_active=active, config_json=json.dumps({"allowed_origins": [origin]}))
        await s.commit()
    await engine.dispose()


if __name__ == "__main__":
    target = os.environ["SEED_DATABASE_URL"]
    if urlsplit(target).hostname != "127.0.0.1":
        raise SystemExit("this script only seeds a local throwaway database")
    file = Path(sys.argv[1])
    content = json.loads(file.read_text(encoding="utf-8"))
    asyncio.run(seed(target, content, sys.argv[2]), loop_factory=asyncio.SelectorEventLoop)
    file.write_text(json.dumps(content), encoding="utf-8")
    print("phase B data added; widgets:", ", ".join(content["widgets"]))
