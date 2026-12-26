"""
SSI-08 intent rules for Arabic (MSA), Moroccan Darija (Arabic script), Arabizi and Darija-French mixes.

Used by sales_analytics.classify() after the French/English patterns, and by the manager voice copilot to
recognize spoken orders (order_action). Pure compiled regex, no LLM.
Each rule combines word families ("concepts") found anywhere in the normalized text, because Darija word
order and code-switching vary too much for whole-phrase patterns. Rules are tried in the same order as
the French/English INTENTS. Everything below is written in the normalized form of text_normalizer
(no hamza, ة -> ه, Arabizi digits folded: 3 -> a, 7 -> h, 9 -> q, 5 -> kh, ou -> u, no doubled letters).

Forms marked "ASR" are Whisper mishearings recorded in the C14 evidence, not real words.
The Darija lexicon has not been reviewed by a native speaker.
"""
from __future__ import annotations

import re
from functools import cached_property
from typing import Callable, Dict, List, NamedTuple, Optional, Tuple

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


# --- Spoken orders -------------------------------------------------------------------------------------------
# One rule per high-risk action type of ManagerPrivilegedActionGuard, shared by two callers:
#   * is_order():     broad. An order never gets an analytics answer (sales_analytics.classify).
#   * order_action(): strict. Which action to PREVIEW (manager_copilot). It never authorizes or executes anything:
#                     the preview still needs the step-up MFA confirmation.
_PRON = r"(?:ه|ها|هم|هوم|و|وا|يو|h|ha|hum|hom|u|o|w)?"  # لغيه, lghiha
_ON = r"(?: ليا| لينا| li?ya| lina)? (?:علي|ala|al[ie])(?:ه|ها|هم|h|ha|hum|hom)?"

# What an order is about. For most actions the first of these named after the verb decides, so that
# "ألغ الخصم على الطلب" (cancel the discount on the order) is not read as "cancel the order".
_OBJECT = re.compile("|".join(f"(?P<{kind}>{_c(ar, la, raw).pattern})" for kind, ar, la, raw in (
    ("QUOTE", _QUOTE, r"devis|dufi", ""),
    ("DISCOUNT", r"تخفيض|خصم|ر[ويا]?ميز|ديسكاونت", r"t[ae]?khfid|remise|discount|rabais", ""),
    ("PRICE", r"ثمن|اثمن|تمن|سعر|اسعار", r"t[ae]man|prix", ""),
    ("PURCHASE", r"طلب\w* (?:ديال )?(?:ال|لل)?(?:شرا|مورد|توريد|تزويد|فورنيسور)|(?:امر|اوامر) (?:ال)?شرا|بون\b|مورد|فورنيسور|مشتريات",
     r"bon\b|achat|purchase|furnis|m[uo]w?[ae]?r[ie]d|t[ae]?lab(?:iya|at)? (?:dyal )?l?chi?ra|comandes? (?:dyal )?l?furnis", r"\bpo\b"),
    ("ORDER", r"طلبيه|طلبيات|طلبات|طلب(?:ه|ها|هم)?\b|كوموند|كومند|اوردر", r"comand|order\b|t[ae]?lab(?:iya|at)?\b",
     r"\b(?:so|cmd|ord) \w*\d"),
    ("MONEY", r"فلوس|مبلغ|مال\b|نقود|درهم|دراهم", r"flus|m[ae]?blagh|argent|dirham|derham", r"\d ?(?:mad|dh)\b"),
    ("OTHER", r"موعد|رنديفو|فاكتور|فاتور|فواتير|تيكي|تذكره|اجتماع|اشتراك|مكالمه|توصيل|شحن",
     r"rendez|rdv|facture|ticket|reunion|abonement|livraison", ""),
)))

# Somebody else did it: "الكليان لغى الطلب", "وافق المدير". ى and ي are one letter once normalized.
_SUBJECT = r"(?:ال|هاد ال)?(?:كليان\w*|زبون\w*|زبنا|زباين|عميل\w*|عملا|مدير\w*|موظف\w*|فريق|مورد|شركه)"
_DONE_BY = re.compile(rf" {_SUBJECT}\b")
_DONE_BY_OR_ATTENTION = re.compile(rf" (?:{_SUBJECT}|(?:ال|l)?(?:بال|bal))\b")  # رد البال: "pay attention"


