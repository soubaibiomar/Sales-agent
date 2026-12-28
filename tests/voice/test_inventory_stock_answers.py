"""Real inventory stock lookup tests for CustomerVoiceAgent (FR/EN/AR/Darija/Arabizi, multi-warehouse, OOS, unknown, price/quote intact)."""
import uuid

import pytest

from src.backend.models.entities import InventoryItem, Product, Warehouse
from tests.sales_intel.test_ssi_agent_scenarios import Call, env


async def _seeded_office_call(factory, tenant, *, multi_warehouse: bool = False):
    """Seed realistic Maison Atlas-like products + warehouses + inventory rows."""
    async with factory() as db:
        wh_casa = Warehouse(
            id=f"{tenant}-wh-casa",
            tenant_id=tenant,
            code="CASA",
            name="Casablanca",
            is_active=True,
        )
        db.add(wh_casa)
        wh_rabat = None
        wh_closed = None
        if multi_warehouse:
            wh_rabat = Warehouse(
                id=f"{tenant}-wh-rabat",
                tenant_id=tenant,
                code="RABAT",
                name="Rabat",
                is_active=True,
            )
            wh_closed = Warehouse(
                id=f"{tenant}-wh-old",
                tenant_id=tenant,
                code="OLD",
                name="Ancien Dépôt",
                is_active=False,
            )
            db.add_all([wh_rabat, wh_closed])

        products = [
            Product(
                id=f"{tenant}-p-chair",
                tenant_id=tenant,
                sku="CH-ERG-01",
                name="Chaise ergonomique Atlas",
                category="Bureau",
                base_price_cents=189000,
                currency="MAD",
                is_active=True,
            ),
            Product(
                id=f"{tenant}-p-desk",
                tenant_id=tenant,
                sku="BU-ASS-02",
                name="Bureau assis-debout Rif",
                category="Bureau",
                base_price_cents=465000,
                currency="MAD",
                is_active=True,
            ),
            Product(
                id=f"{tenant}-p-caisson",
                tenant_id=tenant,
                sku="CA-MOD-04",
                name="Caisson mobile 3 tiroirs",
                category="Bureau",
                base_price_cents=98000,
                currency="MAD",
                is_active=True,
            ),
            Product(
                id=f"{tenant}-p-lamp",
                tenant_id=tenant,
                sku="LA-LED-03",
                name="Lampe LED articulée",
                category="Éclairage",
                base_price_cents=42000,
                currency="MAD",
                is_active=True,
            ),
            Product(
                id=f"{tenant}-p-screen",
                tenant_id=tenant,
                sku="EC-27-05",
                name="Écran 27 pouces QHD",
                category="Écrans",
                base_price_cents=279000,
                currency="MAD",
                is_active=True,
            ),
        ]
        db.add_all(products)
        await db.flush()

        # Chaise: 50 on_hand - 4 reserved - 2 allocated = 44 ATP in Casablanca
        db.add(InventoryItem(
            id=str(uuid.uuid4()),
            tenant_id=tenant,
            warehouse_id=wh_casa.id,
            product_id=f"{tenant}-p-chair",
            sku="CH-ERG-01",
            on_hand_quantity=50,
            reserved_quantity=4,
            allocated_quantity=2,
            backorder_allowed=False,
        ))
        # Bureau: 16 ATP in Casablanca (+ 9 in Rabat and 99 in inactive depot when multi_warehouse)
        db.add(InventoryItem(
            id=str(uuid.uuid4()),
            tenant_id=tenant,
            warehouse_id=wh_casa.id,
            product_id=f"{tenant}-p-desk",
            sku="BU-ASS-02",
            on_hand_quantity=16,
            reserved_quantity=0,
            allocated_quantity=0,
            backorder_allowed=False,
        ))
        if multi_warehouse:
            db.add(InventoryItem(
                id=str(uuid.uuid4()),
                tenant_id=tenant,
                warehouse_id=wh_rabat.id,
                product_id=f"{tenant}-p-desk",
                sku="BU-ASS-02",
                on_hand_quantity=12,
                reserved_quantity=3,
                allocated_quantity=0,
                backorder_allowed=False,
            ))
            # Inactive warehouse must NOT be counted
            db.add(InventoryItem(
                id=str(uuid.uuid4()),
                tenant_id=tenant,
                warehouse_id=wh_closed.id,
                product_id=f"{tenant}-p-desk",
                sku="BU-ASS-02",
                on_hand_quantity=99,
                reserved_quantity=0,
                allocated_quantity=0,
                backorder_allowed=False,
            ))
            # Chaise has 0 stock in Rabat -> should still report clean single warehouse (Casablanca)
            db.add(InventoryItem(
                id=str(uuid.uuid4()),
                tenant_id=tenant,
                warehouse_id=wh_rabat.id,
                product_id=f"{tenant}-p-chair",
                sku="CH-ERG-01",
                on_hand_quantity=0,
                reserved_quantity=0,
                allocated_quantity=0,
                backorder_allowed=False,
            ))

        # Caisson: 0 ATP, backorder_allowed=False (strict out of stock)
        db.add(InventoryItem(
            id=str(uuid.uuid4()),
            tenant_id=tenant,
            warehouse_id=wh_casa.id,
            product_id=f"{tenant}-p-caisson",
            sku="CA-MOD-04",
            on_hand_quantity=0,
            reserved_quantity=0,
            allocated_quantity=0,
            backorder_allowed=False,
        ))
        # Lampe: 2 on_hand - 2 reserved = 0 ATP, backorder_allowed=True
        db.add(InventoryItem(
            id=str(uuid.uuid4()),
            tenant_id=tenant,
            warehouse_id=wh_casa.id,
            product_id=f"{tenant}-p-lamp",
            sku="LA-LED-03",
            on_hand_quantity=2,
            reserved_quantity=2,
            allocated_quantity=0,
            backorder_allowed=True,
        ))
        # Écran: intentionally NO InventoryItem row -> treated as 0 ATP out-of-stock without error
        await db.commit()
    return await Call(factory, tenant).start()


