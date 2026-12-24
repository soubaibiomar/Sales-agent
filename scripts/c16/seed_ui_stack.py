"""Seeds a throwaway PostgreSQL for scripts/c16/live_ui_check.mjs, through the real domain services.

Usage: SEED_DATABASE_URL=postgresql+psycopg://postgres:...@127.0.0.1:PORT/DB python scripts/c16/seed_ui_stack.py OUT.json
Passwords and the TOTP seed are random for each run and only written to OUT.json (keep it outside the repository).
"""
import asyncio
import json
import os
import secrets
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from sqlalchemy import select  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from src.backend.core.security import SecurityService  # noqa: E402
from src.backend.domains.orders.service import OrderService  # noqa: E402
from src.backend.domains.payments.service import PaymentService  # noqa: E402
from src.backend.domains.quotations.service import QuotationService  # noqa: E402
from src.backend.models.entities import (Account, Contact, Conversation, ConversationMessage, InventoryItem, Lead,  # noqa: E402
                                         Opportunity, PaymentTransaction, Product, Role, Tenant, User, UserRole, Warehouse)

NOW = datetime.now(timezone.utc)
PRODUCTS = [("CH-ERG-01", "Chaise ergonomique Atlas", "Mobilier", 189000, 112000, 48), ("BU-ASS-02", "Bureau assis-debout Rif", "Mobilier", 465000, 298000, 17),
            ("LA-LED-03", "Lampe LED articulée", "Éclairage", 42000, 21000, 6), ("CA-MOD-04", "Caisson mobile 3 tiroirs", "Rangement", 98000, 57000, 0),
            ("EC-27-05", "Écran 27 pouces QHD", "Informatique", 279000, 214000, 23), ("IN-SRV-06", "Installation sur site", "Services", 60000, 25000, 999)]
CLIENTS = [("Atelier Mansour", "Architecture"), ("Clinique Al Amal", "Santé"), ("Riad Yasmine", "Hôtellerie"), ("Groupe Tazi Distribution", "Distribution")]


