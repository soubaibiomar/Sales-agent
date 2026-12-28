"""
SSI-02 - Dialogue State Tracking (deterministic, no LLM on the critical voice path).

Schema-bound slots. Every slot is one of:
  EXPLICIT  - the customer said it (evidence = redacted excerpt + turn index)
  INFERRED  - derived from explicit evidence by a documented rule (evidence kept)
  UNKNOWN   - nothing said; never filled with a guess and never scored as negative

Corrections ("en fait", "actually", "non, plutôt", "pardon", "walakin", "بالأحرى") replace a
slot value and keep the old value in history; a new conflicting value without a correction
marker also replaces it but is flagged as a contradiction for review.

Bounded: <= 3 evidence items per slot, <= 8 items per list, excerpts <= 120 chars, only
PII-redacted text is stored. State is plain JSON (persisted in VoiceSession.metadata_json).
Extraction covers French, English, Arabic, Darija (Arabic script) and Arabizi lexicons; it is a
rule-based baseline whose recall is measured by the SSI-09 benchmark, not assumed.
"""
from __future__ import annotations

import re
import time
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

STATE_VERSION = 1
MAX_EVIDENCE = 3
MAX_LIST = 8
MAX_EXCERPT = 120
HISTORY_MAX = 6  # bounded recent turns (redacted) for conversational continuity

EXPLICIT, INFERRED, UNKNOWN = "EXPLICIT", "INFERRED", "UNKNOWN"

STAGES = ("GREETING", "DISCOVERY", "PRESENTATION", "OBJECTION_HANDLING", "NEGOTIATION",
          "CLOSING", "FOLLOW_UP", "HANDOFF", "ENDED")

SCALAR_SLOTS = ("customer_objective", "purchasing_intent", "budget", "timeline", "decision_authority",
                "decision_process", "contact_permission", "contact_preference", "agreed_next_action", "segment")
LIST_SLOTS = ("needs", "product_interests", "objections", "resolved_concerns", "recommendations",
              "rejected_recommendations", "purchasing_signals")


def _rx(*alts: str) -> re.Pattern:
    return re.compile("|".join(alts), re.IGNORECASE)


# ---------------------------------------------------------------- multilingual lexicons
CORRECTION = _rx(r"\ben fait\b", r"\bactually\b", r"\bnon,? plut[oô]t\b", r"\bpardon\b", r"\bje corrige\b",
                 r"\bcorrection\b", r"\bje voulais dire\b", r"\bi mean\b", r"\bwalakin\b", r"\bla2\b,? ?b", r"بالأحرى", r"لا بل", r"ماشي",
                  r"\bi meant\b", r"\bsorry,? i\b", r"\bla smeh li(?:a|ya)\b", r"سمح ليا", r"\bje me suis tromp[ée]")
BUY = _rx(r"\bje (?:veux|voudrais) (?:l'?)?(?:acheter|commander|prendre)\b", r"\bje (?:le|la|les) prends\b", r"\bje prends\b",
          r"\bon y va\b", r"\bje confirme la commande\b", r"\bi(?:'ll| will) take\b", r"\bi want to (?:buy|order)\b",
          r"\blet'?s do it\b", r"\bbghit nchri\b", r"\bghadi nchri\b", r"\bnakhod\b", r"بغيت نشري", r"غادي ناخد", r"أريد شراء", r"سأشتري",
           r"\bj\'en prends\b", r"\bje vais (?:en )?prendre\b", r"\bsafi\b[^.?!]{0,25}\b(?:nakhod|je (?:le |la )?prends|je confirme)\b", r"سآخذ", r"سنأخذ")
INTEREST = _rx(r"\bint[ée]ress[ée]e?s?\b", r"\binterested\b", r"\bça m'int[ée]resse\b", r"\bkayn chi\b", r"\bkay3jbni\b",
               r"مهتم", r"كيعجبني")
HESITATION = _rx(r"\bje (?:ne )?sais pas\b", r"\bj'?h[ée]site\b", r"\bje dois r[ée]fl[ée]chir\b", r"\bje vais r[ée]fl[ée]chir\b",
                 r"\bnot sure\b", r"\bi'?m not sure\b", r"\bi need to think\b", r"\bundecided\b", r"\bma3reftch\b",
                 r"\bje vais voir\b", r"\bon verra\b", r"\bpeut-[êe]tre\b", r"\bje ne suis pas s[ûu]r", r"\blet me think\b",
                 r"\bmaybe\b", r"\bnchouf\b", r"\bghadi nfekker\b", r"\bmam9tane3ch\b", r"نشوف", r"نفكر",
                 r"\bmazal ma\b", r"ما عرفتش", r"مازال ما", r"لست متأكد")
REJECTION = _rx(r"\bpas int[ée]ress[ée]e?\b", r"\bnot interested\b", r"\bno thanks?,? not\b", r"\bça ne m'int[ée]resse pas\b",
                r"\bje ne veux pas\b", r"\bma bghitch\b", r"\bmabghitch\b", r"ما بغيتش", r"لست مهتم", r"لا أريد",
                r"\bça ne m'int[ée]resse plus\b", r"\bno,? thank you\b", r"\bnon merci\b", r"\blaissez tomber\b",
                r"\bmakayhemmnich\b", r"ما كيهمنيش",
                 r"\bma mhtamch\b", r"\bmamhtamch\b", r"ما مهتمش", r"لست مهتما")
