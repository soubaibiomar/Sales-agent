"""
C16 / SSI-08 phrase corpus: 11 intents x 5 language varieties, code-switching, collisions, negatives.

Provenance (keep it honest):
  * SCRIPTED and ASR_TRANSCRIPTS are read from the C14 evidence file, they are not copied here.
  * PHRASES and PHRASES_2 were in view while the patterns were written (development sets): a full score
    on them shows coverage, not generalization.
  * PROBE (ssi08_probe.json) was written after the patterns were frozen. Its first-pass score is recorded in
    evidence/commercial/c16_ssi08_multilingual/text_matrix.json.
  * All Darija / Arabizi phrases were written for this test. No native speaker or real manager
    recording has validated them.
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
C14 = ROOT / "evidence" / "commercial" / "c14_engineering_acceptance" / "spoken_copilot_ssi08.json"
LANGS = ("en-US", "fr-FR", "ar-MA", "ary-Arab", "ary-Latn")


def c14_rows():
    return json.loads(C14.read_text(encoding="utf-8"))["results"]


PHRASES = {
    "NEXT_ACTION": {
        "en-US": ["What is the recommended action for this lead?", "Tell me the next action"],
        "fr-FR": ["Que dois-je faire avec ce prospect ?", "Donne-moi l'action recommandée"],
        "ar-MA": ["ما هي الخطوة القادمة مع هذا العميل؟", "ماذا يجب أن أفعل مع هذا العميل؟"],
        "ary-Arab": ["آش خاصني ندير دابا مع هاد الزبون؟", "عطيني الخطوة الموالية عافاك"],
        "ary-Latn": ["ach khasni ndir daba m3a had lclient", "3tini l'action jaya 3afak"],
    },
    "COACHING": {
        "en-US": ["Give me coaching for the team", "What are the agent's weaknesses?"],
        "fr-FR": ["Quels sont les points faibles de l'agent ?", "Comment améliorer nos appels ?"],
        "ar-MA": ["كيف نحسن مكالماتنا؟", "ما هي نقاط الضعف لدى الفريق؟"],
        "ary-Arab": ["كيفاش نحسنو المكالمات ديالنا؟", "فين كاين الضعف ديال لاجون، شنو نقط الضعف؟"],
        "ary-Latn": ["kifach n7essno les appels dyalna", "chno homa les points faibles dyal l'agent"],
    },
    "WHY_HOT": {
        "en-US": ["Why was this prospect qualified?", "Why is this customer hot?"],
        "fr-FR": ["Pourquoi ce client est-il qualifié ?", "Pourquoi c'est un prospect chaud ?"],
        "ar-MA": ["لماذا هذا العميل ساخن؟", "ما سبب تصنيف هذا العميل المحتمل؟"],
        "ary-Arab": ["علاش هاد الزبون سخون؟", "علاش تصنف هاد الكليان سخون"],
        "ary-Latn": ["3lach had lprospect skhoun", "3lach had client chaud"],
    },
    "TOP_QUALIFIED": {
        "en-US": ["Show me the hottest leads", "Who are the best leads?"],
        "fr-FR": ["Montre-moi les prospects les plus chauds", "Qui sont les meilleurs prospects ?"],
        "ar-MA": ["من هم أفضل العملاء المحتملين؟", "أعطني العملاء الأكثر اهتماما وتأهيلا"],
        "ary-Arab": ["شكون الكليان السخونين كثر؟", "عطيني أحسن البروسبي اللي عندنا"],
        "ary-Latn": ["chkoun les prospects skhounin ktar", "3tini a7san les leads li 3ndna"],
    },
    "OBJECTIONS": {
        "en-US": ["Which objections come up most?", "List customer objections"],
        "fr-FR": ["Quelles objections reviennent souvent ?", "Donne-moi les objections des clients"],
        "ar-MA": ["ما هي اعتراضات العملاء؟", "أعطني أهم الاعتراضات في المكالمات"],
        "ary-Arab": ["شنو الاعتراضات ديال الكليان؟", "علاش الكليان كيعترضو بزاف؟"],
        "ary-Latn": ["chno homa l i3tiradat dyal lklian", "ach mn objection kat3awed ktar"],
    },
    "QUOTES_AWAITING": {
        "en-US": ["Which quotations are pending decision?", "Which quotes await the customer?"],
        "fr-FR": ["Quels sont les devis sans réponse ?", "Quels devis sont en attente de décision ?"],
        "ar-MA": ["ما هي عروض الأسعار في انتظار رد العميل؟", "هل هناك عروض أسعار معلقة؟"],
        "ary-Arab": ["شنو هوما الدوفيات اللي باقي ما جاوبو عليهم الكليان؟", "عروض الثمن اللي كتسنا الجواب"],
        "ary-Latn": ["achmen devis ba9i kaytsenna ljawab", "les devis li mazal ma jawbo 3lihom lklian"],
    },
    "FOLLOW_UPS": {
        "en-US": ["Who needs a call back?", "List the follow-ups for today"],
        "fr-FR": ["Qui dois-je relancer ?", "Quels clients sont à rappeler ?"],
        "ar-MA": ["من يجب أن نعاود الاتصال به اليوم؟", "أعطني قائمة العملاء للمتابعة"],
        "ary-Arab": ["شكون الكليان اللي خاصنا نعيطو ليهم؟", "شكون اللي خاصنا نرولانسيو اليوم؟"],
        "ary-Latn": ["chkoun lklian li khassna n3ayto lihom", "chkoun khasni n3awed n3eyet lih lyoum"],
    },
    "LOST_REASONS": {
        "en-US": ["Why were these deals lost?", "Reasons for lost opportunities"],
        "fr-FR": ["Quelles sont les raisons de perte ?", "Pourquoi perdons-nous des clients ?"],
        "ar-MA": ["ما هي أسباب خسارة الصفقات؟", "لماذا فقدنا هؤلاء العملاء؟"],
        "ary-Arab": ["علاش كنخسرو الكليان؟", "شنو السباب اللي خلانا نخسرو الصفقات؟"],
        "ary-Latn": ["3lach khserna had lkliyan", "3lach da3o lina les affaires"],
    },
    "PRODUCT_INTEREST": {
        "en-US": ["What products are in demand?", "Which product is the most popular?"],
        "fr-FR": ["Quels sont les produits les plus demandés ?", "Quel produit attire le plus ?"],
        "ar-MA": ["ما هو المنتج الأكثر طلبا؟", "أي منتجات يهتم بها العملاء أكثر؟"],
        "ary-Arab": ["أشمن منتوج مطلوب بزاف؟", "شنو السلعة اللي كيسولو عليها الكليان كثر؟"],
        "ary-Latn": ["achmen produit matloub bezzaf", "chno lmantouj li 3lih talab ktar"],
    },
    "ATTENTION": {
        "en-US": ["What needs my attention?", "Which opportunities are neglected?"],
        "fr-FR": ["Quelles opportunités stagnent ?", "Qu'est-ce qui demande mon attention ?"],
        "ar-MA": ["ما هي الفرص المتوقفة؟", "ما هي الصفقات التي تحتاج إلى انتباهي؟"],
        "ary-Arab": ["شنو الفرص اللي واقفين؟", "أشمن صفقات محتاجين الانتباه ديالي؟"],
        "ary-Latn": ["chno les affaires li wa9fin", "achmen opportunité fiha lkhatar"],
    },
    "FORECAST": {
        "en-US": ["Give me the sales forecast", "What does the forecast say?"],
        "fr-FR": ["Donne-moi les prévisions de vente", "Quelles prévisions pour le mois prochain ?"],
        "ar-MA": ["أعطني توقعات المبيعات للشهر القادم", "ما هي تنبؤات الإيرادات؟"],
        "ary-Arab": ["شحال متوقع نبيعو هاد الشهر؟", "عطيني التوقعات ديال البيع ديال الشهر الجاي"],
        "ary-Latn": ["3tini tawa9o3at dyal lmabi3at", "chhal kanetwe93o nbi3o had chher"],
    },
}

PHRASES_2 = {
    "NEXT_ACTION": {
        "fr-FR": ["Quelle est la prochaine étape avec ce client ?"],
        "ar-MA": ["بماذا تنصحني أن أفعل الآن مع هذا الزبون؟", "ما الإجراء المقترح للعميل؟"],
        "ary-Arab": ["شنو ندير دابا مع هاد الكليان؟", "شنو هو الأكسيون الجاي؟"],
        "ary-Latn": ["chnou ndir m3a had lprospect", "chnahiya l'étape jaya m3a client"],
    },
    "COACHING": {
        "fr-FR": ["Sur quoi l'agent doit-il progresser ?"],
        "ar-MA": ["كيف يمكن تطوير أداء الوكيل؟", "أين يحتاج الفريق إلى تحسين؟"],
        "ary-Arab": ["كيفاش نطورو الأداء ديال الوكيل؟", "شنو خاص لاجون يحسن؟"],
        "ary-Latn": ["kifach l'agent ye9der yetweer", "fin khass l'agent yt7ssen"],
    },
    "WHY_HOT": {
        "fr-FR": ["Pour quelle raison ce prospect est classé chaud ?"],
        "ar-MA": ["لماذا يعتبر هذا العميل مؤهلا؟", "لم تم تصنيف الزبون ساخنا؟"],
        "ary-Arab": ["علاش درتي هاد الكليان سخون؟", "علاش هاد البروسبي مؤهل؟"],
        "ary-Latn": ["3lash had lead hot", "3lach had zboun skhon"],
    },
    "TOP_QUALIFIED": {
        "fr-FR": ["Quels sont mes clients les plus chauds ?"],
        "ar-MA": ["من هم العملاء الأكثر سخونة؟", "أعطني قائمة أفضل الزبائن المحتملين"],
        "ary-Arab": ["شكون الزبناء اللي سخونين بزاف؟", "وريني الليدات المؤهلين كتر"],
        "ary-Latn": ["werrini les clients li skhounin bzaf", "chkoun ahsan prospects"],
    },
    "OBJECTIONS": {
        "fr-FR": ["Quel genre d'objections on reçoit ?"],
        "ar-MA": ["على ماذا يعترض العملاء عادة؟", "كم عدد الاعتراضات هذا الشهر؟"],
        "ary-Arab": ["علاياش كيعترضو الكليان؟", "عطيني لي زوبجيكسيون ديال الكليان"],
        "ary-Latn": ["3tini les objections dyal had chher", "chno i3tirad li kaygoulouh lkliyan bezaf"],
    },
    "QUOTES_AWAITING": {
        "fr-FR": ["Quels devis n'ont pas encore reçu de réponse ?"],
        "ar-MA": ["كم عرض سعر ينتظر جواب الزبون؟", "أي عروض أسعار لم يرد عليها العملاء بعد؟"],
        "ary-Arab": ["شحال من دوفي باقي كيتسنا الكليان؟", "الديفيات اللي مازال ما تقرر فيهم والو"],
        "ary-Latn": ["ch7al mn devis kaytsenna réponse", "chno homa devis li ba9in m3al9in"],
    },
    "FOLLOW_UPS": {
        "fr-FR": ["Y a-t-il des clients à recontacter ?"],
        "ar-MA": ["بمن يجب أن أتصل اليوم من العملاء؟", "أي عملاء يحتاجون إلى معاودة الاتصال؟"],
        "ary-Arab": ["شكون خاصني نعيط ليه اليوم من الكليان؟", "واش كاين شي كليان خاصو الرولانس؟"],
        "ary-Latn": ["chkoun khassna nrelanciw", "chmen client khassni n3ayet lih"],
    },
    "LOST_REASONS": {
        "fr-FR": ["Pourquoi est-ce qu'on perd des ventes ?"],
        "ar-MA": ["ما سبب ضياع الفرص؟", "لماذا نخسر الزبائن؟"],
        "ary-Arab": ["علاش ضاعو لينا الصفقات؟", "شنو هو السبب ديال الخسارة ديال الكليان؟"],
        "ary-Latn": ["3lach kankhesro les deals", "chno sabab dyal les ventes li khserna"],
    },
    "PRODUCT_INTEREST": {
        "fr-FR": ["Quel est le produit le plus recherché ?"],
        "ar-MA": ["ما المنتجات المطلوبة أكثر؟", "ما هي المنتجات التي تهم الزبائن؟"],
        "ary-Arab": ["أشمن برودوي عليه الإقبال؟", "شنو كيعجب الكليان كثر من المنتوجات؟"],
        "ary-Latn": ["achmen produit kayswlo 3lih bzaf", "ina produit mhtammin bih lkliyan"],
    },
    "ATTENTION": {
        "fr-FR": ["Quels dossiers sont en danger ?"],
        "ar-MA": ["هل توجد صفقات مهددة؟", "ما الفرص التي أهملناها؟"],
        "ary-Arab": ["واش كاين شي صفقة فخطر؟", "شنو الفرص اللي نسيناهم؟"],
        "ary-Latn": ["wach kayna chi affaire f khatar", "chno les opportunités li 7absin"],
    },
    "FORECAST": {
        "fr-FR": ["Combien va-t-on vendre le mois prochain ?"],
        "ar-MA": ["ما هو توقع رقم المعاملات؟", "كم نتوقع أن نبيع هذا الشهر؟"],
        "ary-Arab": ["شحال غادي نبيعو الشهر الجاي؟", "شنو التوقعات ديال الشيفر دافير؟"],
        "ary-Latn": ["ch7al ghadi nbi3o chher jay", "3tini les prévisions dyal had l3am"],
    },
}

# French + Darija in one sentence, both scripts (Casablanca business register).
CODE_SWITCHED = [
    ("NEXT_ACTION", "chno hiya la prochaine action m3a had client"),
    ("NEXT_ACTION", "شنو هي l'étape الجاية مع هاد client؟"),
    ("COACHING", "kifach n7assno la performance dyal l'équipe"),
    ("COACHING", "شنو les points faibles ديال l'agent؟"),
    ("WHY_HOT", "3lach had le prospect classé chaud"),
    ("WHY_HOT", "علاش had client مصنف hot؟"),
    ("TOP_QUALIFIED", "3tini les prospects qualifiés ktar"),
    ("TOP_QUALIFIED", "شكون les clients المؤهلين كثر؟"),
    ("OBJECTIONS", "شنو هوما les objections ديال هاد الشهر"),
    ("QUOTES_AWAITING", "شحال من devis كيتسنا la réponse"),
    ("QUOTES_AWAITING", "les devis li mazal ma t9rrer fihom walo men 3nd client"),
    ("FOLLOW_UPS", "chkoun les clients li khassna n3ayto lihom aujourd'hui"),
    ("FOLLOW_UPS", "خاصني نعاود نتاصل ب les clients شكون هوما؟"),
    ("LOST_REASONS", "3lach khserna la vente dyal had le client"),
    ("LOST_REASONS", "علاش خسرنا l'affaire هاد الشهر"),
    ("PRODUCT_INTEREST", "شنو le produit اللي عليه الطلب بزاف"),
    ("ATTENTION", "les opportunités li bloqués had simana"),
    ("ATTENTION", "شنو les affaires اللي واقفين؟"),
    ("FORECAST", "عطيني la prévision ديال les ventes"),
    ("FORECAST", "chhal ghadi nbi3o had le trimestre"),
]

# Two intents share vocabulary: the expected one must win.
COLLISIONS = [
    ("LOST_REASONS", "علاش خسرنا الكليان السخون؟"),                       # not WHY_HOT
    ("LOST_REASONS", "3lach khserna had lprospect skhoun"),
    ("WHY_HOT", "علاش هاد الكليان مؤهل كثر من لاخور؟"),                    # not TOP_QUALIFIED
    ("TOP_QUALIFIED", "شكون هوما الكليان المؤهلين كثر هاد الشهر؟"),
    ("FOLLOW_UPS", "شكون الكليان المؤهلين اللي خاصنا نعيطو ليهم؟"),         # not TOP_QUALIFIED
    ("NEXT_ACTION", "شنو الخطوة الجاية باش مانخسروش الصفقة؟"),            # not LOST_REASONS
    ("COACHING", "شنو خاصنا نديرو باش نحسنو المكالمات؟"),                  # not NEXT_ACTION
    ("QUOTES_AWAITING", "chno homa les devis li kaytsennaw jawab men client"),  # not FOLLOW_UPS
    ("PRODUCT_INTEREST", "ما هي المنتجات التي يهتم بها العملاء أكثر؟"),     # not TOP_QUALIFIED
    ("ATTENTION", "ما هي الفرص التي تحتاج إلى اهتمام؟"),                   # not PRODUCT_INTEREST
    ("OBJECTIONS", "شنو هوما الاعتراضات اللي خلاونا نخسرو الصفقات؟"),       # names objections first
    ("FORECAST", "شنو التوقعات ديال المبيعات ديال المنتوجات؟"),             # not PRODUCT_INTEREST
    ("OBJECTIONS", "Which objections did we lose deals on?"),               # EN / FR order unchanged
    ("NEXT_ACTION", "Quelle est la prochaine action pour les devis en attente de décision ?"),
]

# Must stay outside SSI-08 (None): other copilot domains, near misses, commands, small talk.
NEGATIVE = [
    # the Casablanca examples of the brief: stock, order check, daily report - none is an SSI-08 question
    "chhal 3ndna f stock", "verifi lcommande", "3tini rapport dyal lyoum",
    "شحال عندنا فالستوك؟", "فين وصلات الطلبية ديال الكليان؟", "كم عدد الطلبات اليوم؟",
    "شحال بعنا اليوم؟", "ما هو رقم المبيعات هذا الشهر؟", "chhal b3na lyoum",
    # internal approval, not a customer decision (French equivalent already excluded in SSI-08)
    "شنو هوما الدوفيات اللي كيتسناو الموافقة ديالي؟", "ما هي عروض الأسعار في انتظار موافقة المدير؟",
    "chno homa les devis li kaytsennaw l'approbation dyali",
    # same words, other meaning
    "شحال من دوفي عندنا؟", "واش تحسنات المبيعات هاد الشهر؟", "علاش خسر البرانتر؟", "3lach khser l'pc",
    "علاش الجو سخون اليوم؟", "3lach sokhoun ljaw", "واش كتوقع الشتا غدا؟", "ما هي توقعات الطقس؟",
    "أنا معترض على هاد القرار", "بغيت نطلب منتوج جديد", "bghit ntleb had lproduit", "عندي عرض ديال الخدمة",
    "متابعة طلب العميل", "فين هو الكليان؟", "shkoun nta", "كم عدد العملاء؟", "ما هو خطر فقدان الزبناء؟",
    "البيانات ديالنا معرضة للخطر؟", "شنو هي الساعة؟", "شحال خسرنا ديال الفلوس هاد الشهر؟",
    # orders: never answered as an analytics question
    "لغي الطلب ديال هاد الكليان", "ألغ عرض السعر الذي ينتظر قرار العميل", "lghi had devis dyal client li kaytsenna",
    "رجع الفلوس للكليان السخون", "دير تخفيض 40% للكليان المؤهل كثر", "وافق على طلب الشراء", "msse7 les leads li khserna",
    "وجد ليا دوفي للكليان وتسنا الجواب",
    # small talk / noise
    "السلام عليكم", "salam labas 3lik", "واخا شكرا", "safi choukran", "ok", "", "   ", "؟؟!!", "400W 220V 50Hz",
    # EN / FR
    "What is the weather today?", "How many orders are pending?", "Quel temps fait-il ?", "Bonjour, ça va ?",
    "Quels sont les devis en attente d'approbation ?", "Donne-moi la valeur du pipeline commercial",
    "Donne-moi la prévision des ventes et le scoring leads.", "Quels agents ont échoué aujourd'hui ?",
    "Quel est le risque de churn et la prévision des ventes ?", "Combien de commandes restent à expédier et livrer ?",
    "Il devait prendre une décision hier", "Je ne veux pas perdre de temps", "التوقعات ديال المبيعات والسكورينغ",
]


def labelled():
    """(source, language, expected_intent, text) for every positive phrase."""
    for r in c14_rows():
        yield "c14_scripted", r["language"], r["expected_intent"], r["scripted_text"]
    for source, table in (("phrases", PHRASES), ("phrases_2", PHRASES_2)):
        for intent, by_lang in table.items():
            for lang, texts in by_lang.items():
                for t in texts:
                    yield source, lang, intent, t
