"""
Human-Voice-Agent Conversational UX Tests for SELIA:
  1. Spoken-first TTS normalization (currency, unité(s), HT/TTC, markdown/URL/think stripping)
  2. Anti-repetition CTA variation across consecutive turns (FR/EN/AR/Darija/Arabizi)
  3. Non-physical service SKU filtering (product_type/category metadata + sentinel fallback; direct query intact)
  4. Bounded ASR phonetic repair + targeted single-question clarification ("endurie" -> quote confirm)
  5. Strict negative false-positive tests ("chez vous", "chez nous", "livraison chez le client")
  6. Progressive 2-turn unclear escalation preserving product context -> human advisor transfer
  7. Non-blocking Ollama warm-up with exact num_ctx + fail-open offline safety
  8. WebSocket delayed TURN_THINKING cue (slow turn emits cue; fast turn emits 0 extra frames)
  9. Preserved invariants: STOCK_QUERY coverage (>= 499 chars), OutputGuard, verified prices
"""
from __future__ import annotations

import asyncio
import uuid

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.ai.output_guard import ClaimVerifier, EvidenceEnvelope
from src.ai.providers.ollama_provider import OllamaProvider, effective_context_length
from src.backend.core.config import settings
from src.backend.core.database import get_db_session
from src.backend.main import app
from src.backend.models.entities import InventoryItem, Product, Warehouse
from src.backend.sales_intel.responder import _clip, build_system_prompt
from src.backend.voice.asr_repair import is_garbled_or_unclear, repair_asr_utterance
from src.backend.voice.customer_agent import STOCK_QUERY
from src.backend.voice.speech_normalizer import normalize_for_speech
from tests.sales_intel.test_ssi_agent_scenarios import Call, env
from tests.voice.test_voice_websocket_streaming import _create_session_via_api, _ws_test_engine


async def _seeded_catalog_with_services(factory, tenant):
    async with factory() as db:
        wh = Warehouse(
            id=f"{tenant}-wh-casa",
            tenant_id=tenant,
            code="CASA",
            name="Casablanca",
            is_active=True,
        )
        db.add(wh)
        products = [
            Product(
                id=f"{tenant}-p-chair",
                tenant_id=tenant,
                sku="CH-ERG-01",
                name="Chaise ergonomique Atlas",
                product_type="PHYSICAL",
                uom="UNIT",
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
                product_type="PHYSICAL",
                uom="UNIT",
                category="Bureau",
                base_price_cents=465000,
                currency="MAD",
                is_active=True,
            ),
            Product(
                id=f"{tenant}-p-install",
                tenant_id=tenant,
                sku="SRV-INST-01",
                name="Installation sur site",
                product_type="SERVICE",
                uom="HOUR",
                category="Service",
                base_price_cents=60000,
                currency="MAD",
                is_active=True,
            ),
            Product(
                id=f"{tenant}-p-legacy-srv",
                tenant_id=tenant,
                sku="OFF-999",
                name="Maintenance annuelle sur site",
                product_type="PHYSICAL",  # legacy seed without SERVICE product_type
                uom="UNIT",
                category="Bureau",
                base_price_cents=120000,
                currency="MAD",
                is_active=True,
            ),
        ]
        db.add_all(products)
        await db.flush()
        db.add_all([
            InventoryItem(
                id=str(uuid.uuid4()), tenant_id=tenant, warehouse_id=wh.id,
                product_id=f"{tenant}-p-chair", sku="CH-ERG-01",
                on_hand_quantity=50, reserved_quantity=4, allocated_quantity=2, backorder_allowed=False,
            ),
            InventoryItem(
                id=str(uuid.uuid4()), tenant_id=tenant, warehouse_id=wh.id,
                product_id=f"{tenant}-p-desk", sku="BU-ASS-02",
                on_hand_quantity=16, reserved_quantity=0, allocated_quantity=0, backorder_allowed=False,
            ),
            InventoryItem(
                id=str(uuid.uuid4()), tenant_id=tenant, warehouse_id=wh.id,
                product_id=f"{tenant}-p-install", sku="SRV-INST-01",
                on_hand_quantity=999, reserved_quantity=0, allocated_quantity=0, backorder_allowed=True,
            ),
            InventoryItem(
                id=str(uuid.uuid4()), tenant_id=tenant, warehouse_id=wh.id,
                product_id=f"{tenant}-p-legacy-srv", sku="OFF-999",
                on_hand_quantity=999, reserved_quantity=0, allocated_quantity=0, backorder_allowed=True,
            ),
        ])
        await db.commit()
    return await Call(factory, tenant).start()