OPT_OUT = _rx(r"\bne m'appelez plus\b", r"\bne plus m'appeler\b", r"\bretirez mon num[ée]ro\b", r"\bstop calling\b",
              r"\bdon'?t call me\b", r"\bdo not call\b", r"\bunsubscribe\b", r"\bd[ée]sinscri", r"\bma t3awdoch t3ytou\b",
              r"ما تعاودوش تعيطو", r"لا تتصلوا",
               r"\bne (?:me )?(?:re)?contactez plus\b", r"\bmatb9awch t3ayt", r"\bmat3aytou?ch\b", r"ما تبقاوش تعيطو", r"متعيطوش", r"\bmse7o? (?:nemra|ra9m)", r"مسحو النمرة", r"لا تتصل",
               r"\bne (?:me )?(?:r?appelez|rappelle[sz]?) (?:plus|jamais)\b", r"\bdon'?t (?:ever )?call (?:me )?(?:again|anymore)\b",
               r"\bnever call me\b")
CONSENT = _rx(r"\bvous pouvez me rappeler\b", r"\brappelez[- ]moi\b", r"\bcall me back\b", r"\byou can call me\b",
              r"\b3iyet liya\b", r"عيط ليا", r"اتصل بي")
PRICE_OBJ = _rx(r"\btrop cher\b", r"\bc'est cher\b", r"\bhors de (?:mon )?budget\b", r"\btoo expensive\b", r"\bexpensive\b",
                r"\btoo much\b", r"\bghali\b", r"غالي", r"باهظ", r"\bau[- ]dessus de (?:mes|nos) moyens\b",
                r"\bpas dans (?:mon|notre) budget\b", r"\bout of (?:my|our) budget\b", r"\bcan'?t afford\b",
                r"\bun peu (?:cher|sal[ée])\b", r"\bc'est beaucoup\b", r"\bma3andich had taman\b", r"\bbzaf 3lia\b", r"بزاف عليا",
                 r"\b(?:more than|beyond what) i can afford\b", r"\bi can(?:\'t|not) afford\b",
                 r"السعر مرتفع", r"الثمن مرتفع", r"مرتفع جدا", r"غالية", r"الثمن غالي")
TIMING_OBJ = _rx(r"\bpas maintenant\b", r"\bpas le moment\b", r"\bnot now\b", r"\bmachi daba\b", r"ماشي دابا",
                 r"ليس الآن", r"ليس الان", r"ربما لاحقا", r"فيما بعد", r"\bplus tard\b", r"\bmaybe later\b", r"\bmn ba3d\b", r"من بعد")
TRUST_OBJ = _rx(r"\bpas confiance\b", r"\bgarantie\b", r"\bwarranty\b", r"\bfiable\b", r"\breliable\b", r"ضمان")
COMPETITOR_OBJ = _rx(r"\bmoins cher ailleurs\b", r"\bconcurrent\b", r"\bcheaper elsewhere\b", r"\bcompetitor\b",
                      r"\bbetter deal\b", r"\bcheaper\b", r"\bmoins cher\b", r"\brkhes\b", r"أرخص", r"ارخص", r"منافس")
AUTHORITY_OBJ = _rx(r"\bje dois (?:demander|voir) (?:à|avec) (?:mon|ma)\b", r"\bneed to (?:check|ask) (?:with )?my\b",
                    r"\bmon (?:patron|directeur|associ[ée]|mari|chef)\b", r"\bmy (?:boss|manager|partner)\b", r"خاصني نشاور",
                    r"\bma (?:femme|[ée]pouse)\b", r"\bmy (?:wife|husband)\b", r"\bj'en parle (?:à|avec)\b",
                    r"\bkhassni nchawer\b", r"\bm3a mrati\b",
                     r"نشاور", r"نستشير", r"أستشير", r"استشير", r"\bnchawer\b")
ACCEPT = _rx(r"\bça me va\b", r"\bd'accord\b", r"\bparfait\b", r"\bok(?:ay)?\b", r"\bthat works\b", r"\bsounds good\b",
             r"\bmezyan\b", r"\bwakha\b", r"مزيان", r"واخا", r"موافق")
DISCOUNT = _rx(r"\bremise\b", r"\br[ée]duction\b", r"\brabais\b", r"\bdiscount\b", r"\bpromo(?:tion)?\b", r"\bmeilleur prix\b",
               r"\bbetter price\b", r"\bnaqes\b", r"\bta5fid\b", r"تخفيض", r"نقص ليا", r"خصم",
               r"\bgeste (?:commercial|sur le prix)\b", r"\bfaire un effort\b", r"\bknock (?:something )?off\b")
NEED = re.compile(r"(?:j'ai besoin d[e'u]?|je cherche|nous cherchons|on cherche|il me faut|i need|we need|i'?m looking for|"
                  r"looking for|kan9leb 3la|bghit|كنقلب على|بغيت|أحتاج|نحتاج)\s+(?P<what>[^.,;!?]{3,60})", re.IGNORECASE)