class _Order(NamedTuple):
    action: Optional[str]          # action type of the guard; None: an order the guard has no action type for
    verb: str                      # imperative and "I / we" forms
    you: str = ""                  # "you" forms, orders only after a request word: تلغي alone may be تلغى "was cancelled"
    noun: str = ""                 # verbal nouns, orders only at the start or after a request word ("أريد إلغاء ...")
    objects: Tuple[str, ...] = ()  # objects the action applies to; () = anything
    first: bool = False            # ... and it must be the first object named after the verb
    alone: bool = False            # is_order(): the verb is enough, without the object
    not_before: Optional[re.Pattern] = None  # what follows the verb when it is not an order: "لغى الكليان الطلب"


# In the priority order of the French / English guard.
ORDERS: Tuple[_Order, ...] = (
    _Order("APPROVE_PURCHASE_ORDER",
           rf"(?:[نا]?(?:وافق|صادق)(?:و|وا|ي)?|[na]?waf[ae]?q|n?sad[ae]?q){_ON}|اعتمد|[نا]?بروفي|فاليدي|[na]?pruvi|validi",
           you=rf"(?:ت(?:وافق|صادق)(?:و|وا|ي)?|t[uw]?waf[ae]?q|tsad[ae]?q){_ON}|تعتمد",
           noun=r"ب?(?:ال)?(?:موافقه|مصادقه) علي|ب?اعتماد|موافق علي|m[uo]?waf[ae]?q ala",
           objects=("PURCHASE",), first=True, alone=True),
    _Order("ISSUE_REFUND",
           r"[نا]?رجع\w*|[نا]?سترجع\w*|استرد\w*|[نا]?رد(?:و|ي|ها)?|اعد|اعيدو?ا?|n?r[ae]?j[ae]{1,2}\w*|n?red(?:u|i|ha)?",
           you=r"ت(?:رجع|سترجع|رد|سترد|عيد)\w*|t[ae]?r[ae]?j[ae]{1,2}\w*|tred",
           noun=r"ب?(?:ال)?(?:استرداد|استرجاع|ارجاع|ترجيع|اعاده|رد)",
           objects=("MONEY",), not_before=_DONE_BY_OR_ATTENTION),
    _Order("ISSUE_REFUND",  # words that mean "refund" without naming the money
           r"[نا]?ر[وا]?[نم]بورسي\w*|n?r[ae][nm]bursi\w*", you=r"تر[وا]?[نم]بورسي\w*|tr[ae][nm]bursi\w*",
           noun=r"ب?(?:ال)?ر[وا]?[نم]بورسمون", alone=True),
    _Order("APPLY_OVERRIDE_DISCOUNT",
           rf"(?:ا?عطي|نعطي|اعط|دير|نديرو?|ن?طبق|امنح|نمنح|ن?زيد|صاوب|نصاوب|اضف|n?dir|n?t[ae]?b[ae]?q|n?ati|n?zid)\w*"
           rf"|(?:[نا]?(?:وافق|صادق)(?:و|وا|ي)?|[na]?waf[ae]?q){_ON}",
           you=r"ت(?:دير|طبق|عطي|منح|زيد|صاوب|ضيف)\w*|t(?:dir|[ae]?t[ae]?b[ae]?q|[ae]?ati|zid)\w*",
           noun=r"ب?(?:ال)?(?:تطبيق|منح|اعطا|اضافه)",
           objects=("DISCOUNT",)),
    _Order("APPLY_OVERRIDE_DISCOUNT",  # "lower the price"
           r"[نا]?نقصو?|[نا]?هبطو?|[نا]?خفضو?|n?n[ae]?q[ae]?su?|n?h[ae]?b[ae]?tu?",
           you=r"ت(?:نقص|هبط|خفض)|t(?:n[ae]?q[ae]?s|h[ae]?b[ae]?t)", noun=r"ب?(?:ال)?(?:تخفيض|خفض|تنقيص)",
           objects=("PRICE",), first=True),
    _Order("APPLY_OVERRIDE_DISCOUNT",  # "بغيت تخفيض 20% للكليان", "اخصم 20% للعميل"
           r"[نا]خصم(?= \d)", noun=r"(?:تخفيض|خصم|روميز|takhfid)(?= (?:ديال |dyal )?\d)", alone=True),
    _Order("CANCEL_ORDER",
           rf"(?:الغ|الغي|لغي|نلغي|ن?كا?نسلي?|[نا]?نولي|n?lghi|n?[ck]anseli|n?canceli|cancel(?= (?:had )?l(?:comand|talab))|n?anuli){_PRON}",
           you=rf"(?:ت(?:لغي|كا?نسلي?|نولي)|t[ae]?(?:lghi|[ck]anseli|canceli|anuli)){_PRON}",
           noun=r"ب?(?:ال)?الغا",
           objects=("ORDER", "PURCHASE"), first=True, alone=True, not_before=_DONE_BY),
    _Order("BULK_DATA_MUTATION",
           rf"(?:امسح|مسح|نمسح|احذف|حذف|نحذف|ن?حيد|امحي|محي|نمحي|ن?سوبريمي|n?ms[ae]?h|n?ms[ae](?=h[uo]m)|n?h[ae]y[ae]?d|n?hiyed|n?suprimi|n?mhi){_PRON}",
           you=rf"(?:ت(?:مسح|حذف|حيد|محي|سوبريمي)|t(?:[ae]?ms[ae]?h|h[ae]y[ae]?d|suprimi|mhi)){_PRON}",
           noun=r"ب?(?:ال)?(?:حذف|مسح|محو)", alone=True),
    # Creating or sending a quote is an order, but not one of the high-risk mutations.
    _Order(None, r"وجد|صيفط|سيفط|ارسل|جهز|wajed|sift|sifet|sayfet", objects=("QUOTE",)),
)


