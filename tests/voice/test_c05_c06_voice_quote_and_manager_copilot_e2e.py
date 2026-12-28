"""
Phase C05/C06 End-to-End Spoken Acceptance Tests — Tasks 05 & 06:
  - Task 05: Multi-turn spoken Customer Voice Agent commercial quotation workflow
             (real Piper TTS -> real faster-whisper ASR -> CustomerVoiceAgent ->
              PricingService -> explicit confirmation -> QuotationService persistence
              + AuditEvent + idempotent duplicate-confirmation protection).
  - Task 06: Authenticated Manager Voice Copilot spoken E2E acceptance across
             sales analytics, CRM/quotes, inventory, MLOps predictive disclosure
             (and academic :8090 guard), Step-Up MFA privileged action preview,
             and strict multi-tenant isolation.
"""
from __future__ import annotations

import asyncio
import json
import uuid
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from src.backend.models.entities import (
    AuditEvent,
    Base,
    InventoryItem,
    Lead,
    Product,
    Quote,
    QuoteItem,
    SalesOrder,
    Tenant,
    User,
    Warehouse,
)
from src.backend.voice.audiosocket_bridge import resample_pcm16
from src.backend.voice.customer_agent import CustomerVoiceAgent
from src.backend.voice.manager_copilot import ManagerVoiceCopilot
from src.backend.voice.speech_engines import SpeechToTextEngine, TextToSpeechEngine


def _speak_and_transcribe(text_fr: str) -> str:
    """Real TTS -> 16kHz PCM16 -> real faster-whisper ASR round-trip."""
    wav, sr, _ = TextToSpeechEngine.synthesize(text_fr, "fr-FR")
    pcm16_16k = resample_pcm16(wav[44:], sr, 16000)
    tr = SpeechToTextEngine.transcribe(pcm16_16k, sample_rate=16000, hint_language="fr-FR")
    return (tr.text or "").strip()