async def seed(url: str) -> dict:
    engine = create_async_engine(url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    totp = SecurityService.generate_totp_secret()
    tid, out = str(uuid.uuid4()), {"totp": totp, "users": {}}
    async with factory() as s:
        s.add(Tenant(id=tid, name="Maison Atlas", slug="c16-" + uuid.uuid4().hex[:8]))
        await s.flush()
        ids = {}
        for key, name, role in (("admin", "Claire Bennani", "tenant_admin"), ("manager", "Youssef Alaoui", "sales_manager"), ("rep", "Sara Idrissi", "sales_rep")):
            uid, password = str(uuid.uuid4()), secrets.token_urlsafe(18)
            email = f"{key}.{tid[:8]}@c16-ui.example.com"
            r = (await s.execute(select(Role).where(Role.name == role))).scalars().first()
            if r is None:
                r = Role(id=str(uuid.uuid4()), name=role, is_privileged=role != "sales_rep")
                s.add(r)
            mfa = key != "rep"
            s.add(User(id=uid, tenant_id=tid, email=email, hashed_password=SecurityService.hash_password(password), full_name=name, is_active=True,
                       is_verified=True, mfa_enabled=mfa, mfa_secret=SecurityService.encrypt_mfa_secret(totp) if mfa else None))
            await s.flush()
            s.add(UserRole(user_id=uid, role_id=r.id, tenant_id=tid))
            ids[key], out["users"][key] = uid, {"email": email, "password": password, "id": uid}
        wh = Warehouse(id=str(uuid.uuid4()), tenant_id=tid, code="CASA", name="Casablanca")
        s.add(wh)
        products = []
        for sku, name, cat, price, cost, qty in PRODUCTS:
            p = Product(id=str(uuid.uuid4()), tenant_id=tid, sku=sku, name=name, category=cat, base_price_cents=price, cost_cents=cost, currency="MAD",
                        product_type="SERVICE" if cat == "Services" else "PHYSICAL")
            s.add(p)
            products.append(p)
        await s.flush()
        for p, row in zip(products, PRODUCTS):
            s.add(InventoryItem(tenant_id=tid, warehouse_id=wh.id, product_id=p.id, sku=p.sku, on_hand_quantity=row[5]))
        accounts, contacts = [], []
        for i, (name, industry) in enumerate(CLIENTS):
            a = Account(id=str(uuid.uuid4()), tenant_id=tid, name=name, industry=industry, phone=f"+21252200000{i}", assigned_user_id=ids["rep"])
            s.add(a)
            await s.flush()
            c = Contact(id=str(uuid.uuid4()), tenant_id=tid, account_id=a.id, display_name=["Nadia Mansour", "Dr Karim Saidi", "Leïla Yasmine", "Omar Tazi"][i],
                        primary_email=f"contact{i}@client.test")
            s.add(c)
            accounts.append(a)
            contacts.append(c)
        await s.flush()
        for i, (stage, cents, prob) in enumerate((("DISCOVERY", 1200000, 20), ("PROPOSAL", 4650000, 50), ("NEGOTIATION", 2790000, 70), ("CLOSED_WON", 1890000, 100))):
            s.add(Opportunity(tenant_id=tid, account_id=accounts[i].id, title=f"Aménagement {CLIENTS[i][0]}", stage=stage, amount_cents=cents, currency="MAD",
                              probability_percent=prob, assigned_user_id=ids["rep"]))
            s.add(Lead(tenant_id=tid, first_name=["Hind", "Mehdi", "Salma", "Anas"][i], last_name="Test", company_name=f"Prospect {i + 1}", score=[82, 64, 35, 12][i],
                       status=["QUALIFIED", "CONTACTED", "NEW", "NEW"][i], source="WEB_CHAT"))

        async def quote(author, client, lines):
            q = await QuotationService.create_draft_quote(s, tid, account_id=accounts[client].id, contact_id=contacts[client].id, created_by_user_id=ids[author])
            return await QuotationService.update_and_price_quote(s, tid, q.id, [
                {"product_id": products[n].id, "quantity": qty, "discount_percent": disc} for n, qty, disc in lines], actor_user_id=ids[author])

        out["quotes"] = {}
        for key, args in {"approve": ("rep", 0, [(4, 6, 20), (0, 4, 15)]), "reject": ("manager", 1, [(4, 10, 24)]), "own": ("admin", 2, [(4, 3, 22)]),
                          "priced": ("rep", 3, [(1, 2, 0), (2, 4, 0)])}.items():
            q = await quote(*args)
            out["quotes"][key] = {"number": q.quote_number, "id": q.id, "status": q.status}

        orders, payments = OrderService(s), PaymentService(s)
        made, paid_by = [], {}
        for i, (n, qty) in enumerate(((0, 4), (1, 1), (2, 2), (4, 2), (0, 1))):
            p = products[n]
            made.append(await orders.create_order(tid, accounts[i % 4].id, contacts[i % 4].id, "MAD", [
                {"sku": p.sku, "name": p.name, "quantity": qty, "unit_price_cents": p.base_price_cents, "product_id": p.id}], user_id=ids["rep"]))
        for o in made[:3]:
            intent = await payments.create_payment_intent(tid, o.id)
            intent.status = "SUCCEEDED"
            paid_by[o.id] = intent.id
            await orders.mark_order_paid(tid, o.id, o.version, f"txn_{o.order_number}", user_id=ids["manager"])
            s.add(PaymentTransaction(tenant_id=tid, payment_intent_id=intent.id, order_id=o.id, amount_cents=o.grand_total_cents, currency="MAD",
                                     provider_transaction_id=f"txn_{o.order_number}"))
        await orders.transition_order_status(tid, made[0].id, "PROCESSING", made[0].version, "Préparation lancée", user_id=ids["rep"])
        await orders.cancel_order(tid, made[4].id, made[4].version, "Le client a choisi un autre modèle", user_id=ids["rep"])
        theirs = await payments.create_refund_request(tid, made[1].id, 120000, "Plateau livré rayé", requested_by_user_id=ids["manager"])
        mine = await payments.create_refund_request(tid, made[2].id, 42000, "Lampe défectueuse", requested_by_user_id=ids["admin"])
        # Linked by hand: create_refund_request leaves payment_intent_id empty, and the simulator approval then stores the refund's
        # own id as a payment id, which PostgreSQL refuses (422). Provider mode looks the payment up and is not affected.
        theirs.payment_intent_id, mine.payment_intent_id = paid_by[made[1].id], paid_by[made[2].id]
        out["refunds"] = {"theirs": theirs.id, "own": mine.id}
        out["orders"] = {"history": made[0].id, "history_number": made[0].order_number}

        out["conversations"] = {}
        for i, (key, chan, st, text) in enumerate((("waiting", "WHATSAPP", "HUMAN_PENDING", "Bonjour, je voudrais parler à quelqu’un pour ma commande."),
                                                   ("bot", "WEB_CHAT", "BOT_ACTIVE", "Avez-vous la chaise Atlas en stock ?"),
                                                   ("mail", "EMAIL", "HUMAN_ACTIVE", "Merci de m’envoyer le devis pour 10 écrans."),
                                                   ("closed", "VOICE_SIP", "CLOSED", "Merci, c’est réglé."))):
            at = NOW - timedelta(minutes=7 + 45 * i)
            c = Conversation(id=str(uuid.uuid4()), tenant_id=tid, contact_id=contacts[i].id, channel_type=chan, channel_identifier=f"c16-{key}", status=st,
                             last_message_at=at, unread_count=1 if i == 0 else 0, is_ai_silenced=st == "HUMAN_ACTIVE")
            s.add(c)
            await s.flush()
            s.add(ConversationMessage(tenant_id=tid, conversation_id=c.id, sender_type="CUSTOMER", content=text, created_at=at))
            s.add(ConversationMessage(tenant_id=tid, conversation_id=c.id, sender_type="AI_BOT", content="Je vérifie cela tout de suite.", created_at=at + timedelta(seconds=20)))
            out["conversations"][key] = c.id
        await s.commit()
    await engine.dispose()
    return out


if __name__ == "__main__":
    target = os.environ["SEED_DATABASE_URL"]
    if urlsplit(target).hostname != "127.0.0.1":
        raise SystemExit("this script only seeds a local throwaway database")
    result = asyncio.run(seed(target), loop_factory=asyncio.SelectorEventLoop)
    Path(sys.argv[1]).write_text(json.dumps(result), encoding="utf-8")
    print("seeded:", {k: len(v) for k, v in result.items() if isinstance(v, dict)}, {k: v["status"] for k, v in result["quotes"].items()})
