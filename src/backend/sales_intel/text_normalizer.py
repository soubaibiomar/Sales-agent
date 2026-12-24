"""
Deterministic text normalization for multilingual intent matching (Arabic, Darija, Arabizi, French).

One canonical form for matching only, never for display or storage:
  * Arabic: tashkeel, tatweel, hamza carriers (أ إ آ ؤ ئ), ى -> ي, ة -> ه, ڭ/گ -> ك, Arabic-Indic digits.
  * Arabizi: 2/3/5/7/9 used as letters inside a word -> (dropped)/a/kh/h/q, sh -> ch, ou -> u, so
    "3lach", "3lash" and "alach" are one word. Numbers and units ("0101", "400W", "30j") are kept.
  * Latin: lower case, no accents, doubled letters collapsed ("bezzaf" = "bezaf").
  * Punctuation and politeness/filler words removed.
"""
from __future__ import annotations

import re
import unicodedata

MAX_CHARS = 1000  # a 30 s spoken command is far below this; bounds the work on typed input

_CHARS = str.maketrans({
    "ى": "ي", "ة": "ه", "ٱ": "ا", "ء": None, "ـ": None,
    "ڭ": "ك", "گ": "ك", "ݣ": "ك", "ک": "ك", "ی": "ي", "پ": "ب", "ڤ": "ف",
    **{chr(base + i): str(i) for base in (0x0660, 0x06F0) for i in range(10)},
    **{c: None for c in "\u200b\u200c\u200d\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\ufeff"},
})
_NON_WORD = re.compile(r"[\W_]+")
_MIXED = re.compile(r"\b(?=[0-9]*[a-z])(?=[a-z]*[0-9])[a-z0-9]+\b")
_UNIT = re.compile(r"\d+(?:w|kw|kwh|kva|v|hz|h|j|m|mn|min|k|x|kg|g|mad|dh|km|cm|mm|mo|go|gb|tb|er|e|eme|nd|rd|st|th|am|pm)")
_LETTER_PAIR = re.compile(r"[a-z]+[23579]{2}[a-z]+\d?|[a-z]{4,}[23579]{2}")
_ARABIZI = str.maketrans({"2": "", "3": "a", "5": "kh", "7": "h", "9": "q"})
_LATIN_RUN = re.compile(r"([a-z])\1+")
_ARABIC_RUN = re.compile(r"([\u0621-\u064a])\1{2,}|(ا)ا+")
_FILLERS = re.compile(r"\b(?:عافاك|عفاك|من فضلك|لو سمحت|المرجو|السلام عليكم|سلام|يعني|اه|afak|afakum|salam|svp|stp|euh|"
                      r"s il (?:vus|te) plait|please)\b")


def _fold_token(m: re.Match) -> str:
    w = m.group(0)
    # Digits in a row are a number or a product code, unless they are a letter pair inside a word (kanetwe93o).
    if _UNIT.fullmatch(w) or (re.search(r"\d\d", w) and not _LETTER_PAIR.fullmatch(w)):
        return w
    return w.translate(_ARABIZI)


def normalize(text: str) -> str:
    """Canonical matching form of `text` (idempotent on its own output)."""
    t = unicodedata.normalize("NFKD", (text or "")[:MAX_CHARS])
    t = "".join(c for c in t if unicodedata.category(c) != "Mn").lower().translate(_CHARS)
    t = _NON_WORD.sub(" ", t)
    t = _MIXED.sub(_fold_token, t).replace("sh", "ch").replace("ou", "u")
    t = _LATIN_RUN.sub(r"\1", t)
    t = _ARABIC_RUN.sub(lambda m: m.group(1) or m.group(2), t)
    return " ".join(_FILLERS.sub(" ", t).split())