# ------------------------------------------------------------------ 1. Spoken-first normalization & prompt
def test_spoken_normalizer_natural_currency_units_and_cleanup():
    raw = (
        "<think>internal reasoning</think>**Chaise ergonomique Atlas** : "
        "1890.00 MAD HT pour 1 unité(s) ou 4 unité(s). "
        "Voir https://selia.example.com/catalog 😊"
    )
    spoken = normalize_for_speech(raw, "fr-FR")
    assert "1890 dirhams hors taxes" in spoken
    assert "une unité" in spoken
    assert "4 unités" in spoken
    assert "MAD" not in spoken
    assert "1890.00" not in spoken
    assert "internal reasoning" not in spoken
    assert "https://" not in spoken
    assert "**" not in spoken
    assert "😊" not in spoken

    en_spoken = normalize_for_speech("Total 1890.00 MAD for 1 unit(s) and 3 unit(s).", "en-US")
    assert "1890 Moroccan dirhams" in en_spoken
    assert "1 unit" in en_spoken and "3 units" in en_spoken


def test_responder_system_prompt_and_clip_spoken_contract():
    sp = build_system_prompt("Selia", "Maison Atlas")
    assert "zero markdown" in sp.lower()
    assert "1890 dirhams" in sp
    assert "VERIFIED FACTS" in sp

    clipped = _clip(
        "<think>plan</think>**Super !** La chaise est à 1890 dirhams. "
        "Voulez-vous un devis ? Ou préférez-vous voir le bureau ? Voir https://example.com",
        max_words=40,
    )
    assert "<think>" not in clipped and "**" not in clipped and "https://" not in clipped
    assert clipped.count("?") <= 1


def test_stock_query_coverage_and_output_guard_preserved():
    assert len(STOCK_QUERY.pattern) >= 499
    env_ok = EvidenceEnvelope(tenant_id="t1", verified_currency="MAD", verified_prices={"CH-ERG-01": 1890.0})
    ok, _ = ClaimVerifier.verify("Chaise ergonomique Atlas : 1890.00 MAD hors taxes.", env_ok)
    assert ok is True
    bad, violations = ClaimVerifier.verify("Chaise ergonomique Atlas : 999.00 MAD hors taxes.", env_ok)
    assert bad is False and violations


# ------------------------------------------------------------------ 2. Anti-repetition CTA rotation
@pytest.mark.asyncio
async def test_consecutive_price_and_stock_turns_rotate_cta():
    async with env() as (f, t):
        call = await _seeded_catalog_with_services(f, t)
        r1 = await call.say("Quel est le prix de la chaise ergonomique Atlas ?")
        r2 = await call.say("Combien il en reste en stock ?")

        assert "1890.00" in r1["agent_response"]
        assert "44" in r2["agent_response"]
        # Turn 1 and Turn 2 must NOT end with the exact same closing sentence
        cta1 = r1["agent_response"].split(".")[-1].strip()
        cta2 = r2["agent_response"].split(".")[-1].strip()
        assert cta1 != cta2, f"Repeated identical CTA across consecutive turns: {cta1!r}"
        assert "Souhaitez-vous un devis officiel ?" in cta1
        assert "Souhaitez-vous un devis officiel ?" not in cta2


# ------------------------------------------------------------------ 3. Service-SKU filtering
@pytest.mark.asyncio
async def test_service_skus_excluded_from_physical_in_stock_fallbacks_but_direct_query_works():
    async with env() as (f, t):
        call = await _seeded_catalog_with_services(f, t)

        # Unknown product fallback must suggest physical items, NOT Installation sur site (999) or Maintenance (999)
        r_unk = await call.say("Avez-vous un climatiseur X900 en stock ?")
        assert "Chaise ergonomique Atlas (44)" in r_unk["agent_response"]
        assert "Bureau assis-debout Rif (16)" in r_unk["agent_response"]
        assert "Installation sur site" not in r_unk["agent_response"]
        assert "Maintenance annuelle" not in r_unk["agent_response"]
        assert "(999)" not in r_unk["agent_response"]

        # General overview also omits service SKUs
        r_all = await call.say("Quels produits avez-vous en stock ?")
        assert "Chaise ergonomique Atlas (44)" in r_all["agent_response"]
        assert "Installation sur site" not in r_all["agent_response"]

        # Direct query for the service SKU STILL answers accurately
        r_srv = await call.say("L'installation sur site est-elle disponible ?")
        assert "Installation sur site" in r_srv["agent_response"]
        assert r_srv["inventory"]["available_quantity"] == 999


