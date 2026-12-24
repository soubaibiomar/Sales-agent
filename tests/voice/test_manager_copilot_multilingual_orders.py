"""
Manager voice guard: high-risk orders spoken in Arabic, Darija (Arabic script), Arabizi and English get the same
preview + step-up MFA path as in French, and are never executed by voice (Invariant 6, SAI-02).

This tests the text matcher. Recognition of real spoken Darija (ASR) is not covered here.
"""
import time

import pytest
from sqlalchemy import func, select

from src.backend.models.entities import ManagerActionPreview, SalesOrder
from src.backend.sales_intel.intent_patterns import ORDERS as RULES, is_order, order_action
from src.backend.sales_intel.text_normalizer import normalize
from src.backend.voice.manager_copilot import ManagerVoiceCopilot
from src.backend.voice.security import VoiceSecurityError
from tests.voice.manager_order_corpus import NOT_ORDERS, ORDERS
from tests.voice.test_manager_copilot_and_mfa import get_test_voice_env

LANGS = ("ar-MA", "ary-Arab", "ary-Latn", "en-US")
LABELLED = [(action, lang, text) for action, by in ORDERS.items() for lang, texts in by.items() for text in texts]


@pytest.mark.parametrize("action,lang,text", LABELLED)
def test_order_maps_to_its_action_type(action, lang, text):
    assert order_action(normalize(text)) == action


def test_every_action_type_is_covered_in_every_variety():
    assert {(a, lang) for a, lang, _ in LABELLED} == {(r.action, lang) for r in RULES if r.action for lang in LANGS}
    assert len(ORDERS) == 5


@pytest.mark.parametrize("text", NOT_ORDERS)
def test_questions_reports_and_refusals_are_not_orders(text):
    assert order_action(normalize(text)) is None


@pytest.mark.parametrize("text", [
    "Quels sont les devis en attente d'approbation ?", "Donne-moi le chiffre d'affaires et les ventes", "Valide le devis",
    "Combien de commandes restent à expédier et livrer ?", "Le client a annulé son rendez-vous", "Quel est le prix du bon produit ?",
    "Pourquoi le client annule sa commande ?", "Supprime les devis périmés", "Approuve le bon de commande", "Il faut réduire le prix", "Retourne à l'accueil",
])
def test_french_never_reaches_the_new_patterns(text):
    """French behaviour is unchanged: only the original substring guard applies to it."""
    assert order_action(normalize(text)) is None


def test_analytics_matcher_still_recognizes_orders():
    assert is_order(normalize("لغي الطلب")) and is_order(normalize("wajed lia devis")) and is_order(normalize("رجع الفلوس للكليان"))
    assert not is_order(normalize("شحال بعنا اليوم؟"))


def test_repeated_trigger_words_stay_fast():
    for word in ("dir ", "لغي ", "رجع ", "الطلب لغي ", "dir takhfid liste ", "waf9 3la ", "wach momkin tlghi ", "cancel ", "give 20 of ", "and return ", "cancel the "):
        t0 = time.perf_counter()
        order_action(normalize(word * 5000))
        assert time.perf_counter() - t0 < 0.5


@pytest.mark.asyncio
async def test_orders_get_a_preview_that_needs_mfa_and_questions_do_not():
    async with get_test_voice_env() as session:
        copilot = ManagerVoiceCopilot(session, "t_ml", "u_ml")
        previews = 0
        for action, by in ORDERS.items():
            for lang in LANGS:
                text = by[lang][0]
                res = await copilot.process_manager_command(text, language=lang)
                previews += 1
                assert res["requires_confirmation"] is True and "sales_intelligence" not in res, text
                preview = res["action_preview"]
                assert (preview["action_type"], preview["risk_level"], preview["requires_step_up_mfa"]) == (action, "HIGH", True), text
                assert preview["parameters"]["raw_command"] == text
                with pytest.raises(VoiceSecurityError, match="Step-Up TOTP code required"):
                    await copilot.action_guard.consume_action(preview["action_token"], tenant_id="t_ml", user_id="u_ml", step_up_verified=False)

        for text in ("شحال من طلب تلغى هاد الشهر؟", "علاش الكليان لغى الطلب؟", "كيفاش نرجع الفلوس للكليان؟", "ch7al mn takhfid 3tina had chher",
                     "chkoun wafe9 3la lbon de commande", "شكون مسح الليدات؟",
                     "How many orders were cancelled this month?", "Can we cancel the order after payment?"):
            res = await copilot.process_manager_command(text)
            assert res["requires_confirmation"] is False and res["action_preview"] is None, text
        assert (await session.execute(select(func.count(ManagerActionPreview.id)))).scalar() == previews == 20


@pytest.mark.asyncio
@pytest.mark.parametrize("text", ["لغي الطلب SO-2026-0012", "أريد إلغاء الطلب SO-2026-0012", "lghi lcommande SO-2026-0012",
                                  "Cancel order SO-2026-0012"])
async def test_a_spoken_cancellation_never_touches_the_order(text):
    async with get_test_voice_env() as session:
        session.add(SalesOrder(id="so_ml", tenant_id="t_ml", order_number="SO-2026-0012", status="PAID", currency="MAD", subtotal_cents=100,
                               tax_total_cents=20, grand_total_cents=120, terms_hash="h"))
        await session.flush()
        res = await ManagerVoiceCopilot(session, "t_ml", "u_ml").process_manager_command(text)
        assert res["action_preview"]["action_type"] == "CANCEL_ORDER"
        assert res["action_preview"]["parameters"]["target_ref"] == "SO-2026-0012"  # typed target for the confirmed executor
        order = (await session.execute(select(SalesOrder).where(SalesOrder.id == "so_ml").execution_options(populate_existing=True))).scalar_one()
        assert order.status == "PAID"