@pytest.mark.asyncio
async def test_fr_in_stock_exact_atp_and_single_warehouse():
    async with env() as (f, t):
        call = await _seeded_office_call(f, t)
        r = await call.say("La chaise ergonomique Atlas est-elle en stock ?")
        assert "Chaise ergonomique Atlas" in r["agent_response"]
        assert "44" in r["agent_response"]
        assert "Casablanca" in r["agent_response"]
        assert r["inventory"]["available_quantity"] == 44
        assert r["inventory"]["in_stock"] is True
        assert any(tool["tool_name"] == "check_inventory_stock" for tool in r["executed_tools"])
        # Pure stock question must not invent or force a price-only reply
        assert "hors taxes" not in r["agent_response"]


@pytest.mark.asyncio
async def test_fr_out_of_stock_and_backorder_and_missing_row():
    async with env() as (f, t):
        call = await _seeded_office_call(f, t)

        r_oos = await call.say("Le caisson mobile 3 tiroirs est-il disponible ?")
        assert "Caisson mobile 3 tiroirs" in r_oos["agent_response"]
        assert "rupture de stock" in r_oos["agent_response"].lower()
        assert r_oos["inventory"]["available_quantity"] == 0
        assert r_oos["inventory"]["in_stock"] is False

        r_bo = await call.say("Combien il en reste pour la lampe LED articulée ?")
        assert "Lampe LED articulée" in r_bo["agent_response"]
        assert "commande" in r_bo["agent_response"].lower()
        assert r_bo["inventory"]["available_quantity"] == 0
        assert r_bo["inventory"]["backorder_allowed"] is True

        # Accent-free query for product with no inventory_items row -> clean 0 ATP, no 500
        r_missing = await call.say("L'ecran 27 pouces est-il en stock ?")
        assert "Écran 27 pouces QHD" in r_missing["agent_response"]
        assert "rupture de stock" in r_missing["agent_response"].lower()
        assert r_missing["inventory"]["available_quantity"] == 0


@pytest.mark.asyncio
async def test_multi_warehouse_aggregation_and_inactive_exclusion():
    async with env() as (f, t):
        call = await _seeded_office_call(f, t, multi_warehouse=True)

        # Bureau: 16 (Casablanca) + 9 (Rabat) = 25 total; inactive depot (99) excluded
        r_multi = await call.say("Combien de bureaux assis-debout Rif avez-vous en stock ?")
        assert "Bureau assis-debout Rif" in r_multi["agent_response"]
        assert "25" in r_multi["agent_response"]
        assert "Casablanca : 16" in r_multi["agent_response"]
        assert "Rabat : 9" in r_multi["agent_response"]
        assert "Ancien" not in r_multi["agent_response"]
        assert r_multi["inventory"]["available_quantity"] == 25
        assert r_multi["inventory"]["warehouses"] == {"Casablanca": 16, "Rabat": 9}

        # Chaise: 44 in Casablanca, 0 in Rabat -> single warehouse string, no Rabat: 0 noise
        r_single = await call.say("La chaise ergonomique Atlas est-elle en stock ?")
        assert "44" in r_single["agent_response"]
        assert "Casablanca" in r_single["agent_response"]
        assert "Rabat" not in r_single["agent_response"]