WANT = re.compile(r"(?:\bje veux\b|\bje voudrais\b|\bj'aimerais\b|\bi want\b|\bi'?d like\b|\bi would like\b|\bأريد\b|\bنبغي\b)\s+"
                  r"(?P<what>[^.,;!?]{3,60})", re.IGNORECASE)
OBJECTIVE = re.compile(r"(?:pour|for|bach|باش|من أجل)\s+(?P<why>[^.,;!?]{4,60})", re.IGNORECASE)
BUDGET = re.compile(r"(?:budget|max(?:imum)?|pas plus de|no more than|up to|jusqu'?à|f had|ميزانية|ميزانيتي|can spend|could spend|spend)\D{0,20}?"
                    r"(?P<amt>\d[\d\s.,]{1,12})\s*(?P<k>k\b|mille)?\s*(?:dh|dhs|mad|dirhams?|درهم)?", re.IGNORECASE)
# "I have / 3andi 1500 dh": a budget only when a currency is spoken (avoids "j'ai 3 enfants")
BUDGET_HAVE = re.compile(r"(?:\b3andi\b|عندي|\bj'ai\b|\bi have\b|\bi'?ve got\b)\D{0,15}?(?P<amt>\d[\d\s.,]{1,12})\s*(?P<k>k\b|mille)?\s*"
                         r"(?:dh|dhs|mad|dirhams?|درهم)\b", re.IGNORECASE)
AMOUNT_ANY = re.compile(r"(?P<amt>\d[\d\s.,]{0,12})\s*(?P<k>k\b|mille)?", re.IGNORECASE)
AMOUNT_CCY = re.compile(r"(?P<amt>\d[\d\s.,]{1,12})\s*(?P<k>k\b|mille)?\s*(?:dh|dhs|mad|dirhams?|درهم)", re.IGNORECASE)
TIMELINE = [
    ("IMMEDIATE", _rx(r"\baujourd'?hui\b", r"\bimm[ée]diatement\b", r"\burgent\b", r"\basap\b", r"\btoday\b", r"\bright now\b",
                      r"\bdaba\b", r"\blyoum\b", r"دابا", r"اليوم", r"عاجل")),
    ("SHORT", _rx(r"\bcette semaine\b", r"\bdemain\b", r"\bthis week\b", r"\btomorrow\b", r"\bghedda\b", r"\bhad simana\b", r"غدا", r"هاد السيمانة")),
    ("MEDIUM", _rx(r"\bce mois\b", r"\ble mois prochain\b", r"\bthis month\b", r"\bnext month\b", r"\bdans (?:deux|2|trois|3) semaines\b",
                   r"الشهر الجاي")),
    ("LONG", _rx(r"\bpas press[ée]\b", r"\bno rush\b", r"\bl'ann[ée]e prochaine\b", r"\bnext year\b", r"\bdans quelques mois\b",
                 r"\bin a few months\b", r"العام الجاي")),
]
AUTH_YES = _rx(r"\bc'est moi qui d[ée]cide\b", r"\bje d[ée]cide\b", r"\bje suis (?:le|la) (?:g[ée]rant|directeur|directrice|d[ée]cideur)\b",
               r"\bi(?:'m| am) the decision maker\b", r"\bi decide\b", r"\bana li kan9arrar\b", r"أنا اللي كنقرر")
DECISION_PROCESS = _rx(r"\bcomit[ée]\b", r"\bappel d'offres?\b", r"\btender\b", r"\bprocurement\b", r"\bservice achats?\b",
                       r"\bvalidation interne\b", r"\bpurchase order\b", r"\bbon de commande\b", r"\bplusieurs devis\b", r"صفقة")
B2B = _rx(r"\bsoci[ée]t[ée]\b", r"\bentreprise\b", r"\bcompany\b", r"\bsarl\b", r"\b(?:notre|our) (?:[ée]quipe|team|usine|factory)\b",
          r"\bnos (?:employ[ée]s|bureaux|clients)\b", r"\bice\b", r"\bfacture (?:au nom de|pour) la soci[ée]t[ée]\b", r"شركة")
CHANNEL_PREF = [("WHATSAPP", _rx(r"\bwhats?app\b", r"واتساب")), ("EMAIL", _rx(r"\be-?mail\b", r"\bcourriel\b")),
                ("SMS", _rx(r"\bsms\b", r"\btexto\b")), ("PHONE", _rx(r"\bpar t[ée]l[ée]phone\b", r"\bby phone\b"))]
SEND_QUOTE = _rx(r"\benvoyez[- ]moi (?:le|un) devis\b", r"\bsend (?:me )?(?:the|a) quote\b", r"\bsiftli devis\b")
COMPARE = _rx(r"\bcompar", r"\bdiff[ée]rence entre\b", r"\bdifference between\b", r"\bvs\.?\b", r"\bversus\b", r"\bou bien\b", r"قارن")
REJECT_RECO = _rx(r"\bpas (?:celui|celle)[- ]l[àa]\b", r"\bpas ce (?:mod[èe]le|produit)\b", r"\bnot that one\b", r"\bsomething else\b",
                  r"\bautre chose\b", r"\bmachi hada\b", r"ماشي هادا")