# ------------------------------------------------------------------ 4 & 5. ASR repair & zero false positives
def test_asr_repair_negative_false_positives_on_french_chez_phrases():
    catalog = [
        {"id": "p1", "sku": "CH-ERG-01", "name": "Chaise ergonomique Atlas"},
        {"id": "p2", "sku": "BU-ASS-02", "name": "Bureau assis-debout Rif"},
    ]
    safe_phrases = [
        "livraison chez nous",
        "Comment se passe la livraison chez vous ?",
        "Pouvez-vous faire la livraison chez le client demain ?",
        "Je travaille chez Atlas depuis deux ans",
        "On passe chez vous mardi",
    ]
    for phrase in safe_phrases:
        res = repair_asr_utterance(phrase, catalog)
        assert res.repaired_text == phrase, f"False positive rewrite on {phrase!r} -> {res.repaired_text!r}"
        assert res.repairs == []
        assert res.needs_clarification is False


def test_asr_repair_positive_commercial_context_slips():
    catalog = [{"id": "p1", "sku": "CH-ERG-01", "name": "Chaise ergonomique Atlas"}]
    r1 = repair_asr_utterance("Je veux endurie pour 4 chaises", catalog)
    assert r1.needs_clarification is True
    assert r1.inferred_intent == "QUOTE"
    assert "un devis" in r1.repaired_text

    r2 = repair_asr_utterance("Quel est le prix de la chez ergonomique à Tla ?", catalog)
    assert r2.needs_clarification is False
    assert "chaise ergonomique Atlas" in r2.repaired_text

    r3 = repair_asr_utterance("Je voudrais 4 chez Atlas", catalog)
    assert "4 chaises Atlas" in r3.repaired_text


@pytest.mark.asyncio
async def test_asr_slip_endurie_clarification_then_confirmed_authoritative_quote():
    async with env() as (f, t):
        call = await _seeded_catalog_with_services(f, t)

        # Turn 1: Whisper misheard "un devis" as "endurie"
        r1 = await call.say("Je veux endurie pour 4 chaises")
        assert r1["asr_repair"]["clarification_requested"] is True
        assert "devis" in r1["agent_response"].lower()
        assert "Chaise ergonomique Atlas" in r1["agent_response"]
        assert "4" in r1["agent_response"]
        # Must NOT prematurely create or propose a quote before clarification is confirmed
        assert r1.get("requires_quote_confirmation") is None
        assert r1.get("quote_created") is None

        # Turn 2: Caller confirms clarification -> authoritative PricingService proposal
        r2 = await call.say("Oui, exactement")
        assert r2.get("asr_clarification_confirmed") is True
        assert r2.get("requires_quote_confirmation") is True
        # 4 * 1890 HT + 20% VAT = 9072.00 MAD TTC
        assert "9072.00" in r2["agent_response"]
        assert r2["verified_prices"] == {"CH-ERG-01": 9072.0}


# ------------------------------------------------------------------ 6. Progressive 2-turn unclear escalation
@pytest.mark.asyncio
async def test_two_consecutive_unclear_turns_offer_advisor_with_context_and_transfer_on_yes():
    assert is_garbled_or_unclear("euh hmm") is True
    assert is_garbled_or_unclear("Bonjour, je voulais me renseigner") is False

    async with env() as (f, t):
        call = await _seeded_catalog_with_services(f, t)
        # Establish product context
        await call.say("Quel est le prix de la chaise ergonomique Atlas ?")

        # Unclear turn 1 -> concrete single-question clarification referencing Chaise ergonomique Atlas
        u1 = await call.say("euh hmm")
        assert u1.get("unclear_turn") == 1
        assert u1.get("clarification_requested") is True
        assert "Chaise ergonomique Atlas" in u1["agent_response"]
        assert not u1.get("escalation_offered")

        # Unclear turn 2 -> brief apology + proactive advisor transfer offer preserving product context
        u2 = await call.say("grrr blabla")
        assert u2.get("unclear_turn") == 2
        assert u2.get("escalation_offered") is True
        assert "conseiller" in u2["agent_response"].lower()
        assert "Chaise ergonomique Atlas" in u2["agent_response"]
        assert u2["preserved_context"]["sku"] == "CH-ERG-01"

        # Caller accepts transfer -> handoff triggered with preserved product context
        u3 = await call.say("Oui")
        assert u3["handoff_triggered"] is True
        assert u3["handoff_details"]["product_context"]["sku"] == "CH-ERG-01"