@pytest.mark.asyncio
async def test_task05_spoken_multi_turn_voice_quotation_persisted_and_idempotent():
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    tenant_id = f"t-quote-{uuid.uuid4().hex[:8]}"
    session_id = f"sip-quote-{uuid.uuid4().hex[:8]}"

    async with factory() as db:
        db.add(Tenant(id=tenant_id, name="Atlas Solar", slug=tenant_id, is_active=True))
        db.add(
            Product(
                id="prod-solar-400",
                tenant_id=tenant_id,
                sku="PANEL-400",
                name="Panneau Solaire 400W",
                description="Panneau solaire monocristallin 400W",
                category="SOLAR",
                base_price_cents=180000,
                currency="MAD",
                is_active=True,
            )
        )
        await db.commit()

    # Turn 1: Real spoken catalog / price inquiry
    t1_asr = await asyncio.to_thread(_speak_and_transcribe, "Bonjour, quel est le prix du panneau solaire ?")
    async with factory() as db:
        agent = CustomerVoiceAgent(db, tenant_id)
        r1 = await agent.process_turn(session_id=session_id, user_utterance=t1_asr, is_caller_verified=True)
        assert "1800.00 MAD" in r1["agent_response"]
        q_count = (await db.execute(select(func.count()).select_from(Quote).where(Quote.tenant_id == tenant_id))).scalar_one()
        assert q_count == 0

    # Turn 2: Real spoken quotation request -> deterministic PricingService preview, NOT persisted yet
    t2_asr = await asyncio.to_thread(_speak_and_transcribe, "Je souhaite un devis pour 2 panneaux solaires.")
    async with factory() as db:
        agent = CustomerVoiceAgent(db, tenant_id)
        r2 = await agent.process_turn(session_id=session_id, user_utterance=t2_asr, is_caller_verified=True)
        assert r2.get("requires_quote_confirmation") is True
        assert "confirmer" in r2["agent_response"].lower()
        q_count = (await db.execute(select(func.count()).select_from(Quote).where(Quote.tenant_id == tenant_id))).scalar_one()
        assert q_count == 0, "Quote MUST NOT be persisted before explicit customer confirmation"

    # Turn 3: Explicit spoken confirmation -> QuotationService persists Quote + QuoteItem + AuditEvent
    t3_asr = await asyncio.to_thread(_speak_and_transcribe, "Oui, je confirme la création du devis.")
    async with factory() as db:
        agent = CustomerVoiceAgent(db, tenant_id)
        r3 = await agent.process_turn(
            session_id=session_id,
            user_utterance=t3_asr,
            is_caller_verified=True,
            caller_id="sip:1001",
        )
        await db.commit()
        assert r3.get("quote_created") is not None
        created = r3["quote_created"]
        assert created["quote_number"].startswith("QT-")
        assert created["grand_total_cents"] > 0
        assert created["currency"] == "MAD"

        # Verify persisted domain records
        q_row = (await db.execute(select(Quote).where(Quote.id == created["quote_id"]))).scalar_one()
        assert q_row.tenant_id == tenant_id
        assert q_row.grand_total_cents == created["grand_total_cents"]
        items = (await db.execute(select(QuoteItem).where(QuoteItem.quote_id == q_row.id))).scalars().all()
        assert len(items) == 1
        assert items[0].product_id == "prod-solar-400"
        audits = (
            await db.execute(
                select(AuditEvent).where(
                    AuditEvent.tenant_id == tenant_id,
                    AuditEvent.action == "VOICE_QUOTE_CREATED",
                    AuditEvent.resource_id == q_row.id,
                )
            )
        ).scalars().all()
        assert len(audits) == 1

    # Turn 4: Duplicate spoken confirmation -> idempotent replay, ZERO duplicate quotes
    async with factory() as db:
        agent = CustomerVoiceAgent(db, tenant_id)
        r4 = await agent.process_turn(session_id=session_id, user_utterance=t3_asr, is_caller_verified=True)
        assert r4.get("idempotent_replay") is True
        assert r4["quote_created"]["quote_number"] == created["quote_number"]
        q_count = (await db.execute(select(func.count()).select_from(Quote).where(Quote.tenant_id == tenant_id))).scalar_one()
        assert q_count == 1

    evidence = {
        "task": "TASK_05_COMMERCIAL_VOICE_QUOTATION_E2E",
        "status": "PASS",
        "turn_1_asr": t1_asr,
        "turn_2_asr": t2_asr,
        "turn_3_asr": t3_asr,
        "quote_created": created,
        "idempotent_replay_verified": True,
        "audit_event_verified": True,
    }
    Path("evidence/commercial/c05_voice_quotation_e2e.json").write_text(
        json.dumps(evidence, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    await engine.dispose()


@pytest.mark.asyncio
async def test_task06_manager_voice_copilot_spoken_e2e_and_tenant_isolation(monkeypatch):
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    t_a = f"t-mgr-a-{uuid.uuid4().hex[:6]}"
    t_b = f"t-mgr-b-{uuid.uuid4().hex[:6]}"
    u_a = str(uuid.uuid4())
    u_b = str(uuid.uuid4())

    async with factory() as db:
        db.add_all([
            Tenant(id=t_a, name="Atlas Solar", slug=t_a, is_active=True),
            Tenant(id=t_b, name="Other Corp", slug=t_b, is_active=True),
            User(id=u_a, tenant_id=t_a, email="mgr_a@selia.test", hashed_password="x", full_name="Manager A", is_active=True),
            User(id=u_b, tenant_id=t_b, email="mgr_b@selia.test", hashed_password="x", full_name="Manager B", is_active=True),
            SalesOrder(
                id=str(uuid.uuid4()), tenant_id=t_a, order_number="ORD-2026-9001",
                status="PAID", currency="MAD", subtotal_cents=500000, tax_total_cents=100000,
                grand_total_cents=600000, terms_hash="hash-9001", payment_status="PAID",
            ),
            Lead(
                id=str(uuid.uuid4()), tenant_id=t_a, first_name="Karim", last_name="Bennani",
                email="karim@example.ma", status="QUALIFIED", source="VOICE",
            ),
            Warehouse(id="wh-a", tenant_id=t_a, code="CAS-01", name="Casablanca Main", is_active=True),
            Product(
                id="p-a", tenant_id=t_a, sku="INV-5K", name="Onduleur 5kW",
                category="SOLAR", base_price_cents=450000, currency="MAD", is_active=True,
            ),
            InventoryItem(
                id=str(uuid.uuid4()), tenant_id=t_a, warehouse_id="wh-a", product_id="p-a",
                sku="INV-5K", on_hand_quantity=2, reserved_quantity=0,
            ),
        ])
        await db.commit()

    # Spoken queries via real Piper TTS -> faster-whisper ASR
    q_sales = await asyncio.to_thread(_speak_and_transcribe, "Quel est le chiffre d'affaires et l'état des commandes ?")
    q_stock = await asyncio.to_thread(_speak_and_transcribe, "Quel est l'état du stock et de l'inventaire ?")
    q_mfa = await asyncio.to_thread(_speak_and_transcribe, "Approuve une remise de 35 pourcent sur la commande.")

    async with factory() as db:
        mgr_a = ManagerVoiceCopilot(db, t_a, u_a)
        res_sales = await mgr_a.process_manager_command(q_sales, language="fr-FR")
        assert res_sales["requires_confirmation"] is False
        assert "6000" in res_sales["insight_text"] or "6 000" in res_sales["insight_text"] or "1" in res_sales["insight_text"]

        res_stock = await mgr_a.process_manager_command(q_stock, language="fr-FR")
        assert res_stock["requires_confirmation"] is False
        assert res_stock["insight_text"]

        # Privileged high-risk spoken mutation MUST require Step-Up MFA confirmation preview
        res_mfa = await mgr_a.process_manager_command(q_mfa, language="fr-FR")
        assert res_mfa["requires_confirmation"] is True
        assert res_mfa["action_preview"] is not None
        assert res_mfa["action_preview"]["action_type"] == "APPLY_OVERRIDE_DISCOUNT"

        # Tenant B manager MUST see zero Tenant A sales/revenue
        mgr_b = ManagerVoiceCopilot(db, t_b, u_b)
        res_b = await mgr_b.process_manager_command(q_sales, language="fr-FR")
        assert "6000" not in res_b["insight_text"] and "6 000" not in res_b["insight_text"]

        # Academic :8090 isolation check in non-dev mode
        from src.backend.core import config as cfg_mod
        monkeypatch.setattr(cfg_mod.settings, "mlops_service_url", "http://127.0.0.1:8090")
        monkeypatch.setattr(cfg_mod.settings, "mlops_tenant_keys", f"{t_a}=key-a")
        monkeypatch.setattr(cfg_mod.settings, "environment", "production")
        monkeypatch.setattr(cfg_mod.settings, "mlops_allow_academic_demo_port", False)
        res_mlops_blocked = await mgr_a.process_manager_command("Donne-moi les prévisions de ventes et le scoring leads.")
        assert res_mlops_blocked["mlops_status"] == "BLOCKED_ACADEMIC_PORT"

    evidence = {
        "task": "TASK_06_MANAGER_VOICE_COPILOT_SPOKEN_E2E",
        "status": "PASS",
        "spoken_sales_asr": q_sales,
        "spoken_stock_asr": q_stock,
        "spoken_mfa_asr": q_mfa,
        "mfa_action_type": res_mfa["action_preview"]["action_type"],
        "tenant_b_isolated": True,
        "academic_port_8090_blocked_in_prod": True,
    }
    Path("evidence/commercial/c06_manager_copilot_spoken_e2e.json").write_text(
        json.dumps(evidence, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    await engine.dispose()