def _excerpt(text: str) -> str:
    t = " ".join(text.split())
    return t if len(t) <= MAX_EXCERPT else t[: MAX_EXCERPT - 1] + "…"


def _ev(turn: int, text: str) -> Dict[str, Any]:
    return {"turn": turn, "excerpt": _excerpt(text)}


def _parse_amount(raw: str, k: Optional[str]) -> Optional[int]:
    digits = re.sub(r"[\s.,](?=\d{3}\b)", "", raw.strip())
    digits = digits.replace(",", ".").replace(" ", "")
    try:
        val = float(digits)
    except ValueError:
        return None
    if k:
        val *= 1000
    return int(round(val)) if 0 < val < 1e9 else None


def new_state(tenant_id: str, session_id: str, playbook_id: str = "b2c_retail") -> Dict[str, Any]:
    st: Dict[str, Any] = {
        "version": STATE_VERSION, "tenant_id": tenant_id, "session_id": session_id, "playbook_id": playbook_id,
        "stage": "GREETING", "turn": 0, "updated_at": time.time(),
        "slots": {s: {"value": None, "status": UNKNOWN, "evidence": [], "history": [], "contradiction": False}
                  for s in SCALAR_SLOTS},
        "lists": {l: [] for l in LIST_SLOTS},
        "flags": {"explicit_rejection": False, "opt_out": False, "discount_requested": False, "comparison_requested": False,
                  "uncertain": False, "handoff": False, "possible_rejection": None},
        "asked": {},          # slot -> last turn the agent asked about it (prevents repetitive questions)
        "last_ack": None,     # last acknowledgement template id (prevents repetitive acknowledgements)
        "last_cta_type": None,          # last closing CTA tag (prevents repeating the same CTA on consecutive turns)
        "cta_index": 0,                 # rotating CTA cursor
        "consecutive_unclear_turns": 0, # consecutive unresolved/unclear turns (escalates to advisor offer at >= 2)
        "pending_clarification": None,  # targeted single-question ASR repair confirmation awaiting yes/no
        "strategy_log": [],   # bounded list of {turn, technique, action}
    }
    st["slots"]["contact_permission"]["value"] = "UNKNOWN"
    return st


class StateIsolationError(ValueError):
    pass


TIME_CUE = re.compile(
    r"\b(?:aujourd'hui|demain|semaines?|mois|ann[ée]es?|bient[ôo]t|urgent|urgence|rapidement|vite|imm[ée]diat\w*|"
    r"maintenant|tout de suite|d[èe]s que|avant|fin\s+\w+|prochaine?s?|cette\s+(?:semaine|ann[ée]e)|"
    r"today|tomorrow|weeks?|months?|years?|soon|asap|urgent|now|right away|next|before|by\s+\w+|quarter|"
    r"daba|ghda|ghdda|simana|chhar|chher|l3am|3am|"
    r"الآن|اليوم|غدا|غدوة|أسبوع|اسبوع|سيمانة|شهر|الشهر|عام|سنة|دابا|قريبا|مستعجل)\b"
    r"|\b\d+\s*(?:jours?|days?|semaines?|weeks?|mois|months?)\b", re.I)


_NUM_UNITS = {
    "zéro": 0, "zero": 0, "un": 1, "une": 1, "deux": 2, "trois": 3, "quatre": 4, "cinq": 5, "six": 6, "sept": 7, "huit": 8,
    "neuf": 9, "dix": 10, "onze": 11, "douze": 12, "treize": 13, "quatorze": 14, "quinze": 15, "seize": 16, "vingt": 20,
    "trente": 30, "quarante": 40, "cinquante": 50, "soixante": 60, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20, "thirty": 30,
    "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
}
_NUM_SCALES = {"cent": 100, "cents": 100, "hundred": 100, "mille": 1000, "thousand": 1000}
_NUM_WORD = "|".join(sorted(list(_NUM_UNITS) + list(_NUM_SCALES), key=len, reverse=True))
_NUM_SEQ = re.compile(rf"\b(?:{_NUM_WORD}|\d+)(?:[\s-]+(?:et[\s-]+|and[\s-]+)?(?:{_NUM_WORD}))+\b|\b(?:{_NUM_WORD})\b(?=\s+(?:dh|dhs|mad|dirhams?)\b)", re.I)


def _words_value(seq: str) -> Optional[int]:
    total, cur = 0, 0
    for w in re.split(r"[\s-]+", seq.lower()):
        if w in ("et", "and", ""):
            continue
        if w.isdigit():
            cur += int(w)
        elif w in _NUM_UNITS:
            cur += _NUM_UNITS[w]
        elif w in ("cent", "cents", "hundred"):
            cur = (cur or 1) * 100
        elif w in ("mille", "thousand"):
            total += (cur or 1) * 1000
            cur = 0
        else:
            return None
    return total + cur


def number_words_to_digits(text: str) -> str:
    """Spoken FR/EN amounts to digits for budget extraction only ('deux mille cinq cents' -> '2500').
    Arabic/Darija spoken numerals are not converted here (ASR usually emits digits for them)."""
    def rep(m):
        v = _words_value(m.group(0))
        return str(v) if v else m.group(0)
    return _NUM_SEQ.sub(rep, text)


