"""A caller who names a product hears that product's price and gets a quote for it, wherever it sits in the catalogue."""
import pytest

from src.backend.models.entities import Product
from tests.sales_intel.test_ssi_agent_scenarios import Call, env

OFFICE = [("Bureau assis-debout Rif", 465000), ("Caisson mobile 3 tiroirs", 98000), ("Chaise ergonomique Atlas", 189000),
          ("Installation sur site", 60000), ("Lampe LED articulée", 42000), ("Vidéoprojecteur Zagora", 279000)]


async def _office_call(factory, tenant):
    async with factory() as db:
        for i, (name, price) in enumerate(OFFICE):
            db.add(Product(id=f"{tenant}-office{i}", tenant_id=tenant, sku=f"OFF-{i}00", name=name, category="Bureau",
                           base_price_cents=price, currency="MAD", is_active=True))
        await db.commit()
    return await Call(factory, tenant).start()


@pytest.mark.asyncio
@pytest.mark.parametrize("said,name,price", [
    ("Bonjour, quel est le prix de la chaise ergonomique Atlas ?", "Chaise ergonomique Atlas", "1890.00"),
    ("Quel est le prix de la chaise ergonomique à Tla ?", "Chaise ergonomique Atlas", "1890.00"),  # as heard on a real test call
    ("Quel est le prix du vidéoprojecteur ?", "Vidéoprojecteur Zagora", "2790.00"),  # last in the catalogue
])
async def test_the_price_of_the_named_product_only(said, name, price):
    async with env() as (f, t):
        r = await (await _office_call(f, t)).say(said)
        assert name in r["agent_response"] and price in r["agent_response"] and "hors taxes" in r["agent_response"]
        assert not any(other in r["agent_response"] for other, _ in OFFICE if other != name)
        assert list(r["verified_prices"].values()) == [float(price)]


@pytest.mark.asyncio
async def test_the_quote_is_for_the_named_product_even_at_the_end_of_the_catalogue():
    async with env() as (f, t):
        r = await (await _office_call(f, t)).say("Je voudrais un devis pour trois vidéoprojecteurs.")
        assert "3 unité(s) de Vidéoprojecteur Zagora" in r["agent_response"]


@pytest.mark.asyncio
async def test_a_general_question_still_lists_the_catalogue():
    async with env() as (f, t):
        r = await (await _office_call(f, t)).say("Quels produits avez-vous au catalogue ?")
        assert len(r["verified_prices"]) == 3


def test_web_calls_speak_amounts_like_phone_calls(monkeypatch):
    from src.backend.voice import tts_providers
    from src.backend.voice.multilingual_voice import MultilingualVoiceEngine
    said = []

    class Speech:
        def synthesize(self, text, language, **_kw):
            said.append(text)
            return tts_providers.SynthesisResult(b"\0\0" * 160, 16000, "test", "piper", "test")
    monkeypatch.setattr(tts_providers, "get_speech_service", lambda: Speech())
    MultilingualVoiceEngine.synthesize_speech("Total TTC de 9072.00 MAD.", "fr-FR")
    assert said == ["Total toutes taxes comprises de 9072 dirhams."]
