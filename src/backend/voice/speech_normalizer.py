"""
Language-Aware Speech Synthesis Text Normalizer (Task 06 / Phase C05).

Transforms authoritative commercial text into natural spoken phrasing for Piper TTS
WITHOUT altering numeric values or inventing commercial facts:
  - Runs STRICTLY AFTER OutputGuard / ClaimVerifier has validated the raw text.
  - French:  "1800.00 MAD" -> "1800 dirhams", "400W" -> "400 watts", "15%" -> "15 pour cent",
             "SO-778" -> "S O 778", "PANEL-400" -> "PANEL 400".
  - English: "1800.00 MAD" -> "1800 Moroccan dirhams", "400W" -> "400 watts", "15%" -> "15 percent".
  - Arabic:  "1800.00 MAD" -> "1800 درهم", "400W" -> "400 واط", "15%" -> "15 في المائة".
"""
from __future__ import annotations

import re


_AMOUNT_MAD = re.compile(r"\b(\d+(?:[\s\u00a0]\d{3})*(?:[.,]\d{1,2})?)\s*(?:MAD|DHS?|DH)\b", re.IGNORECASE)
_AMOUNT_EUR = re.compile(r"\b(\d+(?:[\s\u00a0]\d{3})*(?:[.,]\d{1,2})?)\s*(?:EUR|€)\b", re.IGNORECASE)
_SPOKEN_DECIMAL_ZERO = re.compile(r"\b(\d+(?:[\s\u00a0]\d{3})*)[.,]00(?=\s*(?:dirhams?|euros?|Moroccan dirhams?|درهم|يورو)\b)", re.IGNORECASE)
_PERCENT = re.compile(r"\b(\d+(?:[.,]\d{1,2})?)\s*%")
_WATTS = re.compile(r"\b(\d+(?:[.,]\d{1,2})?)\s*W\b")
_KILOWATTS = re.compile(r"\b(\d+(?:[.,]\d{1,2})?)\s*kW\b", re.IGNORECASE)
_MULTI_SEG_DOC_ID = re.compile(r"\b(SO|ORD|QT|INV|PO)-(\d{4,8})-([A-Z0-9]{2,12})\b", re.IGNORECASE)
_ORDER_CODE = re.compile(r"\b(SO|ORD|QT|INV|PO)-(\d+)\b", re.IGNORECASE)
_SKU_DASH = re.compile(r"\b([A-Z]{2,10})-(\d{2,6})\b")
_QTY_X = re.compile(r"\b(\d+)\s*[x×]\s+", re.IGNORECASE)
_THINK_BLOCK = re.compile(r"<think\b.*?(?:</think\s*>|$)", re.IGNORECASE | re.DOTALL)
_THINK_TAG = re.compile(r"</?think\s*>", re.IGNORECASE)
_CODE_FENCE = re.compile(r"```.*?(?:```|$)", re.DOTALL)
_MD_LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
_RAW_URL = re.compile(r"\(?\b(?:https?://|www\.)\S+\)?", re.IGNORECASE)
_LIST_PREFIX = re.compile(r"(?m)^\s*(?:#{1,6}\s+|[-*•]\s+|>\s*)")
_EMOJI = re.compile(r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F]")


def _spell_alnum_token(token: str) -> str:
    return " ".join(list(token.upper()))


def _group_digits(digits: str) -> str:
    # Pair 6-digit YYYYMM as "20 26 12" so Piper never reads it as "202 612"
    if len(digits) == 6:
        return f"{digits[0:2]} {digits[2:4]} {digits[4:6]}"
    return " ".join(list(digits))


def _clean_number(num_str: str, lang: str) -> str:
    s = num_str.replace("\u00a0", "").replace(" ", "").strip()
    # Drop trailing .00 or ,00 for clean natural currency speech while keeping exact value
    if re.fullmatch(r"\d+[.,]00", s):
        return s[:-3]
    if lang.startswith("fr"):
        return s.replace(".", " virgule ").replace(",", " virgule ")
    if lang.startswith("en"):
        return s.replace(",", ".").replace(".", " point ")
    return s


def normalize_for_speech(text: str, language: str = "fr-FR") -> str:
    """Normalizes currency, units, percentages, markup, and IDs for natural TTS pronunciation."""
    if not text:
        return text
    lang = (language or "fr-FR").lower()

    if lang.startswith("ar"):
        mad_unit, eur_unit, pct_unit, w_unit, kw_unit = "درهم", "يورو", "في المائة", "واط", "كيلوواط"
    elif lang.startswith("en"):
        mad_unit, eur_unit, pct_unit, w_unit, kw_unit = "Moroccan dirhams", "euros", "percent", "watts", "kilowatts"
    else:
        mad_unit, eur_unit, pct_unit, w_unit, kw_unit = "dirhams", "euros", "pour cent", "watts", "kilowatts"

    out = _THINK_BLOCK.sub(" ", text)
    out = _THINK_TAG.sub(" ", out)
    out = _CODE_FENCE.sub(" ", out)
    out = _MD_LINK.sub(r"\1", out)
    out = _RAW_URL.sub(" ", out)
    out = _LIST_PREFIX.sub("", out)
    out = _EMOJI.sub("", out)

    out = _AMOUNT_MAD.sub(lambda m: f"{_clean_number(m.group(1), lang)} {mad_unit}", out)
    out = _AMOUNT_EUR.sub(lambda m: f"{_clean_number(m.group(1), lang)} {eur_unit}", out)
    out = _SPOKEN_DECIMAL_ZERO.sub(lambda m: m.group(1).replace("\u00a0", "").replace(" ", ""), out)
    out = _PERCENT.sub(lambda m: f"{_clean_number(m.group(1), lang)} {pct_unit}", out)
    out = _KILOWATTS.sub(lambda m: f"{_clean_number(m.group(1), lang)} {kw_unit}", out)
    out = _WATTS.sub(lambda m: f"{_clean_number(m.group(1), lang)} {w_unit}", out)
    out = _MULTI_SEG_DOC_ID.sub(
        lambda m: f"{_spell_alnum_token(m.group(1))}, {_group_digits(m.group(2))}, {_spell_alnum_token(m.group(3))}",
        out,
    )
    out = _ORDER_CODE.sub(lambda m: f"{' '.join(m.group(1).upper())} {m.group(2)}", out)
    out = _SKU_DASH.sub(lambda m: f"{m.group(1)} {m.group(2)}", out)
    if lang.startswith("fr"):
        out = _QTY_X.sub(lambda m: f"{m.group(1)} unités de ", out)
        out = re.sub(r"\b1\s+unité\(s\)", "une unité", out, flags=re.IGNORECASE)
        out = re.sub(r"\b(\d+)\s+unité\(s\)", r"\1 unités", out, flags=re.IGNORECASE)
        out = re.sub(r"\bTTC\b", "toutes taxes comprises", out)
        out = re.sub(r"\bH\.?T\.?\b", "hors taxes", out)
    elif lang.startswith("en"):
        out = _QTY_X.sub(lambda m: f"{m.group(1)} units of ", out)
        out = re.sub(r"\b1\s+unit\(s\)", "1 unit", out, flags=re.IGNORECASE)
        out = re.sub(r"\b(\d+)\s+unit\(s\)", r"\1 units", out, flags=re.IGNORECASE)
    # Collapse markdown bold/bullets/brackets so Piper never reads symbols aloud
    out = re.sub(r"[*_`#|~<>]+", "", out)
    out = re.sub(r"\s{2,}", " ", out).strip()
    return out