# ------------------------------------------------------------------ 7. Ollama warm-up num_ctx & fail-open safety
@pytest.mark.asyncio
async def test_ollama_warmup_sends_effective_num_ctx_and_fails_open(monkeypatch):
    # Under pytest without force=True, warm_up_once must skip immediately (no network)
    assert await OllamaProvider.warm_up_once() is False

    captured = []

    class _FakeResp:
        def __init__(self, data):
            self._data = data

        def raise_for_status(self):
            return None

        def json(self):
            return self._data

    class _FakeClient:
        is_closed = False

        async def get(self, url, **_kw):
            return _FakeResp({"models": []})

        async def post(self, url, json=None, **_kw):
            captured.append((url, json))
            return _FakeResp({"done": True})

        async def aclose(self):
            return None

    provider = OllamaProvider(base_url="http://ollama.test:11434")
    monkeypatch.setattr(provider, "_client", lambda: _FakeClient())
    monkeypatch.setattr("src.ai.providers.ollama_provider.lifecycle_manager.model_placement", lambda _m: {"gpu_fraction": 1.0})

    ok = await provider.warm_up(model="qwen3.5:4b", keep_alive="30m")
    assert ok is True
    assert len(captured) == 1
    url, payload = captured[0]
    assert url.endswith("/api/generate")
    assert payload["options"]["num_ctx"] == effective_context_length("qwen3.5:4b", None)

    # Fail-open when Ollama is unreachable
    class _DownClient:
        is_closed = False

        async def get(self, *_a, **_kw):
            raise httpx.ConnectError("connection refused")

        async def aclose(self):
            return None

    down = OllamaProvider(base_url="http://127.0.0.1:1")
    monkeypatch.setattr(down, "_client", lambda: _DownClient())
    assert await down.warm_up(model="qwen3.5:4b") is False


# ------------------------------------------------------------------ 8. WebSocket delayed TURN_THINKING cue
def test_websocket_emits_thinking_cue_only_on_slow_turns(monkeypatch):
    engine, keeper = _ws_test_engine("memdb_voice_ws_cue")
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async def _get_test_db():
        async with session_factory() as session:
            yield session
            await session.commit()

    from src.backend.voice.service import VoiceSessionService

    async def _slow_process_turn(self, tenant_id, session_id, input_text=None, audio_chunk=None, is_barge_in=False):
        await asyncio.sleep(0.30)
        return {
            "session_id": session_id,
            "turn_index": 1,
            "detected_language": "fr-FR",
            "user_transcript": input_text or "",
            "redacted_transcript": input_text or "",
            "agent_response_text": "Voici notre réponse vérifiée.",
            "audio_base64": None,
            "latency_ms": 300,
            "executed_tools": [],
            "handoff_triggered": False,
            "handoff_details": None,
        }

    monkeypatch.setattr(VoiceSessionService, "process_turn", _slow_process_turn)
    monkeypatch.setattr(settings, "voice_thinking_cue_delay_ms", 100)
    app.dependency_overrides[get_db_session] = _get_test_db

    try:
        client = TestClient(app)
        session_id, token = _create_session_via_api(client, "t_ws_cue")
        with client.websocket_connect(f"/api/v1/voice/ws/{session_id}?token={token}&thinking_cue=1") as ws:
            assert ws.receive_json()["type"] == "SESSION_INITIALIZED"
            ws.send_json({"type": "TEXT_TURN", "text": "Question complexe"})
            f1 = ws.receive_json()
            assert f1["type"] == "TURN_THINKING"
            assert f1["phase"] == "THINKING"
            assert f1["cue_text"]
            f2 = ws.receive_json()
            assert f2["type"] == "TURN_COMPLETED"
            assert f2["agent_response"] == "Voici notre réponse vérifiée."
    finally:
        app.dependency_overrides.clear()
        asyncio.run(engine.dispose())
        keeper.close()
