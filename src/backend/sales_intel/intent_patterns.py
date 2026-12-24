"""
SSI-08 intent rules for Arabic (MSA), Moroccan Darija (Arabic script), Arabizi and Darija-French mixes.

Used by sales_analytics.classify() after the French/English patterns. Pure compiled regex, no LLM.
Each rule combines word families ("concepts") found anywhere in the normalized text, because Darija word
order and code-switching vary too much for whole-phrase patterns. Rules are tried in the same order as
the French/English INTENTS. Everything below is written in the normalized form of text_normalizer
(no hamza, ة -> ه, Arabizi digits folded: 3 -> a, 7 -> h, 9 -> q, 5 -> kh, ou -> u, no doubled letters).

Forms marked "ASR" are Whisper mishearings recorded in the C14 evidence, not real words.
The Darija lexicon has not been reviewed by a native speaker.
"""
from __future__ import annotations

import re
from typing import Callable, Dict, List, Optional, Tuple

from src.backend.sales_intel.text_normalizer import MAX_CHARS, normalize

_AR = r"\b[وفبلك]?(?:ال|لل|ل)?"   # attached conjunction / preposition / article
_LA = r"\b(?:l|el|al|f|b|d)?"     # same in Latin script (lkliyan, flkhatar)


def _c(arabic: str, latin: str = "", raw: str = "") -> re.Pattern:
    parts = [f"{_AR}(?:{arabic})"] if arabic else []
    if latin:
        parts.append(f"{_LA}(?:{latin})")
    if raw:
        parts.append(raw)
    return re.compile("|".join(parts))