_UNIT_NORMALIZE = [
    # spoken / ASR forms -> catalogue spelling: "400 watts" -> "400w", "5 kilowatts" -> "5kw", "5 kva" -> "5kva"
    (re.compile(r"\b(\d+(?:[.,]\d+)?)\s*(?:kilo\s*-?\s*watts?|kilowatts?|kw)\b", re.I), r"\1kw"),
    (re.compile(r"\b(\d+(?:[.,]\d+)?)\s*(?:kva)\b", re.I), r"\1kva"),
    (re.compile(r"\b(\d+(?:[.,]\d+)?)\s*(?:watts?|w|واط)(?=\W|$)", re.I), r"\1w"),
]


def normalize_units(text: str) -> str:
    for rx, rep in _UNIT_NORMALIZE:
        text = rx.sub(rep, text)
    return text


class DialogueStateTracker:
    """Pure function over a JSON state; the caller owns persistence."""

    def __init__(self, catalog: Sequence[Dict[str, Any]] = ()) -> None:
        # catalog: [{"id","sku","name","price_cents","currency","category"}] from the authoritative CatalogService
        self.catalog = list(catalog)

    # ------------------------------------------------------------ slot helpers
    @staticmethod
    def _set(state: Dict[str, Any], slot: str, value: Any, status: str, ev: Dict[str, Any], correction: bool) -> None:
        s = state["slots"][slot]
        if s["value"] is not None and s["value"] != value and s["status"] != UNKNOWN:
            s["history"] = (s["history"] + [{"value": s["value"], "status": s["status"], "replaced_at_turn": ev["turn"],
                                             "by": "CORRECTION" if correction else "CONTRADICTION"}])[-MAX_EVIDENCE:]
            s["contradiction"] = not correction
            s["evidence"] = []
        # never downgrade an EXPLICIT value with an INFERRED one
        if s["status"] == EXPLICIT and status == INFERRED and s["value"] is not None and not correction:
            return
        s["value"], s["status"] = value, status
        s["evidence"] = (s["evidence"] + [ev])[-MAX_EVIDENCE:]

    @staticmethod
    def _add(state: Dict[str, Any], lst: str, item: Dict[str, Any], key: str = "value") -> bool:
        items = state["lists"][lst]
        if any(i.get(key) == item.get(key) for i in items):
            return False
        items.append(item)
        del items[:-MAX_LIST]
        return True

    def match_products(self, text: str) -> List[Dict[str, Any]]:
        """Best-scoring catalogue products for the text (name tokens >= 4 chars or containing a digit, e.g. '400w').
        Only the top score is returned so 'panneau solaire 400W' selects the 400W model, not every panel."""
        low = normalize_units(text.lower())
        scored = []
        for p in self.catalog:
            if p.get("sku") and re.search(rf"\b{re.escape(p['sku'].lower())}\b", low):
                scored.append((100, p))
                continue
            toks = [w for w in re.split(r"[^\w]+", p["name"].lower()) if len(w) >= 4 or (any(c.isdigit() for c in w) and len(w) >= 2)]
            sc = sum((3 if any(c.isdigit() for c in w) else 1) for w in toks if re.search(rf"\b{re.escape(w)}s?\b", low))
            if sc:
                scored.append((sc, p))
        if not scored:
            return []
        top = max(s for s, _ in scored)
        return [p for s, p in scored if s == top]

    # ------------------------------------------------------------ main update
    def update(self, state: Dict[str, Any], redacted_text: str, *, tenant_id: str, session_id: str,
               language: str = "fr-FR") -> Dict[str, Any]:
        if state.get("tenant_id") != tenant_id or state.get("session_id") != session_id:
            raise StateIsolationError("dialogue state does not belong to this tenant/session")
        state["turn"] += 1
        state["updated_at"] = time.time()
        turn, text = state["turn"], redacted_text or ""
        ev = _ev(turn, text)
        correction = bool(CORRECTION.search(text))
        delta: List[str] = []
        if text.strip():
            state.setdefault("history", []).append({"role": "customer", "turn": turn, "text": _excerpt(text)[:160]})
            del state["history"][:-HISTORY_MAX]
        fl = state["flags"]

        if OPT_OUT.search(text):
            fl["opt_out"] = True
            self._set(state, "contact_permission", "DENIED", EXPLICIT, ev, True)
            delta.append("opt_out")
        if REJECTION.search(text):
            fl["explicit_rejection"] = True
            delta.append("explicit_rejection")
        elif CONSENT.search(text) and not fl["opt_out"]:
            self._set(state, "contact_permission", "GRANTED", EXPLICIT, ev, correction)
            self._set(state, "agreed_next_action", "CALLBACK", EXPLICIT, ev, correction)
            delta.append("callback_consent")

        for m in NEED.finditer(text):
            if self._add(state, "needs", {"value": m.group("what").strip().lower(), "status": EXPLICIT, "evidence": [ev]}):
                delta.append("need")
        if not NEED.search(text):  # "je veux / I want <a catalogue product>" is a need only when it names a product
            wm = WANT.search(text)
            if wm and self.match_products(wm.group("what")):
                if self._add(state, "needs", {"value": wm.group("what").strip().lower(), "status": EXPLICIT, "evidence": [ev]}):
                    delta.append("need")
        m = OBJECTIVE.search(text)
        if m and (state["lists"]["needs"] or NEED.search(text)):
            self._set(state, "customer_objective", m.group("why").strip().lower(), EXPLICIT, ev, correction)

        prods = self.match_products(text)
        if prods and REJECT_RECO.search(text):
            for p in prods:
                self._add(state, "rejected_recommendations", {"value": p["id"], "name": p["name"], "evidence": [ev]})
        else:
            for p in prods:
                if self._add(state, "product_interests", {"value": p["id"], "name": p["name"], "status": EXPLICIT, "evidence": [ev]}):
                    delta.append("product_interest")
        if REJECT_RECO.search(text) and not prods:
            for r in state["lists"]["recommendations"][-1:]:
                self._add(state, "rejected_recommendations", {"value": r["value"], "name": r.get("name"), "evidence": [ev]})
                delta.append("recommendation_rejected")

        if BUY.search(text) and not fl["explicit_rejection"]:
            self._set(state, "purchasing_intent", 0.9, EXPLICIT, ev, correction)
            self._add(state, "purchasing_signals", {"value": f"buy@{turn}", "kind": "EXPLICIT_BUY", "evidence": [ev]})
            fl["uncertain"] = False
            delta.append("buy_signal")
        elif HESITATION.search(text):
            fl["uncertain"] = True
            self._set(state, "purchasing_intent", 0.4, INFERRED, ev, correction)
            delta.append("uncertainty")
        elif INTEREST.search(text) and not fl["explicit_rejection"]:
            self._set(state, "purchasing_intent", 0.65, EXPLICIT, ev, correction)
            self._add(state, "purchasing_signals", {"value": f"interest@{turn}", "kind": "INTEREST", "evidence": [ev]})
            delta.append("interest")
        if SEND_QUOTE.search(text):
            self._set(state, "agreed_next_action", "SEND_QUOTE", EXPLICIT, ev, correction)
            self._add(state, "purchasing_signals", {"value": f"quote@{turn}", "kind": "QUOTE_REQUEST", "evidence": [ev]})

        num_text = number_words_to_digits(text)  # spoken amounts: 'quatre mille dirhams' -> '4000 dirhams'
        bm = BUDGET.search(num_text) or BUDGET_HAVE.search(num_text)
        amt = _parse_amount(bm.group("amt"), bm.group("k")) if bm else None
        if amt:
            self._set(state, "budget", {"amount": amt, "currency": "MAD"}, EXPLICIT, ev, correction)
            delta.append("budget")
        elif correction and state["slots"]["budget"]["status"] != UNKNOWN:
            am = AMOUNT_CCY.search(text)
            amt2 = _parse_amount(am.group("amt"), am.group("k")) if am else None
            if amt2:
                self._set(state, "budget", {"amount": amt2, "currency": "MAD"}, EXPLICIT, ev, True)
                delta.append("budget_corrected")

        for label, rx in TIMELINE:
            if rx.search(text):
                self._set(state, "timeline", label, EXPLICIT, ev, correction)
                delta.append("timeline")
                break

        if AUTH_YES.search(text):
            self._set(state, "decision_authority", "DECIDER", EXPLICIT, ev, correction)
        elif AUTHORITY_OBJ.search(text):
            self._set(state, "decision_authority", "NEEDS_APPROVAL", EXPLICIT, ev, correction)
        if DECISION_PROCESS.search(text):
            self._set(state, "decision_process", "FORMAL_PROCESS", EXPLICIT, ev, correction)
        if B2B.search(text):
            self._set(state, "segment", "B2B", INFERRED, ev, False)

        for ch, rx in CHANNEL_PREF:
            if rx.search(text):
                self._set(state, "contact_preference", ch, EXPLICIT, ev, correction)
                break

        objection = None
        if PRICE_OBJ.search(text):
            objection = "PRICE"
        elif COMPETITOR_OBJ.search(text):
            objection = "COMPETITOR"
        elif TIMING_OBJ.search(text):
            objection = "TIMING"
        elif AUTHORITY_OBJ.search(text):
            objection = "AUTHORITY"
        elif TRUST_OBJ.search(text):
            objection = "TRUST"
        if objection:
            opened = [o for o in state["lists"]["objections"] if o["value"] == objection and not o.get("resolved")]
            for o in opened:
                o.pop("provisional", None)  # rule evidence confirms a model-suspected concern
            if opened:
                opened[0]["evidence"] = (opened[0]["evidence"] + [ev])[-MAX_EVIDENCE:]
            else:
                state["lists"]["objections"].append({"value": objection, "resolved": False, "evidence": [ev], "turn": turn})
                del state["lists"]["objections"][:-MAX_LIST]
            delta.append(f"objection:{objection}")
        elif ACCEPT.search(text) and not fl["explicit_rejection"]:
            for o in state["lists"]["objections"]:
                if not o.get("resolved"):
                    o["resolved"] = True
                    self._add(state, "resolved_concerns", {"value": o["value"], "evidence": [ev]})
                    delta.append(f"resolved:{o['value']}")

        fl["discount_requested"] = bool(DISCOUNT.search(text))
        fl["comparison_requested"] = bool(COMPARE.search(text)) and len(prods) >= 2
        self._advance_stage(state)
        return {"turn": turn, "changes": delta, "correction": correction}

    # ------------------------------------------------------------ hybrid (semantic) extraction
    def merge_semantic(self, state: Dict[str, Any], ext: Optional[Dict[str, Any]], redacted_text: str) -> List[str]:
        """Merges the LLM's structured reading of the customer's turn (same call as the reply).

        Advisory only: accepted when its evidence quote occurs in the redacted customer text;
        fills UNKNOWN slots as INFERRED (source LLM), never overrides EXPLICIT rule values except
        an evidenced correction, never ends the call or changes contact permission."""
        stats = state.setdefault("semantic", {"accepted": 0, "rejected": 0, "fields": {}})
        if not ext:
            return []
        norm = lambda x: " ".join(re.sub(r"[^\w]+", " ", (x or "").lower()).split())  # noqa: E731
        quote, text = norm(ext.get("evidence")), norm(redacted_text)
        if len(quote) < 2 or quote not in text:
            stats["rejected"] += 1
            return ["semantic_rejected:evidence_not_in_utterance"]
        stats["accepted"] += 1
        turn = state["turn"]
        ev = {"turn": turn, "excerpt": _excerpt(ext.get("evidence") or ""), "source": "LLM"}
        sl, li, out = state["slots"], state["lists"], []

        def bump(f: str) -> None:
            stats["fields"][f] = stats["fields"].get(f, 0) + 1
            out.append(f"semantic:{f}")

        for need in (ext.get("needs") or [])[:3]:
            n = " ".join(str(need).lower().split())[:60]
            if len(n) >= 3 and not any(n in x["value"] or x["value"] in n for x in li["needs"]):
                if self._add(state, "needs", {"value": n, "status": INFERRED, "source": "LLM", "evidence": [ev]}):
                    bump("need")
        b = ext.get("budget_mad")
        if isinstance(b, int) and 0 < b < 100_000_000:
            amounts = [a for m in AMOUNT_ANY.finditer(redacted_text) for a in [_parse_amount(m.group("amt"), m.group("k"))] if a]
            correction = ext.get("intent") == "CORRECTION"
            same = (sl["budget"]["value"] or {}).get("amount") == b
            if b in amounts and not same and (sl["budget"]["status"] == UNKNOWN or correction):
                self._set(state, "budget", {"amount": b, "currency": "MAD"}, INFERRED, ev, correction)
                bump("budget")
        tl = ext.get("timeline")
        # Evidence gate (SSI-09 finding: the model inferred timelines from "too expensive"/"not interested"):
        # an LLM timeline is accepted only when this utterance carries a temporal cue.
        if tl in ("IMMEDIATE", "SHORT", "MEDIUM", "LONG") and sl["timeline"]["status"] == UNKNOWN and TIME_CUE.search(text):
            self._set(state, "timeline", tl, INFERRED, ev, False)
            bump("timeline")
        obj = ext.get("objection")
        if obj in ("PRICE", "TIMING", "TRUST", "COMPETITOR", "AUTHORITY") and \
                not any(o["value"] == obj and not o.get("resolved") for o in li["objections"]):
            # provisional: reported as a possible concern, never drives the stage, score or response
            li["objections"].append({"value": obj, "resolved": False, "evidence": [ev], "turn": turn, "source": "LLM",
                                     "provisional": True})
            del li["objections"][:-MAX_LIST]
            bump("objection")
        sig = ext.get("buying_signal")
        pi = sl["purchasing_intent"]
        if sig == "INTEREST" and pi["status"] == UNKNOWN:
            self._set(state, "purchasing_intent", 0.6, INFERRED, ev, False)
            bump("interest")
        elif sig == "HESITATION" and pi["status"] == UNKNOWN:
            self._set(state, "purchasing_intent", 0.4, INFERRED, ev, False)
            state["flags"]["uncertain"] = True
            bump("hesitation")
        elif sig == "EXPLICIT_BUY" and (pi["value"] or 0) < 0.8:
            # 0.8, not 0.9: a semantic reading alone never triggers the closing flow.
            self._set(state, "purchasing_intent", 0.8, INFERRED, ev, False)
            self._add(state, "purchasing_signals", {"value": f"llm_buy@{turn}", "kind": "INFERRED_BUY", "evidence": [ev]})
            bump("buy")
        elif sig == "REJECTION" and not state["flags"]["explicit_rejection"]:
            state["flags"]["possible_rejection"] = turn  # confirmed with the customer next turn, never assumed
            bump("possible_rejection")
        self._advance_stage(state)
        return out

    def record_agent_turn(self, state: Dict[str, Any], result: Dict[str, Any], *, technique: str, action: str,
                          recommended: Iterable[Dict[str, Any]] = ()) -> None:
        turn = state["turn"]
        for p in recommended:
            self._add(state, "recommendations", {"value": p["id"], "name": p["name"], "turn": turn})
        if result.get("quote_created"):
            q = result["quote_created"]
            self._set(state, "agreed_next_action", "QUOTE_CREATED",
                      EXPLICIT, {"turn": turn, "excerpt": f"quote {q.get('quote_number')} confirmed by customer"}, True)
            self._add(state, "purchasing_signals", {"value": f"quote_confirmed@{turn}", "kind": "QUOTE_CONFIRMED",
                                                    "quote_number": q.get("quote_number"), "evidence": []})
        if result.get("handoff_triggered"):
            state["flags"]["handoff"] = True
            state["stage"] = "HANDOFF"
        state["strategy_log"] = (state["strategy_log"] + [{"turn": turn, "technique": technique, "action": action}])[-12:]
        reply = (result.get("agent_response") or "").strip()
        if reply:
            state.setdefault("history", []).append({"role": "agent", "turn": turn, "text": _excerpt(reply)[:160]})
            del state["history"][:-HISTORY_MAX]

    @staticmethod
    def _advance_stage(state: Dict[str, Any]) -> None:
        fl, sl, li = state["flags"], state["slots"], state["lists"]
        if fl["handoff"]:
            stage = "HANDOFF"
        elif fl["explicit_rejection"] or fl["opt_out"]:
            stage = "ENDED"
        elif sl["purchasing_intent"]["value"] and sl["purchasing_intent"]["value"] >= 0.9:
            stage = "CLOSING"
        elif fl["discount_requested"]:
            stage = "NEGOTIATION"
        elif any(not o.get("resolved") and not o.get("provisional") for o in li["objections"]):
            stage = "OBJECTION_HANDLING"
        elif sl["agreed_next_action"]["value"] in ("CALLBACK", "SEND_QUOTE"):
            stage = "FOLLOW_UP"
        elif li["product_interests"] or li["recommendations"]:
            stage = "PRESENTATION"
        elif state["turn"] >= 1:
            stage = "DISCOVERY"
        else:
            stage = "GREETING"
        state["stage"] = stage


