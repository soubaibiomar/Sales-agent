"""
Bounded ASR Phonetic / Fuzzy Repair & Unclear-Turn Detection for SELIA Voice.

Handles real Whisper transcription slips observed on live French / English / Arabic /
Darija calls without introducing false positives on ordinary speech:
  - Quote slips ("endurie", "en durie", "andurie", "un durie", "un dvis", "de vit")
    -> triggers targeted single-question clarification instead of generic discovery.
  - Product phonetic slips ("4 chez ergonomiques", "la chez Atlas", "haises", "à Tla",
    "buro", "stoc") -> strictly gated by active catalog presence and commercial context.
    Common French phrases ("chez vous", "chez nous", "livraison chez le client") are
    NEVER rewritten.
  - Bounded fuzzy catalog token lookup (difflib >= 0.80, len >= 5) as a last resort.
  - Garbled / noisy utterance detection to feed consecutive-unclear escalation.
"""
from __future__ import annotations

import difflib
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence


def fold_ascii(text: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFKD", text or "") if not unicodedata.combining(c)
    ).lower()


# Commercial quote slips that Whisper produces for "un devis" / "devis"
_FUZZY_QUOTE_SLIP = re.compile(
    r"\b(?:endurie|en\s+durie|andurie|un\s+durie|un\s+dvis|un\s+d['’]vie|de\s+vit|des\s+vies)\b"
    r"|\b(?:je\s+(?:veux|voudrais)|faire|demander|avoir|besoin\s+d['’]?)\s+(?:un\s+)?(?:du\s+vie|de\s+vi)\b",
    re.IGNORECASE,
)
_EXACT_QUOTE_WORD = re.compile(
    r"\b(?:devis|de\s+vie|quote|quotation|proposition\s+commerciale)\b",
    re.IGNORECASE,
)

# Stock slips strictly in commercial context
_STOCK_SLIP = re.compile(
    r"\b(en|du|au|f|f\s+l|le|mon|votre)\s+(?:stoc|stoque|stoks?|stauck)\b",
    re.IGNORECASE,
)

# Strict guard for "chez" -> "chaise" repair:
# NEVER match when followed by a pronoun/person/location or preceded by a location verb/noun.
_CHEZ_FORBIDDEN_AFTER = re.compile(
    r"^\s+(?:vous|nous|moi|toi|lui|elle|eux|elles|"
    r"le\s+client|les\s+clients|un\s+client|une\s+cliente|un\s+fournisseur|"
    r"mon|ma|mes|ton|ta|tes|son|sa|ses|notre|nos|votre|vos|leur|leurs)\b",
    re.IGNORECASE,
)
_CHEZ_FORBIDDEN_BEFORE = re.compile(
    r"\b(?:livraison|livrer|livr[ée]e?s?|venir|venez|passer|passez|aller|allez|"
    r"suis|sommes|[êe]tes|est|sont|travaille|travaillons|habite|habitons|"
    r"depuis|jusque|jusqu['’][àa]|d['’]?ici|retour|domicile|directement)\s*$",
    re.IGNORECASE,
)
_CHEZ_QTY_OR_DET_BEFORE = re.compile(
    r"\b(?P<det>\d{1,3}|un|une|la|les|des|deux|trois|quatre|cinq|six|sept|huit|neuf|dix|cette|ces)\s+$",
    re.IGNORECASE,
)
_PLURAL_DETS = {"les", "des", "deux", "trois", "quatre", "cinq", "six", "sept", "huit", "neuf", "dix", "ces"}
_CHEZ_TOKEN = re.compile(r"\bchez\b", re.IGNORECASE)
_UNAMBIGUOUS_CHAISE_SLIP = re.compile(r"\b(haises?|chaizes?|chezes?)\b", re.IGNORECASE)
_ATLAS_SLIP = re.compile(r"\b(?:[àa]\s+tla|atla|atlasse)\b", re.IGNORECASE)
_BUREAU_SLIP = re.compile(r"\b(buro|burro|bureo)\b", re.IGNORECASE)
_PROJECTOR_SLIP = re.compile(r"\b(projeuteur|videoprojeuteur|vid[ée]oprojeuteur)\b", re.IGNORECASE)

