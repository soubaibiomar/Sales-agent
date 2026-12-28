"""
Task 07 — Commercial Telephone Regression & Speech Intelligibility Tests:
  - Multi-segment quote ID speech normalization (`QT-202612-8134BD` -> no "boulevard" expansion!)
  - Quantity `2 x Panneau` -> `"2 unités de Panneau"` (no "Expano" artifact!)
  - Real Piper TTS -> faster-whisper ASR intelligibility check on normalized quotation confirmation
  - Expired confirmation state (TTL exceeded -> rejected, zero DB quotes created)
  - Invalid quantities (`0`, `500` -> rejected cleanly, zero DB quotes created)
  - Cross-tenant pending-quote isolation (Tenant B cannot confirm Tenant A's quote)
  - Unverified/ambiguous confirmation with no pending quote -> zero DB quotes created.
"""
from __future__ import annotations

import asyncio
import time
import uuid

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from src.backend.models.entities import Base, Product, Quote, Tenant
from src.backend.voice.audiosocket_bridge import resample_pcm16
from src.backend.voice.customer_agent import CustomerVoiceAgent
from src.backend.voice.speech_engines import SpeechToTextEngine, TextToSpeechEngine
from src.backend.voice.speech_normalizer import normalize_for_speech


def test_task07_speech_normalizer_quote_id_and_quantity_intelligibility():
    raw = "Parfait, votre devis officiel QT-202612-8134BD a été créé pour 2 x Panneau Solaire 400W, pour un montant total TTC de 4320.00 MAD."
    norm = normalize_for_speech(raw, "fr-FR")
    assert "Q T, 20 26 12, 8 1 3 4 B D" in norm
    assert "2 unités de Panneau Solaire 400 watts" in norm
    assert "4320 dirhams" in norm
    assert "QT-202612-8134BD" not in norm
    assert "MAD" not in norm


@pytest.mark.asyncio
async def test_task07_real_tts_asr_no_boulevard_or_expano_artifact():
    raw = "Parfait, votre devis officiel QT-202612-8134BD a été créé pour 2 x Panneau Solaire 400W, pour un montant total TTC de 4320.00 MAD."
    norm = normalize_for_speech(raw, "fr-FR")

    def _roundtrip():
        wav, sr, _ = TextToSpeechEngine.synthesize(norm, "fr-FR")
        pcm16 = resample_pcm16(wav[44:], sr, 16000)
        return SpeechToTextEngine.transcribe(pcm16, sample_rate=16000, hint_language="fr-FR").text

    heard = (await asyncio.to_thread(_roundtrip)).lower()
    assert "boulevard" not in heard, f"Piper expanded BD into boulevard: {heard}"
    assert "expano" not in heard, f"Piper slurred '2 x Panneau' into Expano: {heard}"
    assert "4320" in heard or "4 320" in heard, f"Exact price lost in speech: {heard}"


@pytest.mark.asyncio
async def test_task07_quotation_edge_cases_expiry_invalid_qty_and_tenant_isolation():
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    t_a = f"t-reg-a-{uuid.uuid4().hex[:6]}"
    t_b = f"t-reg-b-{uuid.uuid4().hex[:6]}"
    sess = f"sip-reg-{uuid.uuid4().hex[:6]}"

    async with factory() as db:
        db.add_all([
            Tenant(id=t_a, name="Atlas Solar", slug=t_a, is_active=True),
            Tenant(id=t_b, name="Other Corp", slug=t_b, is_active=True),
            Product(
                id="p-400", tenant_id=t_a, sku="PANEL-400", name="Panneau Solaire 400W",
                category="SOLAR", base_price_cents=180000, currency="MAD", is_active=True,
            ),
        ])
        await db.commit()

    async with factory() as db:
        agent_a = CustomerVoiceAgent(db, t_a)
        agent_b = CustomerVoiceAgent(db, t_b)

        # 1. Invalid zero and excessive (>100) quantities rejected cleanly
        r_zero = await agent_a.process_turn(sess, "Je souhaite un devis pour 0 panneaux.", is_caller_verified=True)
        assert r_zero.get("invalid_quantity") is True
        r_huge = await agent_a.process_turn(sess, "Je souhaite un devis pour 500 panneaux.", is_caller_verified=True)
        assert r_huge.get("invalid_quantity") is True

        # 2. Valid proposal stored for Tenant A
        r_prop = await agent_a.process_turn(sess, "Je souhaite un devis pour 2 panneaux solaires.", is_caller_verified=True)
        assert r_prop.get("requires_quote_confirmation") is True

        # 3. Cross-tenant isolation: Tenant B confirming the SAME session_id creates ZERO quotes
        r_cross = await agent_b.process_turn(sess, "Oui, je confirme le devis.", is_caller_verified=True)
        assert r_cross.get("quote_created") is None

        # 4. Expired confirmation state (simulate TTL expiration) -> rejected cleanly
        CustomerVoiceAgent._PENDING_QUOTES[(t_a, sess)]["created_at"] = time.monotonic() - 700.0
        r_exp = await agent_a.process_turn(sess, "Oui, je confirme la création du devis.", is_caller_verified=True)
        assert r_exp.get("quote_expired") is True
        assert r_exp.get("quote_created") is None

        total_quotes = (await db.execute(select(func.count()).select_from(Quote))).scalar_one()
        assert total_quotes == 0

    await engine.dispose()