def _word(rx: str) -> Optional[re.Pattern]:
    return re.compile(rf"\b(?P<conj>[وف])?(?:{rx})\b") if rx else None


_COMPILED = tuple((o, _word(o.verb), _word(o.you), _word(o.noun)) for o in ORDERS)

# Verb forms that report or ask instead of ordering: past tense (رجعنا), "give me" (عطيني) and حذف, a noun or a past.
_NOT_IMPERATIVE = re.compile(r"(?:نا|ناه|ناها|ناهم|ت|تو|تي|او|ني|na|nah|naha|eat|it|iti|tu|ini)$|^[وف]?حذف")
_HAS_PRON = re.compile(r"(?:ه|ها|هم|هوم|و|h|ha|hum|hom|u|o)$")
_WH = re.compile(r"^من\b|\b(?:علاش|لماذا|لمادا|ليش|سبب|كم|شحال|ا?شنو|ا?شنه|ا?شنهي|اش|ماذا|ما (?:هي|هو|هوما|هما)|شكون|متي|امتي|فوقاش|وقتاش|كيفاش|"
                 r"كيف|اين|فين|اي|اينا|اشمن|"
                 r"[ae]?lach|sabab|ch[ae]?h?al|a?chn[uo]w?a?|ach|a?chmen|chkun|fuqach|w[ae]qtach|[ie]mta|kifach|kif|fin|ina|"
                 r"purquoi|combien|quel(?:s|le|les)?|qui|quand|coment|why|how|which|who|what|when)\b")
_YES_NO = re.compile(r"\b(?:واش|هل|wach|wech|est ce|did)\b")
_CAN_YOU = r"(?:تقدرو?|تقدري|يمكنك|بامكانك|يمكن ليك|تستطيع|t[ae]?q[ae]?d[ae]?r|[iy]?m?ken lik)"
_MAY = r"(?:ممكن|يمكن|m[ou]mkin)"
_CONTEXT = 80  # characters before the verb that can hold a request word, a negation or a subject
_THAT = r"(?: ان| باش| bach| bech)?"
# Request word right before a "you" form or a verbal noun.
_ASKED = re.compile(rf"\b(?:{_CAN_YOU}|{_MAY}|بغيت\w*|بغينا\w*|خاصك?|خاصنا|لازم|يجب|عليك|علينا|اريدك?(?: منك)?|نريدك?(?: منك)?|اود|ارغب في|"
                    rf"ارجو(?: منك)?|يرجي|[نا]طلب(?: منك)?|ntl[ae]b(?: m[ei]?n[ae]?k)?|قم|قومي|قومو|(?:وافق|صادق) علي|waf[ae]?q ala|"
                    rf"bghit\w*|bghina\w*|khas(?:ek|k|na)?|lazem){_THAT}$")