_FUZZY_STOPWORDS = {
    "bonjour", "bonsoir", "salut", "merci", "beaucoup", "voudrais", "souhaite", "souhaiterais",
    "livraison", "commande", "disponible", "disponibles", "combien", "vraiment", "possible",
    "produit", "produits", "article", "articles", "catalogue", "conseiller", "entreprise",
    "societe", "bureau", "client", "clients", "madame", "monsieur", "personne", "question",
    "please", "thanks", "hello", "available", "product", "products", "delivery", "advisor",
    "salam", "chokran", "marhaba", "moustachar", "bghit", "kayen", "chhal", "taman",
}

_GREETING_OR_REAL_SPEECH = re.compile(
    r"\b(?:bonjour|bonsoir|salut|allo|all[ôo]|hello|hi|hey|salam|labas|merci|thanks|ok|okay|oui|non|yes|no|"
    r"comment|pourquoi|quand|combien|quel|quelle|quels|quelles|est-ce|pouvez|avez|prix|tarif|stock|devis|"
    r"produit|catalogue|commande|livraison|rendez-vous|probl[èe]me|support|conseiller|humain|remise|budget|"
    r"cherche|besoin|veux|voudrais|ouvert|horaire|garantie|facture|paiement|"
    r"price|stock|quote|order|delivery|help|warranty|open|hours|advisor|human|discount|budget|need|want|"
    r"bghit|wach|ch[7h]al|taman|kifach|wakha|safi|3afak|moustachar)\b"
    r"|مرحبا|السلام|شكرا|سعر|ثمن|مخزون|منتج|عرض|مستشار|طلب|بغيت|واش|شحال|كيفاش|ضمان",
    re.IGNORECASE,
)

_PURE_NOISE_TOKENS = {
    "euh", "heu", "hmm", "hm", "mm", "mmh", "mmm", "uh", "um", "ah", "oh", "eh",
    "hein", "bah", "ben", "bof", "pff", "grrr", "brr", "zzz", "zzzt", "blabla",
    "bla", "truc", "machin", "quoi", "hum", "hmmm", "fff", "sss", "tch",
}


@dataclass
class ASRRepairResult:
    original_text: str
    repaired_text: str
    repairs: List[Dict[str, str]] = field(default_factory=list)
    needs_clarification: bool = False
    inferred_intent: Optional[str] = None


def _catalog_tokens(catalog: Sequence[Dict[str, Any]]) -> Dict[str, List[str]]:
    """Collects folded vocabulary tokens from active catalog product names."""
    by_word: Dict[str, List[str]] = {}
    for p in catalog:
        name_f = fold_ascii(p.get("name") or "")
        toks = [w for w in re.split(r"[^\w]+", name_f) if len(w) >= 4]
        for w in toks:
            by_word.setdefault(w, [])
            for other in toks:
                if other != w and other not in by_word[w]:
                    by_word[w].append(other)
    return by_word