@pytest.mark.asyncio
async def test_unknown_product_stock_and_general_stock_overview():
    async with env() as (f, t):
        call = await _seeded_office_call(f, t)

        r_unk = await call.say("Avez-vous un climatiseur X900 en stock ?")
        assert r_unk["inventory"]["product_found"] is False
        assert "pas trouvé" in r_unk["agent_response"].lower()
        assert "Chaise ergonomique Atlas (44)" in r_unk["agent_response"]
        assert "Caisson mobile" not in r_unk["agent_response"]

        r_all = await call.say("Quels produits avez-vous en stock ?")
        assert r_all["inventory"]["scope"] == "ALL"
        assert "Chaise ergonomique Atlas (44)" in r_all["agent_response"]
        assert "Bureau assis-debout Rif (16)" in r_all["agent_response"]


@pytest.mark.asyncio
async def test_multilingual_stock_en_ar_darija():
    async with env() as (f, t):
        await _seeded_office_call(f, t)

        call_en = await Call(f, t, language="en-US").start()
        r_en = await call_en.say("Is Chaise ergonomique Atlas in stock?")
        assert "Chaise ergonomique Atlas" in r_en["agent_response"]
        assert "44" in r_en["agent_response"]
        assert "in stock" in r_en["agent_response"].lower()

        r_en_oos = await call_en.say("How many Caisson mobile 3 tiroirs are left?")
        assert "out of stock" in r_en_oos["agent_response"].lower()

        call_ar = await Call(f, t, language="ar-MA").start()
        r_ar = await call_ar.say("هل Chaise ergonomique Atlas متوفر في المخزون؟")
        assert "Chaise ergonomique Atlas" in r_ar["agent_response"]
        assert "44" in r_ar["agent_response"]
        assert "متوفر" in r_ar["agent_response"]

        call_aryl = await Call(f, t, language="ary-Latn").start()
        r_aryl = await call_aryl.say("wach kayn Chaise ergonomique Atlas f stock?")
        assert "Chaise ergonomique Atlas" in r_aryl["agent_response"]
        assert "44" in r_aryl["agent_response"]


@pytest.mark.asyncio
async def test_follow_up_stock_question_uses_prior_turn_product():
    async with env() as (f, t):
        call = await _seeded_office_call(f, t)
        r1 = await call.say("Quel est le prix de la chaise ergonomique Atlas ?")
        assert "1890.00" in r1["agent_response"]

        r2 = await call.say("Combien il en reste ?")
        assert "Chaise ergonomique Atlas" in r2["agent_response"]
        assert "44" in r2["agent_response"]
        assert r2["inventory"]["available_quantity"] == 44


@pytest.mark.asyncio
async def test_combined_stock_and_price_plus_price_and_quote_flows_intact():
    async with env() as (f, t):
        call = await _seeded_office_call(f, t)

        # Combined stock + price
        r_both = await call.say("La chaise ergonomique Atlas est-elle en stock et quel est son prix ?")
        assert "44" in r_both["agent_response"]
        assert "1890.00" in r_both["agent_response"]
        assert r_both["verified_prices"] == {"CH-ERG-01": 1890.0}

        # Pure price query remains on price path
        r_price = await call.say("Quel est le prix du bureau assis-debout Rif ?")
        assert "Bureau assis-debout Rif" in r_price["agent_response"]
        assert "4650.00" in r_price["agent_response"]
        assert "hors taxes" in r_price["agent_response"]
        assert r_price["verified_prices"] == {"BU-ASS-02": 4650.0}

        # Quote creation flow remains intact (2 * 1890 HT + 20% VAT = 4536.00 MAD TTC)
        r_quote = await call.say("Je voudrais un devis pour 2 chaises ergonomiques Atlas.")
        assert "2 unité(s) de Chaise ergonomique Atlas" in r_quote["agent_response"]
        assert "4536.00" in r_quote["agent_response"]


@pytest.mark.asyncio
async def test_stock_lookup_is_tenant_isolated():
    async with env() as (f, t1):
        call_t1 = await _seeded_office_call(f, t1)
        r1 = await call_t1.say("La chaise ergonomique Atlas est-elle en stock ?")
        assert r1["inventory"]["available_quantity"] == 44

        t2 = f"tenant-other-{uuid.uuid4().hex[:8]}"
        call_t2 = await Call(f, t2).start()
        r2 = await call_t2.say("La chaise ergonomique Atlas est-elle en stock ?")
        assert "44" not in r2["agent_response"]
        assert "Casablanca" not in r2["agent_response"]