# ---------------------------------------------------------------- state -> SSI-05 signals
def qualification_inputs(state: Dict[str, Any], catalog_prices: Dict[str, int]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Maps dialogue state to ProspectQualificationEngine signals. Unknown slots produce no signal."""
    from src.backend.sales_intel.qualification import Evidence, Signal

    def evs(items: Iterable[Dict[str, Any]]) -> Tuple[Evidence, ...]:
        return tuple(Evidence(e["turn"], e["excerpt"]) for e in items if e.get("excerpt"))

    sl, li, fl = state["slots"], state["lists"], state["flags"]
    sig: Dict[str, Any] = {}
    pi = sl["purchasing_intent"]
    if pi["status"] != UNKNOWN and pi["evidence"]:
        sig["purchasing_intent"] = Signal(float(pi["value"]), evs(pi["evidence"]))
    if li["needs"]:
        sig["need"] = Signal(0.8, evs(e for n in li["needs"] for e in n["evidence"]))
    open_price = [o for o in li["objections"] if o["value"] == "PRICE" and not o.get("resolved") and not o.get("provisional")]
    if sl["budget"]["status"] != UNKNOWN and sl["budget"]["evidence"]:
        prices = [catalog_prices[p["value"]] for p in li["product_interests"] if p["value"] in catalog_prices]
        budget_cents = sl["budget"]["value"]["amount"] * 100
        if prices:
            lo = min(prices)
            v = 1.0 if lo <= budget_cents else 0.6 if lo <= budget_cents * 1.2 else 0.2
            sig["budget_compatibility"] = Signal(v, evs(sl["budget"]["evidence"]))
        elif open_price:
            sig["budget_compatibility"] = Signal(0.3, evs(open_price[0]["evidence"]))
    elif open_price:
        sig["budget_compatibility"] = Signal(0.3, evs(open_price[0]["evidence"]))
    tl = sl["timeline"]
    if tl["status"] != UNKNOWN and tl["evidence"]:
        sig["timeline"] = Signal({"IMMEDIATE": 1.0, "SHORT": 0.8, "MEDIUM": 0.5, "LONG": 0.2}[tl["value"]], evs(tl["evidence"]))
    if li["product_interests"]:
        sig["product_suitability"] = Signal(0.8 if li["needs"] else 0.6,
                                            evs(e for p in li["product_interests"] for e in p["evidence"]))
    signals_count = len(li["purchasing_signals"]) + len(li["needs"]) + len(li["product_interests"])
    if state["turn"] >= 2 and signals_count:
        ev_items = [e for p in li["purchasing_signals"] for e in p.get("evidence", [])] or \
                   [e for n in li["needs"] for e in n["evidence"]]
        if ev_items:  # INFERRED from explicit customer statements across turns
            sig["engagement"] = Signal(min(1.0, 0.4 + 0.15 * signals_count), evs(ev_items[-MAX_EVIDENCE:]))
    da = sl["decision_authority"]
    if da["status"] != UNKNOWN and da["evidence"]:
        sig["decision_authority"] = Signal(1.0 if da["value"] == "DECIDER" else 0.4, evs(da["evidence"]))
    dp = sl["decision_process"]
    if dp["status"] != UNKNOWN and dp["evidence"]:
        sig["decision_process"] = Signal(0.8, evs(dp["evidence"]))
    ctx = {"explicit_rejection": fl["explicit_rejection"],
           "contact_permission": sl["contact_permission"]["value"] or "UNKNOWN"}
    return sig, ctx