def _repair_chez_in_context(text: str, catalog_vocab: Dict[str, List[str]]) -> tuple[str, List[Dict[str, str]]]:
    if "chaise" not in catalog_vocab and "chaises" not in catalog_vocab:
        return text, []
    chaise_modifiers = set(catalog_vocab.get("chaise", [])) | set(catalog_vocab.get("chaises", [])) | {"ergonomique", "ergonomiques", "atlas"}
    repairs: List[Dict[str, str]] = []

    def _replace(match: re.Match) -> str:
        start, end = match.start(), match.end()
        before = text[:start]
        after = text[end:]

        if _CHEZ_FORBIDDEN_AFTER.search(after):
            return match.group(0)
        if _CHEZ_FORBIDDEN_BEFORE.search(before):
            return match.group(0)

        det_match = _CHEZ_QTY_OR_DET_BEFORE.search(before)
        after_word_m = re.match(r"^\s+([a-zA-Z\u00C0-\u017F0-9]+)", after)
        after_word = fold_ascii(after_word_m.group(1)) if after_word_m else ""
        has_modifier_after = bool(after_word and (after_word in chaise_modifiers or after_word.rstrip("s") in chaise_modifiers))

        if not det_match and not has_modifier_after:
            return match.group(0)

        # Determine singular vs plural naturally
        plural = False
        if det_match:
            det = fold_ascii(det_match.group("det"))
            if det.isdigit():
                plural = int(det) > 1
            elif det in _PLURAL_DETS:
                plural = True
        elif after_word.endswith("s"):
            plural = True

        replacement = "chaises" if plural else "chaise"
        repairs.append({"from": match.group(0), "to": replacement, "rule": "context_chez_to_chaise"})
        return replacement

    repaired = _CHEZ_TOKEN.sub(_replace, text)
    return repaired, repairs


def repair_asr_utterance(text: str, catalog: Sequence[Dict[str, Any]] = ()) -> ASRRepairResult:
    """
    Applies strictly bounded phonetic repairs for commercial triggers & catalog products.
    Returns an ASRRepairResult with `needs_clarification=True` when a fuzzy commercial
    trigger (like Whisper's "endurie" for "un devis") should be confirmed via a single
    targeted clarifying question rather than silently mutating or dropping to discovery.
    """
    original = text or ""
    if not original.strip():
        return ASRRepairResult(original_text=original, repaired_text=original)

    repaired = original
    repairs: List[Dict[str, str]] = []
    needs_clarification = False
    inferred_intent: Optional[str] = None
    vocab = _catalog_tokens(catalog)

    # 1. Commercial quote phonetic slip ("endurie" / "en durie" / "andurie" / "un dvis" ...)
    if not _EXACT_QUOTE_WORD.search(repaired) and _FUZZY_QUOTE_SLIP.search(repaired):
        m = _FUZZY_QUOTE_SLIP.search(repaired)
        if m:
            repairs.append({"from": m.group(0), "to": "un devis", "rule": "fuzzy_quote_slip"})
            repaired = _FUZZY_QUOTE_SLIP.sub("un devis", repaired, count=1)
            needs_clarification = True
            inferred_intent = "QUOTE"

    # 2. Stock phonetic slip in commercial context ("en stoc", "f stoque")
    if _STOCK_SLIP.search(repaired):
        def _rep_stock(m: re.Match) -> str:
            repairs.append({"from": m.group(0), "to": f"{m.group(1)} stock", "rule": "stock_slip"})
            return f"{m.group(1)} stock"
        repaired = _STOCK_SLIP.sub(_rep_stock, repaired)

    # 3. Context-gated "chez" -> "chaise" (never touches "chez vous", "chez nous", "livraison chez le client")
    repaired, chez_repairs = _repair_chez_in_context(repaired, vocab)
    repairs.extend(chez_repairs)

    # 4. Unambiguous clipped/slipped product tokens grounded in the active catalog
    if ("chaise" in vocab or "chaises" in vocab) and _UNAMBIGUOUS_CHAISE_SLIP.search(repaired):
        def _rep_haise(m: re.Match) -> str:
            tok = m.group(1)
            to = "chaises" if tok.lower().endswith("s") else "chaise"
            repairs.append({"from": tok, "to": to, "rule": "clipped_chaise_slip"})
            return to
        repaired = _UNAMBIGUOUS_CHAISE_SLIP.sub(_rep_haise, repaired)

    if "atlas" in vocab and _ATLAS_SLIP.search(repaired):
        def _rep_atlas(m: re.Match) -> str:
            repairs.append({"from": m.group(0), "to": "Atlas", "rule": "atlas_slip"})
            return "Atlas"
        repaired = _ATLAS_SLIP.sub(_rep_atlas, repaired)

    if "bureau" in vocab and _BUREAU_SLIP.search(repaired):
        def _rep_bureau(m: re.Match) -> str:
            repairs.append({"from": m.group(0), "to": "bureau", "rule": "bureau_slip"})
            return "bureau"
        repaired = _BUREAU_SLIP.sub(_rep_bureau, repaired)

    if any("projecteur" in k for k in vocab) and _PROJECTOR_SLIP.search(repaired):
        def _rep_proj(m: re.Match) -> str:
            repairs.append({"from": m.group(0), "to": "vidéoprojecteur", "rule": "projector_slip"})
            return "vidéoprojecteur"
        repaired = _PROJECTOR_SLIP.sub(_rep_proj, repaired)

    return ASRRepairResult(
        original_text=original,
        repaired_text=repaired,
        repairs=repairs,
        needs_clarification=needs_clarification,
        inferred_intent=inferred_intent,
    )


