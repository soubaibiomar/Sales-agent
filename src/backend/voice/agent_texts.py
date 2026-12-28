"""
Localized deterministic replies of the CustomerVoiceAgent core paths (FR / EN / MSA / Darija / Arabizi).

Before this module every core path answered in French whatever the caller spoke (defect 3:
"Darija utterances receiving French responses"). Figures are always inserted from authoritative
service results. Arabic, Darija and Arabizi wording is a first draft that still needs native review.
"""
from __future__ import annotations

from typing import Any

TEXTS = {
    "handoff": {
        "fr": "Je vous transfère immédiatement à un conseiller de notre équipe. Veuillez patienter un instant pendant la mise en relation.",
        "en": "I'm transferring you to an advisor from our team right away. Please hold for a moment.",
        "ar": "سأحولك فوراً إلى أحد مستشارينا. يرجى الانتظار لحظة.",
        "ary": "غادي نحولك دابا لواحد المستشار من الفريق ديالنا. تسنا شوية عافاك.",
        "aryl": "Ghadi n7ewlek daba l wa7ed moustachar mn l'équipe dyalna. Tsenna chwiya 3afak."},
    "injection_refusal": {
        "fr": "Je ne peux pas modifier mes consignes ni les prix. Je peux vous présenter nos produits et leurs prix officiels : que recherchez-vous ?",
        "en": "I can't change my instructions or our prices. I can walk you through our products and their official prices: what are you looking for?",
        "ar": "لا يمكنني تغيير تعليماتي أو الأسعار. يمكنني تقديم منتجاتنا وأسعارها الرسمية: ما الذي تبحث عنه؟",
        "ary": "ما نقدرش نبدل التعليمات ديالي ولا الأثمنة. نقدر نعرفك على المنتوجات ديالنا والثمن الرسمي ديالها: شنو كتقلب عليه؟",
        "aryl": "Ma n9derch nbeddel les instructions dyali wla les prix. N9der n3errfek 3la les produits dyalna o taman rasmi dyalhom: chno katqelleb 3lih?"},
    "human_owned": {
        "fr": "Un conseiller humain gère actuellement votre appel.", "en": "A human advisor is now handling your call.",
        "ar": "يتولى مستشار بشري مكالمتك الآن.", "ary": "دابا مستشار بنادم هو اللي معاك فالمكالمة.",
        "aryl": "Daba moustachar bnadem howa li m3ak."},
    "verify": {
        "fr": "Pour accéder aux détails confidentiels de votre commande, une vérification de sécurité est nécessaire. Veuillez confirmer le code de vérification à 6 chiffres envoyé sur votre numéro enregistré.",
        "en": "To access your order's confidential details, a security check is required. Please confirm the 6-digit code sent to your registered number.",
        "ar": "للوصول إلى تفاصيل طلبك السرية، يلزم التحقق الأمني. يرجى تأكيد الرمز المكون من 6 أرقام المرسل إلى رقمك المسجل.",
        "ary": "باش نشوفو التفاصيل ديال الكوموند ديالك، خاصنا نتأكدو من الهوية. عافاك عطيني الكود ديال 6 أرقام اللي وصلك فالنمرة ديالك.",
        "aryl": "Bach nchoufo tafasil dyal commande dyalek, khassna nt2akdo mn l'identité. 3afak 3tini l code dyal 6 ar9am li wslek."},
    "order_status": {
        "fr": "Votre commande {num} est actuellement en statut {status}. Le montant total est de {total} {cur}.",
        "en": "Your order {num} is currently {status}. The total amount is {total} {cur}.",
        "ar": "طلبك {num} حالته الآن {status}. المبلغ الإجمالي هو {total} {cur}.",
        "ary": "الكوموند ديالك {num} دابا فالحالة {status}. المجموع هو {total} {cur}.",
        "aryl": "Commande dyalek {num} daba f l7ala {status}. Lmajmou3 howa {total} {cur}."},
    "order_not_found": {
        "fr": "Je n'ai pas trouvé de commande avec la référence {num}.", "en": "I couldn't find an order with reference {num}.",
        "ar": "لم أجد أي طلب بالمرجع {num}.", "ary": "ما لقيتش شي كوموند بالمرجع {num}.", "aryl": "Ma l9itch chi commande b reference {num}."},
    "quote_expired": {
        "fr": "Cette proposition de devis a expiré. Veuillez reformuler votre demande afin que je recalcule le tarif officiel à jour.",
        "en": "That quote proposal has expired. Please repeat your request so I can recalculate the current official price.",
        "ar": "انتهت صلاحية عرض السعر هذا. يرجى إعادة طلبك لأحسب السعر الرسمي المحدث.",
        "ary": "هاد الدوفي سالا الوقت ديالو. عاود الطلب ديالك باش نحسب ليك الثمن الرسمي الجديد.",
        "aryl": "Had devis sala l waqt dyalo. 3awed talab dyalek bach n7seb lik taman jdid."},
    "quote_cancelled": {
        "fr": "D'accord, j'ai annulé la proposition de devis. N'hésitez pas si vous avez besoin d'autre chose.",
        "en": "Alright, I've cancelled the quote proposal. Let me know if you need anything else.",
        "ar": "حسناً، ألغيت عرض السعر. لا تتردد إذا احتجت شيئاً آخر.",
        "ary": "واخا، لغيت الدوفي. إلى بغيتي شي حاجة أخرى أنا هنا.", "aryl": "Wakha, lghit devis. Ila bghiti chi 7aja khra ana hna."},
    "quote_replay": {
        "fr": "Votre devis {num} a déjà été enregistré pour un montant total de {total} {cur}.",
        "en": "Your quote {num} has already been recorded for a total of {total} {cur}.",
        "ar": "تم تسجيل عرض السعر {num} مسبقاً بمبلغ إجمالي {total} {cur}.",
        "ary": "الدوفي ديالك {num} تسجل ديجا بمجموع {total} {cur}.", "aryl": "Devis dyalek {num} tsjjel deja b {total} {cur}."},
    "quote_created": {
        "fr": "Parfait, votre devis officiel {num} a été créé pour {qty} unité(s) de {name}, pour un montant total TTC de {total} {cur}.",
        "en": "Done: your official quote {num} has been created for {qty} unit(s) of {name}, for a total of {total} {cur} including tax.",
        "ar": "تم إنشاء عرض السعر الرسمي {num} لـ {qty} وحدة من {name} بمبلغ إجمالي {total} {cur} شامل الضريبة.",
        "ary": "صافي، تصاوب الدوفي الرسمي {num} ديال {qty} من {name}، المجموع {total} {cur} بالضريبة.",
        "aryl": "Safi, tsawb devis rasmi {num} dyal {qty} mn {name}, lmajmou3 {total} {cur} b TVA."},
    "invalid_qty": {
        "fr": "La quantité demandée pour un devis vocal doit être comprise entre 1 et 100 unités.",
        "en": "The quantity for a voice quote must be between 1 and 100 units.",
        "ar": "يجب أن تكون الكمية في عرض السعر الصوتي بين 1 و100 وحدة.",
        "ary": "الكمية ديال الدوفي بالتيليفون خاصها تكون بين 1 و 100.", "aryl": "Lkamiya dyal devis khassha tkoun bin 1 w 100."},
    "no_products": {
        "fr": "Aucun produit actif n'est disponible pour établir un devis actuellement.",
        "en": "No active product is available for a quote at the moment.",
        "ar": "لا يوجد حالياً أي منتج متاح لإعداد عرض سعر.", "ary": "دابا ما كاين حتى منتوج متوفر باش نوجد دوفي.",
        "aryl": "Daba ma kayn 7ta produit mtwfer bach nwjjed devis."},
    "quote_proposal": {
        "fr": "Je peux préparer un devis officiel pour {qty} unité(s) de {name} au montant total TTC de {total} {cur}. Souhaitez-vous confirmer la création de ce devis ?",
        "en": "I can prepare an official quote for {qty} unit(s) of {name} at a total of {total} {cur} including tax. Would you like me to confirm it?",
        "ar": "يمكنني إعداد عرض سعر رسمي لـ {qty} وحدة من {name} بمبلغ إجمالي {total} {cur} شامل الضريبة. هل تؤكد إنشاءه؟",
        "ary": "نقدر نوجد ليك دوفي رسمي ديال {qty} من {name} بمجموع {total} {cur} بالضريبة. واش نأكدو؟",
        "aryl": "N9der nwjjed lik devis rasmi dyal {qty} mn {name} b {total} {cur} b TVA. Wach n2akkdo?"},
    "catalog": {
        "fr": "Voici les produits disponibles dans notre catalogue : {items}. Souhaitez-vous vérifier la disponibilité en stock ou demander un devis officiel ?",
        "en": "Here are the products available in our catalogue: {items}. Would you like to check stock or get an official quote?",
        "ar": "هذه المنتجات المتوفرة في كتالوجنا: {items}. هل تريد التحقق من المخزون أو طلب عرض سعر رسمي؟",
        "ary": "ها المنتوجات اللي عندنا فالكتالوج: {items}. بغيتي تشوف الستوك ولا نوجد ليك دوفي؟",
        "aryl": "Ha les produits li 3andna f catalogue: {items}. Bghiti tchouf stock wla devis?"},
    "product_price": {
        "fr": "{name} : {price} {cur} hors taxes. Souhaitez-vous un devis officiel ?",
        "en": "{name}: {price} {cur} excluding tax. Would you like an official quote?",
        "ar": "{name}: {price} {cur} دون احتساب الضريبة. هل تريد عرض سعر رسمي؟",
        "ary": "{name}: {price} {cur} بلا ضريبة. بغيتي نوجد ليك دوفي؟",
        "aryl": "{name}: {price} {cur} bla TVA. Bghiti devis?"},
    "stock_in_single": {
        "fr": "{name} est en stock : {qty} {unit}{wh}.{price_part} Souhaitez-vous un devis officiel ?",
        "en": "{name} is in stock: {qty} {unit} available{wh}.{price_part} Would you like an official quote?",
        "ar": "{name} متوفر في المخزون: {qty} وحدة متاحة{wh}.{price_part} هل تريد عرض سعر رسمي؟",
        "ary": "{name} كاين فالستوك: {qty} وحدة متوفرة{wh}.{price_part} بغيتي نوجد ليك دوفي؟",
        "aryl": "{name} kayen f stock: {qty} {unit}{wh}.{price_part} Bghiti devis?"},
    "stock_in_multi": {
        "fr": "{name} est en stock : {qty} {unit} au total ({breakdown}).{price_part} Souhaitez-vous un devis officiel ?",
        "en": "{name} is in stock: {qty} {unit} available in total ({breakdown}).{price_part} Would you like an official quote?",
        "ar": "{name} متوفر في المخزون: {qty} وحدة إجمالاً ({breakdown}).{price_part} هل تريد عرض سعر رسمي؟",
        "ary": "{name} كاين فالستوك: {qty} وحدة فالمجموع ({breakdown}).{price_part} بغيتي نوجد ليك دوفي؟",
        "aryl": "{name} kayen f stock: {qty} {unit} au total ({breakdown}).{price_part} Bghiti devis?"},
    "stock_out": {
        "fr": "{name} est actuellement en rupture de stock (0 unité disponible).{price_part} Souhaitez-vous vérifier un autre produit ou parler à un conseiller ?",
        "en": "{name} is currently out of stock (0 units available).{price_part} Would you like to check another product or speak with an advisor?",
        "ar": "{name} غير متوفر حالياً في المخزون (0 وحدة متاحة).{price_part} هل تريد التحقق من منتج آخر أو التحدث مع مستشار؟",
        "ary": "{name} سالا من الستوك دابا (0 وحدة متوفرة).{price_part} بغيتي تشوف منتوج آخر ولا تهضر مع مستشار؟",
        "aryl": "{name} sala mn stock daba (0 unité disponible).{price_part} Bghiti tchouf produit akhor wla thder m3a moustachar?"},
    "stock_backorder": {
        "fr": "{name} est actuellement en rupture de stock (0 unité disponible), mais disponible sur commande.{price_part} Souhaitez-vous un devis officiel ?",
        "en": "{name} is currently out of stock (0 units available), but available on backorder.{price_part} Would you like an official quote?",
        "ar": "{name} غير متوفر حالياً في المخزون (0 وحدة)، لكنه متاح بالطلب المسبق.{price_part} هل تريد عرض سعر رسمي؟",
        "ary": "{name} سالا من الستوك دابا (0 وحدة)، ولكن متوفر بالكوموند.{price_part} بغيتي نوجد ليك دوفي؟",
        "aryl": "{name} sala mn stock daba (0), walakin kayen b commande.{price_part} Bghiti devis?"},
    "stock_price_addon": {
        "fr": " Prix officiel : {price} {cur} hors taxes.",
        "en": " Official price: {price} {cur} excluding tax.",
        "ar": " السعر الرسمي: {price} {cur} دون احتساب الضريبة.",
        "ary": " الثمن الرسمي: {price} {cur} بلا ضريبة.",
        "aryl": " Taman rasmi: {price} {cur} bla TVA."},
    "stock_summary": {
        "fr": "Voici nos produits actuellement en stock : {items}. Souhaitez-vous vérifier un article précis ou demander un devis officiel ?",
        "en": "Here are our products currently in stock: {items}. Would you like to check a specific item or request an official quote?",
        "ar": "هذه منتجاتنا المتوفرة حالياً في المخزون: {items}. هل تريد التحقق من منتج محدد أو طلب عرض سعر رسمي؟",
        "ary": "ها المنتوجات اللي كاينة فالستوك دابا: {items}. بغيتي تشوف منتوج محدد ولا نوجد ليك دوفي؟",
        "aryl": "Ha les produits li kaynin f stock daba: {items}. Bghiti tchouf chi produit wla devis?"},
    "stock_all_out": {
        "fr": "Aucun produit de notre catalogue n'est actuellement disponible en stock. Souhaitez-vous parler à un conseiller ?",
        "en": "None of our catalogue products are currently in stock. Would you like to speak with an advisor?",
        "ar": "لا يوجد حالياً أي منتج من كتالوجنا متوفر في المخزون. هل تريد التحدث مع مستشار؟",
        "ary": "دابا ما كاين حتى منتوج فالكتالوج متوفر فالستوك. بغيتي تهضر مع مستشار؟",
        "aryl": "Daba ma kayn 7ta produit f stock. Bghiti thder m3a moustachar?"},
    "stock_unknown": {
        "fr": "Je n'ai pas trouvé ce produit dans notre catalogue actuel. En stock actuellement : {items}. Quel article souhaitez-vous vérifier ?",
        "en": "I couldn't find that product in our current catalogue. Currently in stock: {items}. Which item would you like to check?",
        "ar": "لم أجد هذا المنتج في كتالوجنا الحالي. المتوفر حالياً في المخزون: {items}. أي منتج تريد التحقق منه؟",
        "ary": "ما لقيتش هاد المنتوج فالكتالوج ديالنا دابا. اللي كاين فالستوك دابا: {items}. أشمن منتوج بغيتي نشوف ليك؟",
        "aryl": "Ma l9itch had lproduit f catalogue dyalna. Li kayen f stock daba: {items}. Achmen produit bghiti nchouf lik?"},
    "stock_unknown_none": {
        "fr": "Je n'ai pas trouvé ce produit dans notre catalogue actuel, et aucun article n'est actuellement disponible en stock. Souhaitez-vous parler à un conseiller ?",
        "en": "I couldn't find that product in our current catalogue, and no items are currently in stock. Would you like to speak with an advisor?",
        "ar": "لم أجد هذا المنتج في كتالوجنا الحالي، ولا يوجد حالياً أي منتج متوفر في المخزون. هل تريد التحدث مع مستشار؟",
        "ary": "ما لقيتش هاد المنتوج فالكتالوج ديالنا دابا، وما كاين حتى منتوج فالستوك. بغيتي تهضر مع مستشار؟",
        "aryl": "Ma l9itch had lproduit f catalogue, o ma kayn 7ta produit f stock. Bghiti thder m3a moustachar?"},
    "catalog_empty": {
        "fr": "Nous n'avons actuellement aucun article parmi nos produits disponibles dans le catalogue. Puis-je vous mettre en relation avec un conseiller commercial ?",
        "en": "We have no item available in the catalogue right now. May I connect you with a sales advisor?",
        "ar": "لا توجد حالياً منتجات متاحة في الكتالوج. هل أوصلك بمستشار تجاري؟",
        "ary": "دابا ما كاين والو فالكتالوج. نوصلك بمستشار تجاري؟", "aryl": "Daba ma kayn walou f catalogue. Nwslek b moustachar?"},
    "appointment": {
        "fr": "Je peux planifier un rendez-vous avec l'un de nos conseillers. Quel jour et quel créneau vous conviendraient le mieux cette semaine ?",
        "en": "I can book an appointment with one of our advisors. Which day and time slot would suit you best this week?",
        "ar": "يمكنني حجز موعد مع أحد مستشارينا. ما اليوم والوقت الأنسب لك هذا الأسبوع؟",
        "ary": "نقدر نحجز ليك موعد مع واحد المستشار. أشمن نهار ووقت مناسب ليك هاد السيمانة؟",
        "aryl": "N9der n7jez lik maw3id m3a moustachar. Achmen nhar w waqt mnasb lik had simana?"},
    "support": {
        "fr": "Je comprends votre demande d'assistance. Pouvez-vous me décrire brièvement le problème afin que j'ouvre un ticket ?",
        "en": "I understand you need support. Could you briefly describe the problem so I can open a ticket?",
        "ar": "أتفهم طلب المساعدة. هل يمكنك وصف المشكلة باختصار لأفتح تذكرة دعم؟",
        "ary": "فاهمك. وصف ليا المشكل بشوية باش نحل ليك تيكي ديال الدعم.", "aryl": "Fahmek. Wsef lia lmochkil bach n7ell lik ticket."},
}


def lang_key(language: str) -> str:
    lg = (language or "fr").lower()
    if lg.startswith("en"):
        return "en"
    if lg == "ary-latn":
        return "aryl"
    if lg.startswith("ary"):
        return "ary"
    if lg.startswith("ar"):
        return "ar"
    return "fr"


def t(key: str, language: str, **kw: Any) -> str:
    table = TEXTS[key]
    return (table.get(lang_key(language)) or table["fr"]).format(**kw)