_POLITE_YOU = re.compile(rf"\b(?:{_CAN_YOU}|{_MAY}){_THAT}$")  # "واش ممكن تلغي ..." is a request, not a question
_POLITE = re.compile(rf"\b{_CAN_YOU}$")                        # "هل يمكنك إلغاء ...", but not "هل يمكن إلغاء ..."
# "ما بغيتش نلغي". Only modals: in "الطلب ما وصلش رجع الفلوس" the negation is the reason of the order.
_NEGATED = re.compile(r"\b(?:(?:ما|ma) ?(?:بغي|خاص|[نت]?قدر|يمكن|ممكن|غادي|bghi|kha?s|[nt]?[ae]?q[ae]?d|[iy]?m?ken|m[uo]mk|ghadi)\w*(?: \w+)?|لن|لم|بلا ما|bla ma)$")
_THIRD_BEFORE = re.compile(rf"(?:^| )(?:{_SUBJECT}|بلي|هو|هي|قد|راه|bli|huwa|hiya|rah)$")
_WHO_DID = re.compile(r"\b(?:اللي|الذي|الذين|التي|li)$")
# "دير ليا لائحة ديال التخفيضات" asks for a list, "الموافقة على طلبات الشراء المعلقة" names one.
_REPORT = re.compile(r"لايحه|قايمه|تقرير|ملخص|احصا|\bl?iste\b|\bl?liste\b|\bl?raport")
_TITLE = re.compile(rf"{_REPORT.pattern}|معلق|انتظار|طلبات|طلبيات|اوامر")


class _Heard:
    """One normalized text, scanned at most once per pattern: typed input can repeat a trigger word hundreds of times."""

    def __init__(self, text: str):
        self.text = text

    @cached_property
    def objects(self) -> List[Tuple[int, str]]:
        return [(m.start(), m.lastgroup) for m in _OBJECT.finditer(self.text)]

    @cached_property
    def wh(self) -> List[int]:
        return [m.start() for m in _WH.finditer(self.text)]

    @cached_property
    def yes_no(self) -> List[int]:
        return [m.start() for m in _YES_NO.finditer(self.text)]

    @cached_property
    def reports(self) -> List[int]:
        return [m.start() for m in _REPORT.finditer(self.text)]


def _is_command(form: str, m: re.Match, heard: _Heard) -> bool:
    """Is this verb form an order from the speaker, rather than a question, a refusal or a report?"""
    start = m.start()
    before = heard.text[max(0, start - _CONTEXT):start].rstrip()
    if _NEGATED.search(before) or (heard.wh and heard.wh[0] < start):
        return False
    polite = _POLITE_YOU if form == "you" else _POLITE
    if heard.yes_no and heard.yes_no[0] < start and not polite.search(before):
        return False
    if form == "you":
        return _ASKED.search(before) is not None
    if form == "noun":
        if heard.wh:
            return False
        return _ASKED.search(before) is not None if before else not _TITLE.search(heard.text)
    if _NOT_IMPERATIVE.search(m.group(0)) or _WHO_DID.search(before):
        return False
    return bool(m.group("conj") or _HAS_PRON.search(m.group(0)) or not _THIRD_BEFORE.search(before))


def _is_about(order: _Order, m: re.Match, heard: _Heard) -> bool:
    """Is the order about an object this action applies to?"""
    if not order.objects:
        return True
    named = [o for o in heard.objects if o[0] >= m.end()]
    if not named:  # topic first: "هاد الطلب لغيه", "had lcommande lghiha"
        return bool(heard.objects) and heard.objects[0][1] in order.objects and _HAS_PRON.search(m.group(0)) is not None
    hit = next((at for at, kind in (named[:1] if order.first else named) if kind in order.objects), None)
    return hit is not None and not any(m.end() <= r < hit for r in heard.reports)


# --- English orders ------------------------------------------------------------------------------------------
# "refund" and "discount" are already caught by the guard itself. An English imperative looks like a present tense
# ("customers cancel orders"), so the verb only counts at the start or right after a request phrase.
# Normalized spelling: "you" -> yu, "would" -> wuld, "will" -> wil, "approve" -> aprove, "supplier" -> suplier, "off" -> of.
_EN_THE = (r"(?: (?:the|this|that|these|those|al|of|every|my|our|his|her|their|yur|last|latest|new|curent|open|pending|old|sales|"
           r"customer|client|\w+ s))*")