def fuzzy_match_catalog_products(text: str, catalog: Sequence[Dict[str, Any]], *, cutoff: float = 0.80) -> List[Dict[str, Any]]:
    """
    Bounded fuzzy product lookup used ONLY when exact/accent-folded matching finds 0 products.
    Requires folded token length >= 5 and SequenceMatcher ratio >= 0.80 to prevent false matches.
    """
    folded = fold_ascii(text)
    utter_tokens = [
        tok for tok in re.findall(r"[a-z0-9]{5,}", folded)
        if tok not in _FUZZY_STOPWORDS and tok.rstrip("sx") not in _FUZZY_STOPWORDS
    ]
    if not utter_tokens or not catalog:
        return []

    scored: List[tuple[float, Dict[str, Any]]] = []
    for p in catalog:
        prod_tokens = [
            w for w in re.split(r"[^\w]+", fold_ascii(p.get("name") or ""))
            if len(w) >= 5 and w not in _FUZZY_STOPWORDS
        ]
        if not prod_tokens:
            continue
        best_tok_score = 0.0
        for ut in utter_tokens:
            ut_stem = ut.rstrip("sx")
            for pt in prod_tokens:
                pt_stem = pt.rstrip("sx")
                ratio = max(
                    difflib.SequenceMatcher(None, ut, pt).ratio(),
                    difflib.SequenceMatcher(None, ut_stem, pt_stem).ratio(),
                )
                if ratio >= cutoff and ratio > best_tok_score:
                    best_tok_score = ratio
        if best_tok_score >= cutoff:
            scored.append((best_tok_score, p))

    if not scored:
        return []
    top = max(s for s, _ in scored)
    return [p for s, p in scored if abs(s - top) < 0.02]


def is_garbled_or_unclear(text: str) -> bool:
    """
    Returns True when an utterance carries no intelligible commercial/conversational signal
    (e.g., ASR noise fragments, mumbled filler, or garbled 1-3 non-words).
    Never flags normal greetings, real questions, or polite sales statements.
    """
    raw = (text or "").strip()
    if not raw:
        return True
    if _GREETING_OR_REAL_SPEECH.search(raw):
        return False
    tokens = re.findall(r"[a-zA-Z\u00C0-\u017F\u0600-\u06FF0-9]+", raw)
    if not tokens:
        return True
    folded = [fold_ascii(t) for t in tokens]
    # All tokens are noise/filler words ("euh hmm", "hein quoi", "blabla")
    if all(t in _PURE_NOISE_TOKENS or len(t) <= 2 for t in folded):
        return True
    # Single very short unintelligible fragment without digits or vowels (e.g., "kzz", "plf")
    if len(folded) <= 2 and all(
        not re.search(r"[aeiouy\u0600-\u06FF]", t) or re.search(r"(.)\1\1", t)
        for t in folded
    ):
        return True
    return False
