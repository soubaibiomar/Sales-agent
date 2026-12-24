"""
C16 / SSI-08: deterministic intent matching in English, French, Arabic, Darija (Arabic script) and Arabizi.

This is the TEXT matcher. End-to-end spoken accuracy (ASR + matcher) is measured separately by
scripts/c16/spoken_ssi08_matrix.py, and no phrase here comes from a native-speaker recording.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from src.backend.sales_intel import sales_analytics as SA
from src.backend.sales_intel.text_normalizer import MAX_CHARS, normalize
from tests.sales_intel import ssi08_corpus as C
from tests.sales_intel.test_ssi_agent_scenarios import env
from tests.sales_intel.test_ssi_copilot_coaching import ask

PROBES = {n: json.loads((Path(__file__).parent / f"ssi08_probe{n}.json").read_text(encoding="utf-8")) for n in (1, 2, 3)}


@pytest.mark.parametrize("source,lang,intent,text", list(C.labelled()))
def test_intent_matrix(source, lang, intent, text):
    assert SA.classify(text) == intent


def test_matrix_covers_every_intent_in_every_variety():
    seen = {(intent, lang) for _, lang, intent, _ in C.labelled()}
    assert seen == {(name, lang) for name, _ in SA.INTENTS for lang in C.LANGS} and len(seen) == 55


@pytest.mark.parametrize("row", [r for r in C.c14_rows() if r["language"] != "ary-Latn"],
                         ids=lambda r: f"{r['language']}-{r['expected_intent']}")
def test_c14_whisper_transcripts_now_route(row):
    """What Whisper really heard in C14. Arabizi is left out: it was read by a French voice, so its
    transcripts are not Darija."""
    assert SA.classify(row["transcript"]) == row["expected_intent"]


@pytest.mark.parametrize("heard,intent", [
    ("Quelle devia tente une décision du client ?", "QUOTES_AWAITING"),        # "Quels devis attendent ..."
    ("Pourquoi vous nous perdez des affaires ce mois-ci ?", "LOST_REASONS"),   # "Pourquoi avons-nous perdu ..."
])
def test_the_two_french_asr_misses_of_c14(heard, intent):
    assert heard in {r["transcript"] for r in C.c14_rows() if not r["intent_match"]}
    assert SA.classify(heard) == intent


@pytest.mark.parametrize("intent,text", C.CODE_SWITCHED)
def test_code_switched_french_darija(intent, text):
    assert SA.classify(text) == intent


@pytest.mark.parametrize("intent,text", C.COLLISIONS)
def test_intents_sharing_words_do_not_collide(intent, text):
    assert SA.classify(text) == intent


@pytest.mark.parametrize("text", C.NEGATIVE + [t for p in PROBES.values() for t in p["negative"]])
def test_other_questions_orders_and_small_talk_are_not_captured(text):
    assert SA.classify(text) is None


@pytest.mark.parametrize("n,floor", [(1, 97), (2, 65), (3, 40)])
def test_probe_sets_do_not_regress_and_never_pick_a_wrong_intent(n, floor):
    """Probe 3 was never tuned against, so its floor is low on purpose: see the C16 evidence."""
    rows = [(intent, t) for intent, by in PROBES[n]["positive"].items() for ts in by.values() for t in ts]
    got = [(intent, SA.classify(t), t) for intent, t in rows]
    assert [g for g in got if g[1] not in (None, g[0])] == []
    assert sum(g[0] == g[1] for g in got) >= floor


@pytest.mark.parametrize("raw,expected", [
    ("أَلإِعْتِرَاضَات", "الاعتراضات"), ("إجراء", "اجرا"), ("مـــؤهَّل", "موهل"), ("الخطوة", "الخطوه"), ("على", "علي"),
    ("بزااااف", "بزاف"), ("٢٠٢٦", "2026"), ("اللي", "اللي"),
    ("3lach", "alach"), ("3lash", "alach"), ("ch7al", "chal"), ("chhal", "chal"), ("m9ar9eb", "mqarqeb"), ("5dma", "khdma"),
    ("kanetwe93o", "kanetweqao"), ("bezzzzaf", "bezaf"), ("chkoun", "chkun"),
    ("S'améliorer, DÉJÀ !", "s ameliorer deja"), ("عافاك عطيني", "عطيني"), ("3afak 3tini", "atini"),
    # numbers, units and product codes are not Arabizi
    ("400W 220V 30j", "400w 220v 30j"), ("RTX4060 0101", "rtx4060 0101"), ("", ""), (None, ""),
])
def test_normalizer(raw, expected):
    assert normalize(raw) == expected


def test_normalizer_is_idempotent():
    for *_, t in C.labelled():
        assert normalize(normalize(t)) == normalize(t)


def test_matching_is_sub_millisecond_and_bounded():
    texts = [t for *_, t in C.labelled()] + C.NEGATIVE
    for t in texts:
        SA.classify(t)  # warm up
    per_text = []
    for t in texts:
        best = min(_timed(t) for _ in range(5))  # best of 5: measures the matcher, not a busy host
        per_text.append(best)
    assert max(per_text) < 0.001, f"slowest utterance {max(per_text) * 1e6:.0f} us"
    # typed input has no length limit: repeated trigger words must not make the regexes explode
    for word in ("pourquoi perd ", "combien va ", "devis ", "3lach ", "شنو ", "dir "):
        assert _timed(word * 5000) < 0.5
    assert len(normalize("x y " * 5000)) <= MAX_CHARS


def _timed(text: str) -> float:
    t0 = time.perf_counter()
    SA.classify(text)
    return time.perf_counter() - t0


@pytest.mark.asyncio
async def test_copilot_routes_darija_and_leaves_other_domains_alone():
    async with env() as (f, t):
        for text, intent in (("شنو هوما الدوفي اللي كيتسناو القرار ديال الكليان؟", "QUOTES_AWAITING"),
                             ("3lach khserna les affaires had chher?", "LOST_REASONS"),
                             ("ما هي الفرص المعرضة للخطر؟", "ATTENTION")):
            res = await ask(f, t, text)
            assert res["sales_intelligence"]["intent"] == intent and res["requires_confirmation"] is False
        stock = await ask(f, t, "chhal 3ndna f stock")
        assert "sales_intelligence" not in stock and stock["insight_text"].startswith("Alerte inventaire")
        # a Darija order is never answered as analytics, and nothing is executed or prepared
        order = await ask(f, t, "لغي الدوفي ديال هاد الكليان اللي كيتسنا القرار")
        assert "sales_intelligence" not in order and order["action_preview"] is None
        # the French high-risk guard still runs first, also in a mixed sentence
        mixed = await ask(f, t, "dir remise 40% l les prospects skhounin ktar")
        assert mixed["requires_confirmation"] is True and "sales_intelligence" not in mixed