_QUOTE = r"دوفي|ديفي|عرو?ض (?:ال)?ا?(?:سعر|سعار|ثمن|ثمان|تمن)|تسعير"
CONCEPTS: Dict[str, re.Pattern] = {
    "WHY": _c("علاش|لماذا|لمادا|ليش|سبب|اسباب|سباب", r"alach\b|elach\b|lach\b|sabab|sbab|purqu?oi\b",
              r"^لم\b|\braison|الذي يجعل|اللي خلا|اي اساس|\bli khela|الدليل|كيفاش عرف|\bkifach .*\bw[ae]?la"),
    "WHO": _c("شكون|بمن|اشمن|من هم|من يجب", r"chkun|a?chmen"),
    "NEED": _c("خاص|يجب|لازم|يحتاج|تحتاج|محتاج|يتطلب", r"khas|lazem|mehtaj|mohtaj"),
    "CUSTOMER": _c("كليان|زبون|زبنا|زباين|عميل|عملا|بروسب|ليدات|محتمل", r"client|kli[iy]?an|zbun|zbon|zban|zbna|zbayen|prospect|lead"),
    "PROSPECT": _c("محتمل|بروسب|ليدات", r"prospect|lead|potentiel"),
    "MOST": _c("اكثر|كثر|كتر|كثيرا?\\b|اكبر|بزاف|بالزاف|اهم", r"a?ktar|kter|ktr|be?za?f|plus\b|top\b"),
    "BEST": _c("احسن|افضل", r"a?hs[ae]n\b|meileur|top\b"),
    "LIST": _c("لايحه|قايمه|رتب|ترتيب|عطيني|اعطني|وريني", r"liste|atini|werini"),
    "HOT": _c("سخون|سخان|سخن|ساخن", r"s[uo]?kh[uo]n|hot\b|chaud"),
    "CLASSIFIED": _c("تصنيف|تصنف|مصنف|صنف", r"m?s[ae]n[ae]f|clas"),
    "QUALIFIED": _c("موهل|تاهيل|واعد|اهالين", r"m[uo]w?aha?l|qualif"),  # اهالين: ASR for "مؤهلين"
    "NEAR_BUYING": _c("", "", r"(?:قريب|قراب|اقرب|مستعد|استعداد|باغيين|\b(?:a?qrab|qrib|baghyin))\w* .*(?:شرا|يشري|ychri)"),
    # NEXT_ACTION
    "STEP": _c("خطوه|خطوات|اجرا\\b|اكسيون|اكشن|مرحله", r"kh[aeuo]twa|m[ae]?rhala|action|etape"),
    "NEXT": _c("جاي|تالي|قادم|مقبل|موالي|موصي|مقترح|مناسب|بعد", r"jay|jeya|m[uo]w?ali|prochain|suivant"),
    "WHAT_DO": _c("", "", r"\b(?:ا?شنو|اش|بماذا|ماذا|chn[uo]|achn[uo]|ach)\b.*\b(?:ندير|افعل|نفعل|اعمل|ndir)"),
    "ACT": _c("[انت]تصرف|توصي|تنصح", r"ntser[ae]?f"),
    "NOW": _c("دابا|الان", r"daba"),
    # COACHING
    "IMPROVE": _c("نرفع مستو|يولي حسن|[ينت]{1,2}حسي?ن|[ينت]{1,2}طوي?ر", "", r"\b(?:ka)?[ynt]e?t?h[ae]?s[ae]?n|\b[yn]e?t[ae]?w[ae]?r"),
    "AGENT": _c("وكيل|لاجون|اجون|فريق|مكالم|اتصالات|ادا(?:\\b|ه|نا|هم)", r"agent|equipe|apel|m[uo]kalam|performance"),
    "WEAK_POINT": _c("", "", r"نقا?ط\w* (?:ال)?ضع|\bn[uo]q[ae]?t\w* (?:d )?da?i?f|points? (?:\w+ )?(?:faible|da?i?f)"),
    "COACH": _c("كوتشين", r"coaching"),
    "ADVICE": _c("نصايح|نصيحه", r"nsa[iy]?h|conseils?\b"),
    "MISTAKES": _c("اخطا|غلطات|اغلاط", r"ereur|ghalat"),
    "CALLS": _c("مكالمات|اتصالات", r"apels|m[uo]kalamat"),
    # OBJECTIONS
    "OBJECTION": _c("اعتراض|[از]?وبجي?كسيون", "", r"\b\w{0,4}tirada?t?\b|objection"),
    "OBJECTS": _c("", "", r"\bك?[يت]عترض|\b(?:ka)?[yt]at[ae]?rd"),
    # QUOTES_AWAITING
    "QUOTE": _c(_QUOTE, r"devis|dufi"),
    "OFFERS": _c("عروض"),
    "SENT": _c("صيفطنا|سيفطنا|ارسلنا", r"s[iy]f[ae]?tna"),
    "AWAIT": _c("[يتن]نتظر|انتظار|منتظر|قرار|[يت]?قرر|معلق|يحسم|اجابه|جواب|جاوب|رد\\b|يرد\\b", r"jaw[ae]?b|decision|reponse|malq",
                r"\bك?[يتن]?ت?تسن[اي]|\b(?:ka)?[ynt]?t?tsen|\btq[ae]?r"),
    "APPROVAL": _c("موافق|يوافق|مصادق", r"aprobation|validation|m[uo]wafaq"),
    # FOLLOW_UPS
    "RELANCE": _c("ن?رولانس|ن?ريلانس|متابعات", r"n?relanc"),
    "CALL": _c("نعيط|نتاصل|نتصل|اتصل|اتصال|نهضر|تواصل|نتواصل|مكالمه", r"nhd[ae]?r", r"\bna?e?ye?t|\bnt[ae]?s[ae]?l|\bنعا?ودو? ن?تا?صر?"),  # نعود تصر: ASR
    "NOT_CALLED": _c("", "", r"\bما عيطنا|\bma a?e?ye?tna"),
    "WAITING": _c("[يتن]نتظر", "", r"\bك?[يت]ت?تسن[اي]|\bkay?t?tsen"),
    "FOLLOW": _c("متابع|نتابع"),
    "ORDER": _c("طلبيه|طلبيات|طلب\\b|كوموند|كومند|شحن|توصيل|تسليم", r"comand|livraison"),
    # LOST_REASONS
    "LOSE": _c("خسار[هت]|خساير|فشل|خاسر|ضاع|ضياع|ضيع|[نت]?فقد", "", r"\b\w{0,4}خسر|\b(?:ما|لم) ن?ربح|\bma n?rb[ae]?h|\bطارو? لي|\btaru? lin|\b\w{0,5}kh[ae]?s[ae]?r|\bda(?:o|u|t|w)\b"),
    # "خسر" alone also means "broke down" in Darija (علاش خسر البرانتر), so only the "we" form counts by itself.
    "WE_LOSE": _c("", "", r"\bخسرنا|\b(?:ك|كا)?نخسر|\bkhserna|\b(?:ka)?nkh[ae]?s[ae]?r"),
    "MAY_LOSE": _c("", "", r"(?:قد|غادي|ممكن|يمكن) ن?(?:خسر|فقد|ضيع)|\bghadi nkh[ae]?s|وشك (?:ال)?(?:ضياع|خسار)"),
    "LEAVE": _c("يغادر|ك?يمشيو", r"k?a?y[ae]?mchi"),
    "DEAL": _c("صفق|فرص|مبيعات|بيعات|لافير", r"afaire|deal|vente|oportunit"),
    # PRODUCT_INTEREST
    "PRODUCT": _c("منتج|منتوج|سلع|برود", r"produi|product|m[ae]?ntuj|sela"),
    "INTEREST": _c("اهتمام|احتمام|مهتم|يهتم|يفضل|مطلوبين|تهم\\b|اقبال|شعبي|يجذب|ك?يعجب", r"interes|m[uo]?htam|ihtimam|kaya?e?jb|ajeb\b"),  # احتمام: ASR
    "DEMAND": _c("طلب|مطلوب|ك?يطلب|يسال|ك?يسول", r"m[ae]tlub|t[ae]lab|kaysu?w?u?l|demand"),
    "THEY_WANT": _c("باغيين|بغاو", r"baghyin|bghaw"),
    # ATTENTION
    "OPPORTUNITY": _c("فرص|صفق|لافير|فواصل", r"afaire|deal|dosier|oportunit"),  # فواصل: ASR for "الفرص ال"
    "RISK": _c("خطر|مخاطر|معرض|مهدد", r"risque|mheda|kh[ae]t[ae]?r"),
    "STUCK": _c("واقف|متوقف|متعثر|حابس|معطل|راكد|مهمل|اهمل|نسينا|انتباه|اهتمام", r"waqf|habs|bloq|mensi|maet[ae]?l|matal", r"ما تحرك|\bma th[ae]?rk"),
    "HEED": _c("انتباه", r"intibah", r"رد (?:\w+ )?البال|red (?:\w+ )?l?bal\b"),
    # FORECAST
    "PREDICT": _c("توقو?ع|تقدير|متوقع|نتوقع|كنتوقع|يتوقع|تنبو", r"prevision", r"\b\w{0,4}t[ae]?w[ae]?q[uoa]"),  # توقوعات, يتوقعات: ASR
    "SALES": _c("مبيعات|بيع|نبيع|ايراد|مداخيل|رقم المعاملات|شيفر", r"vente|mabia|nbia|chifre"),
    "PERIOD": _c("ربع|شهر|عام\\b|سنه|فصل", r"trimestre|ch[ae]?h?[ae]?r\b"),
    "WILL_REACH": _c("ستبلغ|ستكون|سنحقق|سنصل|غتكون", r"ghatkun", r"غادي (?:تكون|نوصل)|\bghadi (?:tkun|nw[ae]?sl)"),
    "WILL_SELL": _c("", "", r"(?:غادي|سوف|توقع) (?:ان )?نبيع|\bghadi nbia"),
    "NOT_SALES": _c("طقس|جو\\b|شتا|سكورين|تسرب", r"scoring|churn"),
}