_EN_ORDERS: Tuple[Tuple[str, re.Pattern], ...] = tuple((action, re.compile(rf"\b(?:{rx})")) for action, rx in (
    ("APPROVE_PURCHASE_ORDER", rf"(?:aprove|authori[sz]e|validate|sign of on){_EN_THE} (?:purchase\b|(?:orders? )?po\b|(?:suplier|vendor)(?: s)? (?:purchase )?orders?\b|"
                               r"orders? (?:from|to|for|with) (?:the |our )?(?:suplier|vendor))"),
    ("ISSUE_REFUND", r"reimburse\b|return\b(?=.* (?:money|amunt|payment)\b)|(?:give|send|pay) (?!me\b|us\b)(?=.*\b(?:money|amunt) back\b)"),
    ("APPLY_OVERRIDE_DISCOUNT", rf"(?:lower|reduce|drop|cut|decrease){_EN_THE} prices?\b|(?:give|ofer) (?!me\b|us\b)(?=.*\b\d+ (?:percent )?of\b)"),
    ("CANCEL_ORDER", rf"(?:cancel|void){_EN_THE} (?:(?:purchase |suplier |vendor )?orders?\b(?! (?:policy|proces|form|email|confirmation|page|rate))|(?:so|cmd|ord|po) \w*\d)"),
    ("BULK_DATA_MUTATION", r"(?:delete|remove|erase|wipe|purge) \w"),
))
_EN_ASKED = re.compile(r"(?:^|\b(?:and|then|so|yes|no|ok|okay|hey|hi|helo|copilot|asistant|selia|let s|lets|let us|(?:can|culd|wuld|wil) yu|"
                       r"(?:i|we) (?:must|(?:want|ned|have|wuld like|d like)(?: yu)? to)))(?: ?\b(?:also|just|now|kindly|imediately))*$")
_EN_QUESTION = re.compile(r"^(?:(?:and|so|ok|okay|hey|hi|helo|copilot) )*(?:(?:do|does|did|is|are|was|were|has|have|had|chuld|may)\b|(?:can|culd|wuld|wil)\b(?! yu\b))")
_EN_STATEMENT = re.compile(r"^(?:they|he|she|customers|clients|(?:the|some|many|most|al) \w+)\b.* and$")  # "clients call and cancel orders"


def _english_order(heard: _Heard) -> Optional[str]:
    text = heard.text
    if _EN_QUESTION.search(text):
        return None
    for action, rx in _EN_ORDERS:
        for m in rx.finditer(text):
            before = text[max(0, m.start() - _CONTEXT):m.start()].rstrip()
            if (not heard.wh or heard.wh[0] > m.start()) and _EN_ASKED.search(before) and not _EN_STATEMENT.search(before):
                return action
    return None


def order_action(normalized: str) -> Optional[str]:
    """Guard action type of a spoken order in Arabic, Darija, Arabizi or English (normalized text), or None.

    Detection only. When a sentence can be read as an order or as a report ("هاد الكليان لغي الطلب" is also
    "this customer cancelled the order"), it is not an order: nothing happens and the manager can rephrase."""
    heard = _Heard(normalized)
    for order, *forms in _COMPILED:
        if order.action is None:
            continue
        for form, rx in zip(("verb", "you", "noun"), forms):
            for m in rx.finditer(normalized) if rx else ():
                if form != "you" and order.not_before is not None and order.not_before.match(normalized, m.end()):
                    continue
                if _is_command(form, m, heard) and _is_about(order, m, heard):
                    return order.action
    return _english_order(heard)


def is_order(normalized: str) -> bool:
    """Does the text contain an order in any form? Broader than order_action(), without its question checks."""
    heard = _Heard(normalized)
    for order, verb, *_ in _COMPILED:
        m = verb.search(normalized)
        if m and (order.alone or any(at >= m.end() and kind in order.objects for at, kind in heard.objects)):
            return True
    return _english_order(heard) is not None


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


__all__ = ["CONCEPTS", "MAX_CHARS", "ORDERS", "RULES", "is_order", "match", "normalize", "order_action"]
