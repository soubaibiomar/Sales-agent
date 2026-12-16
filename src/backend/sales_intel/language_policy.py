"""
Context-aware conversation language policy (SSI multilingual intelligence).

Separates three things that were conflated before:
  1. language DETECTION of one utterance (noisy on short turns: "ok", "wakha", "400W")
  2. the ESTABLISHED conversation language (what the agent must answer in)
  3. speech pronunciation quality (a TTS concern, not decided here)

Rules (deterministic, no LLM, ~microseconds):
  * An explicit request ("parlez en français", "speak English", "hder m3aya b darija",
    "تكلم بالعربية") LOCKS the language until another explicit request.
  * A strong detection (Arabic script, Darija markers, >= 3 lexical markers) on the first
    turns ESTABLISHES the language; later it SWITCHES only after two consecutive strong
    turns in the new language (one code-switched sentence does not flip the conversation).
  * Weak / ambiguous turns (digits, product codes, one-word acknowledgements) never change it.
  * French-Darija code-switching in Latin script (e.g. "bghit wa7ed panneau solaire") is
    treated as Darija-Latin (`ary-Latn`), the customer's register.

The Darija/Arabizi lexicons are a rule baseline; native-speaker review is still required
before claiming Darija quality (reports keep this as PARTIAL).
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

SUPPORTED = ("fr-FR", "en-US", "ar-MA", "ary-Arab", "ary-Latn")

_EXPLICIT = [
    ("fr-FR", re.compile(r"\b(?:parlez|parle|r[ée]pondez|r[ée]ponds)(?:[- ]moi)? en fran[çc]ais\b|\ben fran[çc]ais s'il vous pla[iî]t\b|"
                         r"\bb ?l?-?fran[çc]ais\b|بالفرنسية|بالفرونسي", re.I)),
    ("en-US", re.compile(r"\b(?:speak|talk|answer|reply) (?:in )?english\b|\bin english,? please\b|\ben anglais\b|بالإنجليزية|بالنجليزية", re.I)),
    ("ary-Arab", re.compile(r"بالدارجة|هضر معايا بالدارجة", re.I)),
    ("ary-Latn", re.compile(r"\b(?:hder|hdar|tkellem|tkallam)(?: m3aya| m3ana)? b ?(?:d|l)?-?darija\b|\ben darija\b|\bin darija\b", re.I)),
    ("ar-MA", re.compile(r"بالعربية الفصحى|تكلم بالعربية|بالعربية من فضلك|\ben arabe\b|\bin arabic\b", re.I)),
]

_AR_SCRIPT = re.compile(r"[؀-ۿ]")
_DARIJA_AR = re.compile(r"ديال|بغيت|واش|كيفاش|دابا|عفاك|بزاف|مزيان|شحال|واخا|غادي|ماشي|كنقلب|خاصني|هادشي|شنو|علاش|فين|كاين|ديالي|ليا|نشري|غالي|ما بغيتش|تبارك|مرحبا بيك")
_MSA_AR = re.compile(r"أريد|هل|ماذا|لماذا|كيف|أين|متى|سعر|من فضلك|شكرا|نعم|لا أريد|ممكن|المنتج|الذي|التي|هذا|لدي|لديكم")
_ARABIZI_TOKEN = re.compile(r"\b(?=[a-z]*[2379])(?=[0-9]*[a-z])[a-z0-9]{2,}\b", re.I)
_DARIJA_LATN = re.compile(r"\b(?:dyal|dial|bghit|bghina|wach|wesh|kifach|daba|3afak|bzaf|bezzaf|ch7al|chhal|m3a|kayn|kaynin|wakha|"
                          r"safi|mezyan|mzyan|hadchi|hada|hadi|chno|achno|fin|imta|3lach|ghadi|nchri|nakhod|ma3reftch|"
                          r"machi|zwin|ghali|rkhis|flous|drahem|bach|walakin|walou|sahbi|khouya|lalla|salam|labas|"
                          r"tbarkellah|inchallah|nta|nti|ana|7na|ntouma|chi|wa7ed|jouj|tlata)\b", re.I)
_FR = re.compile(r"\b(?:je|j'|vous|nous|est|les|des|une|un|pour|avec|dans|sur|pas|c'est|qu'|quel|quelle|combien|bonjour|merci|"
                 r"oui|non|voudrais|cherche|besoin|prix|devis|produit|panneau|livraison|commande|peux|pouvez|avez|suis)\b", re.I)
_EN = re.compile(r"\b(?:i|i'm|you|we|the|is|are|for|with|what|how|much|price|need|want|looking|hello|hi|thanks|please|"
                 r"can|could|would|quote|order|delivery|yes|no|do|does|have|my|our)\b", re.I)


def detect(text: str) -> Tuple[Optional[str], str]:
    """Returns (language or None, strength 'STRONG'|'WEAK'|'NONE') for ONE utterance."""
    t = (text or "").strip()
    if not t:
        return None, "NONE"
    if _AR_SCRIPT.search(t):
        d, m = len(_DARIJA_AR.findall(t)), len(_MSA_AR.findall(t))
        ar_words = len(re.findall(r"[؀-ۿ]+", t))
        lang = "ary-Arab" if d > m or (d and d == m) else "ar-MA"
        return lang, "STRONG" if (d + m >= 1 or ar_words >= 3) else "WEAK"
    darija = len(_DARIJA_LATN.findall(t))
    arabizi = len([w for w in _ARABIZI_TOKEN.findall(t) if not re.fullmatch(r"\d+[a-z]{0,2}", w, re.I)])
    fr, en = len(_FR.findall(t)), len(_EN.findall(t))
    if darija + arabizi >= 2 or (darija + arabizi >= 1 and darija + arabizi >= max(fr, en) / 2):
        return "ary-Latn", "STRONG" if darija + arabizi >= 2 else "WEAK"
    if fr == en == 0:
        return None, "NONE"
    lang = "fr-FR" if fr >= en else "en-US"
    return lang, "STRONG" if max(fr, en) >= 3 else "WEAK"


def normalize_hint(hint: Optional[str]) -> Optional[str]:
    """Maps ASR/session hints ('fr', 'ar', 'en-GB', 'ary') onto the five supported codes."""
    if not hint:
        return None
    h = hint.strip()
    if h in SUPPORTED:
        return h
    low = h.lower()
    if low.startswith("en"):
        return "en-US"
    if low.startswith("fr"):
        return "fr-FR"
    if low in ("ary", "ary-arab"):
        return "ary-Arab"
    if low == "ary-latn":
        return "ary-Latn"
    if low.startswith("ar"):
        return "ar-MA"
    return None


def resolve(state: Dict[str, Any], utterance: str, hint: Optional[str] = None) -> Dict[str, Any]:
    """Updates state['language'] in place and returns the decision with evidence.

    state['language'] = {"established": code|None, "locked": bool, "pending": code|None,
                         "pending_count": int, "history": [...]}"""
    lang_state = state.setdefault("language", {"established": None, "locked": False, "pending": None,
                                               "pending_count": 0, "switches": 0})
    for code, rx in _EXPLICIT:
        if rx.search(utterance or ""):
            changed = lang_state["established"] != code
            lang_state.update({"established": code, "locked": True, "pending": None, "pending_count": 0})
            lang_state["switches"] += int(changed)
            return {"language": code, "reason": "EXPLICIT_REQUEST", "detected": code, "strength": "STRONG", "switched": changed}

    detected, strength = detect(utterance)
    hinted = normalize_hint(hint)
    # ASR said Arabic but text is Latin Darija, or detector undecided: trust the text first, the hint second.
    candidate = detected or hinted
    est = lang_state["established"]
    if est is None:
        chosen = candidate or "fr-FR"
        lang_state["established"] = chosen
        return {"language": chosen, "reason": "ESTABLISHED" if candidate else "DEFAULT", "detected": detected,
                "strength": strength, "switched": False}
    if lang_state["locked"] or candidate is None or candidate == est or strength != "STRONG":
        if candidate == est or strength != "STRONG":
            lang_state["pending"], lang_state["pending_count"] = None, 0
        return {"language": est, "reason": "LOCKED" if lang_state["locked"] else "KEPT", "detected": detected,
                "strength": strength, "switched": False}
    # strong evidence for a different language: early turns switch at once, later ones need confirmation
    if state.get("turn", 0) <= 1:
        lang_state.update({"established": candidate, "pending": None, "pending_count": 0})
        lang_state["switches"] += 1
        return {"language": candidate, "reason": "EARLY_SWITCH", "detected": detected, "strength": strength, "switched": True}
    if lang_state["pending"] == candidate:
        lang_state["pending_count"] += 1
    else:
        lang_state["pending"], lang_state["pending_count"] = candidate, 1
    if lang_state["pending_count"] >= 2:
        lang_state.update({"established": candidate, "pending": None, "pending_count": 0})
        lang_state["switches"] += 1
        return {"language": candidate, "reason": "CONFIRMED_SWITCH", "detected": detected, "strength": strength, "switched": True}
    return {"language": est, "reason": "SWITCH_PENDING", "detected": detected, "strength": strength, "switched": False}


LANGUAGE_NAMES = {
    "fr-FR": "French",
    "en-US": "English",
    "ar-MA": "Modern Standard Arabic (Arabic script)",
    "ary-Arab": "Moroccan Darija written in Arabic script (not Modern Standard Arabic)",
    "ary-Latn": "Moroccan Darija written in Latin letters with digits (Arabizi, e.g. 'wakha', '3afak'), French product words allowed",
}