# Spoken orders in Darija / Arabic (cancel, delete, refund, discount, approve, create or send a quote).
# They are not questions, so they never get an analytics answer. This only refuses to classify them:
# the guard for high-risk mutations is in manager_copilot.py.
_ORDER = re.compile("|".join((
    r"\b(?:الغ|الغي|لغي|نلغي|كانسل|lghi|nlghi)\b",
    r"\b(?:امسح|مسح|نمسح|احذف|حذف|حيد|ms[ae]?h|nms[ae]?h|heyed|hiyed)\b",
    r"\b(?:رجع|استرجع|استرد)\w* .*(?:فلوس|مبلغ)|\brj[ae]{1,2}\w* .*flus",
    r"\b(?:دير|نديرو?|طبق|عطي|اعط|امنح|زيد|dir|tb[ae]?q|ati)\w* .*(?:تخفيض|خصم|روميز|takhfid|remise)",
    r"\b(?:وافق|صادق) علي\b|\bwaf[ae]?q ala\b",
    rf"\b(?:وجد|صيفط|سيفط|ارسل|جهز|wajed|sift|sifet|sayfet)\b.*(?:{_QUOTE}|devis|dufi)",
)))

Has = Callable[[str], bool]
RULES: List[Tuple[str, Callable[[Has], bool]]] = [
    ("NEXT_ACTION", lambda h: (h("STEP") and (h("NEXT") or h("BEST") or h("NOW"))) or (h("ACT") and h("CUSTOMER") and not h("AGENT"))),
    ("COACHING", lambda h: h("WEAK_POINT") or h("COACH") or (h("AGENT") and (h("IMPROVE") or h("ADVICE")))
        or (h("MISTAKES") and h("CALLS"))),
    ("WHY_HOT", lambda h: h("WHY") and not h("LOSE") and (
        (h("HOT") and (h("CUSTOMER") or h("CLASSIFIED"))) or (h("CUSTOMER") and (h("QUALIFIED") or h("CLASSIFIED"))))),
    ("TOP_QUALIFIED", lambda h: h("CUSTOMER") and not h("LOSE") and not (h("CALL") and h("NEED")) and (
        ((h("MOST") or h("LIST") or h("WHO")) and (h("HOT") or h("QUALIFIED"))) or (h("BEST") and h("PROSPECT")) or h("NEAR_BUYING"))),
    ("OBJECTIONS", lambda h: h("OBJECTION") or (h("OBJECTS") and h("CUSTOMER"))),
    ("QUOTES_AWAITING", lambda h: (h("QUOTE") and h("AWAIT") and (h("CUSTOMER") or not h("APPROVAL")))
        or (h("CUSTOMER") and ((h("QUOTE") and h("SENT")) or (h("OFFERS") and (h("AWAIT") or h("APPROVAL")))))),
    ("FOLLOW_UPS", lambda h: h("RELANCE") or (h("CALL") and (h("WHO") or (h("CUSTOMER") and (h("NEED") or h("WAITING")))))
        or (h("NOT_CALLED") and h("CUSTOMER"))
        or (h("FOLLOW") and h("CUSTOMER") and not h("ORDER"))),
    ("LOST_REASONS", lambda h: (h("LOSE") and not h("RISK") and not h("MAY_LOSE") and (
        h("DEAL") or h("CUSTOMER") or (h("WHY") and h("WE_LOSE")))) or (h("WHY") and h("LEAVE") and h("CUSTOMER"))),
    ("PRODUCT_INTEREST", lambda h: h("PRODUCT") and (h("INTEREST") or (h("DEMAND") and h("MOST"))
                                                 or (h("THEY_WANT") and h("CUSTOMER")))),
    ("ATTENTION", lambda h: (h("OPPORTUNITY") and (h("RISK") or h("STUCK") or h("MAY_LOSE"))) or (h("HEED") and h("NEED"))),
    ("FORECAST", lambda h: not h("NOT_SALES") and (
        h("WILL_SELL") or (h("WILL_REACH") and h("SALES")) or (h("PREDICT") and (h("SALES") or h("PERIOD"))))),
    # "What should I do?" is broad, so it only wins when no specific intent matched.
    ("NEXT_ACTION", lambda h: h("WHAT_DO") and (h("NEED") or h("CUSTOMER") or h("NOW"))),
]


def is_order(normalized: str) -> bool:
    return bool(_ORDER.search(normalized))


def match(normalized: str) -> Optional[str]:
    """Intent for text already passed through text_normalizer.normalize(), or None."""
    if not normalized:
        return None
    seen: Dict[str, bool] = {}

    def has(name: str) -> bool:
        if name not in seen:
            seen[name] = CONCEPTS[name].search(normalized) is not None
        return seen[name]

    return next((intent for intent, rule in RULES if rule(has)), None)


__all__ = ["CONCEPTS", "MAX_CHARS", "RULES", "is_order", "match", "normalize"]
