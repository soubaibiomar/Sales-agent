"""
SSI-02/03 - Adaptive Sales Strategy Engine + bounded response composer.

Selects ONE technique per turn from the active playbook using dialogue-state evidence
(rules, not an extra LLM call). Deterministic responses are produced only where the platform
must stay authoritative (rejection/opt-out, discounts, objections, comparisons, closing,
follow-up); everything else falls through to the existing CustomerVoiceAgent paths, with the
selected strategy passed to the LLM specialist as server-side guidance.

Never: invent discounts, scarcity, savings, warranties, specs or competitor claims. Prices are
taken only from CatalogService / PricingService results and returned in `verified_prices` so
ClaimVerifier/OutputGuard can check them. Arabic/Darija/Arabizi wording requires native review.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from src.backend.sales_intel.methodology import PLAYBOOKS

# actions handled deterministically by the agent
TERMINATE_OPT_OUT = "TERMINATE_OPT_OUT"
TERMINATE_REJECTION = "TERMINATE_REJECTION"
DISCOUNT_POLICY = "DISCOUNT_POLICY"
PRICE_OBJECTION = "PRICE_OBJECTION"
OTHER_OBJECTION = "OTHER_OBJECTION"
RESOLVE_UNCERTAINTY = "RESOLVE_UNCERTAINTY"
COMPARE = "COMPARE"
CLOSE = "CLOSE"
RECOMMEND = "RECOMMEND"
CONFIRM_FOLLOW_UP = "CONFIRM_FOLLOW_UP"
ACCEPT_PENDING_OFFER = "ACCEPT_PENDING_OFFER"
# actions that defer to existing agent paths
DEFER = "DEFER"
DEFERRED_WITH_QUESTION = "DEFERRED_WITH_QUESTION"

QUESTION_COOLDOWN_TURNS = 2


@dataclass
class StrategyDecision:
    technique: str
    action: str
    stage: str
    rationale: str
    question_slot: Optional[str] = None
    guidance: str = ""
    evidence_turns: List[int] = field(default_factory=list)

    def as_dict(self) -> Dict[str, Any]:
        return {"technique": self.technique, "action": self.action, "stage": self.stage, "rationale": self.rationale,
                "question_slot": self.question_slot, "evidence_turns": self.evidence_turns}


def _lang(language: str) -> str:
    if language.startswith("en"):
        return "en"
    if language == "ary-Arab":
        return "ary"
    if language == "ary-Latn":
        return "aryl"
    if language.startswith("ar"):
        return "ar"
    return "fr"


class SalesStrategyEngine:
    def __init__(self, playbook_id: str = "b2c_retail", config: Optional[Dict[str, Any]] = None) -> None:
        from src.backend.sales_intel.playbook_store import PERMITTED_ACTIONS, effective_playbook
        self.playbook = effective_playbook(playbook_id, config)
        self.config = config or {}
        self.permitted = set(self.config.get("permitted_actions") or PERMITTED_ACTIONS)

    def permits(self, action: str) -> bool:
        return action in self.permitted

    def _allowed(self, technique: str) -> str:
        return technique if technique in self.playbook.techniques else "oars"

    def _can_ask(self, state: Dict[str, Any], slot: str) -> bool:
        last = state["asked"].get(slot)
        return last is None or state["turn"] - last > QUESTION_COOLDOWN_TURNS

    def select(self, state: Dict[str, Any], *, has_pending_quote: bool = False) -> StrategyDecision:
        fl, sl, li, stage = state["flags"], state["slots"], state["lists"], state["stage"]
        turn = state["turn"]

        if fl["opt_out"]:
            return StrategyDecision("none", TERMINATE_OPT_OUT, stage, "customer withdrew contact permission", evidence_turns=[turn])
        if fl["explicit_rejection"]:
            return StrategyDecision("none", TERMINATE_REJECTION, stage, "explicit rejection must be honoured immediately",
                                    evidence_turns=[turn])
        if state.get("pending_offer") == "HUMAN_TRANSFER" and state.get("_accepted_this_turn"):
            return StrategyDecision("oars", ACCEPT_PENDING_OFFER, stage, "customer accepted proactive advisor transfer")
        if has_pending_quote:
            return StrategyDecision("closing", DEFER, stage, "authoritative quote confirmation flow owns this turn")
        if state.get("pending_offer") and state.get("_accepted_this_turn"):
            return StrategyDecision("oars", ACCEPT_PENDING_OFFER, stage, "customer accepted the follow-up offer")
        if fl["discount_requested"]:
            return StrategyDecision(self._allowed("interest_based_negotiation"), DISCOUNT_POLICY, "NEGOTIATION",
                                    "discount request: only PricingService/approval policy may grant concessions",
                                    evidence_turns=[turn])
        open_obj = [o for o in li["objections"] if not o.get("resolved") and o.get("turn") == turn]
        if open_obj:
            o = open_obj[-1]
            if o["value"] == "PRICE":
                return StrategyDecision(self._allowed("laer"), PRICE_OBJECTION, "OBJECTION_HANDLING",
                                        "price objection: listen/acknowledge/explore, respond with verified options",
                                        evidence_turns=[o["turn"]])
            return StrategyDecision(self._allowed("tactical_empathy") if o["value"] in ("TRUST", "AUTHORITY") else self._allowed("laer"),
                                    OTHER_OBJECTION, "OBJECTION_HANDLING", f"{o['value'].lower()} objection", evidence_turns=[o["turn"]])
        if fl["comparison_requested"]:
            return StrategyDecision(self._allowed("fab"), COMPARE, "PRESENTATION", "comparison of verified catalogue facts")
        pi = sl["purchasing_intent"]
        if pi["value"] and pi["value"] >= 0.9 and pi["evidence"] and pi["evidence"][-1]["turn"] == turn:
            return StrategyDecision("closing", CLOSE, "CLOSING", "explicit purchasing signal -> authoritative quote flow",
                                    evidence_turns=[turn])
        if fl["uncertain"] and pi["evidence"] and pi["evidence"][-1]["turn"] == turn:
            return StrategyDecision(self._allowed("jolt"), RESOLVE_UNCERTAINTY, stage,
                                    "indecision: recommend one option, lower risk, no pressure", evidence_turns=[turn])
        nxt = sl["agreed_next_action"]
        if nxt["value"] in ("CALLBACK", "SEND_QUOTE") and nxt["evidence"] and nxt["evidence"][-1]["turn"] == turn:
            return StrategyDecision("oars", CONFIRM_FOLLOW_UP, "FOLLOW_UP", "customer agreed a next action", evidence_turns=[turn])
        new_need = [n for n in li["needs"] if n["evidence"] and n["evidence"][-1]["turn"] == turn]
        # A bare product/price/stock question is answered by the authoritative catalogue path (DEFER);
        # a recommendation is only made when the customer has expressed a need.
        if new_need:
            tech = "aida" if self.playbook.segment == "B2C" and "aida" in self.playbook.techniques else "fab"
            return StrategyDecision(self._allowed(tech), RECOMMEND, "PRESENTATION", "needs-oriented recommendation",
                                    evidence_turns=[turn])

        # Discovery: ask at most one question, never repeat a slot within the cooldown.
        slot = self._next_question_slot(state)
        tech = "spin" if "spin" in self.playbook.techniques else "oars"
        if self.playbook.qualification_method in ("meddic",) and slot in ("decision_process", "decision_authority"):
            tech = "meddic" if "meddic" in self.playbook.techniques else tech
        guidance = (f"Strategy: {tech.upper()}. Answer the customer's question first, briefly. "
                    + (f"Then ask at most ONE natural question about the customer's {slot.replace('_', ' ')}. " if slot else "")
                    + "Do not repeat earlier acknowledgements. Never state prices, stock, discounts, warranties or "
                      "delivery dates unless they appear in Verified Tool Evidence.")
        return StrategyDecision(self._allowed(tech), DEFERRED_WITH_QUESTION if slot else DEFER, stage,
                                "discovery" if slot else "no strategy-specific action", question_slot=slot, guidance=guidance)

    def _next_question_slot(self, state: Dict[str, Any]) -> Optional[str]:
        sl, li = state["slots"], state["lists"]
        order = ["needs", "timeline", "budget"]
        if self.playbook.segment == "B2B":
            order += ["decision_authority", "decision_process"]
        for slot in order:
            known = bool(li["needs"]) if slot == "needs" else sl[slot]["status"] != "UNKNOWN"
            if not known and self._can_ask(state, slot):
                # B2C retail: do not push budget/timeline questions before any need is expressed
                if self.playbook.id == "b2c_retail" and slot != "needs" and not li["needs"] and not li["product_interests"]:
                    continue
                return slot
        return None


# ---------------------------------------------------------------- response composer
ACKS = {
    "fr": ["Je comprends.", "C'est tout à fait légitime.", "Merci de me le dire franchement.", "Je vois."],
    "en": ["I understand.", "That's completely fair.", "Thanks for being upfront.", "I see."],
    "ar": ["أتفهم ذلك.", "هذا أمر مفهوم تماماً.", "شكراً على صراحتك."],
    "ary": ["فاهمك.", "عندك الحق.", "شكراً على الصراحة ديالك."],
    "aryl": ["Fahmek.", "3andek l7e9.", "Chokran 3la sara7a."],
}

T = {
    TERMINATE_OPT_OUT: {
        "fr": "C'est noté : nous ne vous recontacterons plus. Merci pour votre temps et bonne journée.",
        "en": "Understood: we won't contact you again. Thank you for your time, and have a good day.",
        "ar": "تم تسجيل طلبك، لن نتصل بك مرة أخرى. شكراً على وقتك ويوماً سعيداً.",
        "ary": "تسجل الطلب ديالك، ما غاديش نعاودو نتاصلو بيك. شكراً على الوقت ديالك ونهارك مبروك.",
        "aryl": "Tsjjel talab dyalek, ma ghadich n3awdo ntasslo bik. Chokran w nharek mabrouk."},
    TERMINATE_REJECTION: {
        "fr": "Je comprends tout à fait, merci de m'avoir accordé ce moment. Si vos besoins évoluent, nous restons à votre disposition. Bonne journée.",
        "en": "I completely understand, thank you for your time. If your needs change, we're here to help. Have a good day.",
        "ar": "أتفهم ذلك تماماً، شكراً على وقتك. إذا تغيرت احتياجاتك فنحن في الخدمة. يوماً سعيداً.",
        "ary": "فاهمك مزيان، شكراً على الوقت ديالك. إلى تبدلات الحاجة ديالك راحنا هنا. نهارك مبروك.",
        "aryl": "Fahmek mzyan, chokran 3la l waqt dyalek. Ila tbddlat l7aja dyalek, ra7na hna. Nharek mabrouk."},
    "discount_none": {
        "fr": "Je ne peux pas accorder de remise moi-même : nos tarifs sont fixés par notre système de prix. Je peux transmettre votre demande à un conseiller commercial qui vous répondra. Souhaitez-vous que je le fasse ?",
        "en": "I can't grant a discount myself: our prices are set by our pricing system. I can pass your request to a sales advisor who will get back to you. Would you like me to do that?",
        "ar": "لا يمكنني منح تخفيض بنفسي، فالأسعار يحددها نظام التسعير لدينا. يمكنني تحويل طلبك إلى مستشار تجاري ليرد عليك. هل تريد ذلك؟",
        "ary": "ما نقدرش نعطيك تخفيض بوحدي، الأثمنة كيحددها النظام ديالنا. نقدر نوصل الطلب ديالك لمستشار تجاري يجاوبك. بغيتي ندير هادشي؟",
        "aryl": "Ma n9derch n3tik takhfid bo7di, l2atmina kay7eddha nidam dyalna. N9der nwesl talab dyalek l moustachar. Bghiti ndir hadchi?"},
    "discount_tiered": {
        "fr": "Pour {qty} unité(s) de {name}, notre tarif officiel applique déjà une remise de {disc} {cur}, soit {total} {cur} au total. Je ne peux pas aller au-delà moi-même, mais je peux transmettre une demande à un conseiller. Souhaitez-vous que je prépare le devis ?",
        "en": "For {qty} unit(s) of {name}, our official pricing already applies a discount of {disc} {cur}, for {total} {cur} in total. I can't go further myself, but I can pass a request to an advisor. Shall I prepare the quote?",
        "ar": "بالنسبة لـ {qty} وحدة من {name}، يطبق سعرنا الرسمي تخفيضاً قدره {disc} {cur}، أي {total} {cur} إجمالاً. هل أُعد لك عرض السعر؟",
        "ary": "على {qty} ديال {name}، الثمن الرسمي فيه ديجا تخفيض ديال {disc} {cur}، يعني {total} {cur} فالمجموع. بغيتي نوجد ليك الدوفي؟",
        "aryl": "3la {qty} dyal {name}, taman rasmi fih deja takhfid dyal {disc} {cur}, ya3ni {total} {cur}. Bghiti nwjjed lik devis?"},
    "price_explore": {
        "fr": "{ack} Qu'est-ce qui compte le plus pour vous : rester sous un certain budget, ou avoir le produit le mieux adapté à votre besoin ?",
        "en": "{ack} What matters most to you: staying under a certain budget, or getting the product that best fits your need?",
        "ar": "{ack} ما الأهم بالنسبة لك: البقاء ضمن ميزانية معينة أم الحصول على المنتج الأنسب لحاجتك؟",
        "ary": "{ack} شنو اللي مهم عندك كثر: تبقى فواحد الميزانية ولا تاخد المنتوج اللي مناسب ليك كثر؟",
        "aryl": "{ack} Chno li mohim 3andek ktar: tb9a f budget mo3ayan wla takhod produit li mnasb lik?"},
    "price_alternative": {
        "fr": "{ack} Nous avons aussi {alt} à {price} {cur}. Voulez-vous que je vous en dise plus, ou que je prépare un devis ?",
        "en": "{ack} We also have {alt} at {price} {cur}. Would you like more details, or shall I prepare a quote?",
        "ar": "{ack} لدينا أيضاً {alt} بسعر {price} {cur}. هل تريد تفاصيل أكثر أم أُعد لك عرض سعر؟",
        "ary": "{ack} عندنا حتى {alt} بـ {price} {cur}. بغيتي تفاصيل كثر ولا نوجد ليك دوفي؟",
        "aryl": "{ack} 3andna 7ta {alt} b {price} {cur}. Bghiti tafasil ktar wla nwjjed lik devis?"},
    "obj_TIMING": {
        "fr": "{ack} Préférez-vous que nous vous rappelions à un moment plus opportun ?",
        "en": "{ack} Would you prefer us to call you back at a better time?",
        "ar": "{ack} هل تفضل أن نتصل بك في وقت أنسب؟", "ary": "{ack} واش تبغي نعيطو ليك فوقت مناسب كثر؟",
        "aryl": "{ack} Wach tbghi n3iyto lik f waqt mnasb ktar?"},
    "obj_AUTHORITY": {
        "fr": "{ack} C'est tout à fait normal. Voulez-vous que je prépare un devis officiel que vous pourrez partager pour la décision ?",
        "en": "{ack} That's completely normal. Would you like an official quote you can share for the decision?",
        "ar": "{ack} هذا أمر طبيعي. هل تريد عرض سعر رسمي يمكنك مشاركته لاتخاذ القرار؟",
        "ary": "{ack} هادشي عادي. بغيتي دوفي رسمي تقدر تشاركو باش يتاخد القرار؟",
        "aryl": "{ack} Hadchi 3adi. Bghiti devis rasmi t9der tcharko bach yttakhed l9arar?"},
    "obj_TRUST": {
        "fr": "{ack} C'est une question importante. Plutôt que de vous donner une information non vérifiée, je peux vous mettre en relation avec un conseiller pour les détails exacts. Cela vous convient ?",
        "en": "{ack} That's an important question. Rather than give you unverified information, I can connect you with an advisor for the exact details. Would that work?",
        "ar": "{ack} هذا سؤال مهم. بدلاً من إعطائك معلومة غير مؤكدة، يمكنني توصيلك بمستشار للتفاصيل الدقيقة. هل يناسبك ذلك؟",
        "ary": "{ack} هادا سؤال مهم. باش ما نعطيكش معلومة ما متأكدش منها، نقدر نوصلك بمستشار يعطيك التفاصيل. واخا؟",
        "aryl": "{ack} Hada so2al mohim. N9der nwslek b moustachar y3tik tafasil d9i9a. Wakha?"},
    "obj_COMPETITOR": {
        "fr": "{ack} Je ne peux pas commenter les offres d'autres fournisseurs, mais je peux vous donner notre tarif officiel exact pour comparer. Pour quel produit et quelle quantité ?",
        "en": "{ack} I can't comment on other suppliers' offers, but I can give you our exact official price to compare. Which product and quantity?",
        "ar": "{ack} لا يمكنني التعليق على عروض موردين آخرين، لكن يمكنني إعطاؤك سعرنا الرسمي الدقيق للمقارنة. أي منتج وأي كمية؟",
        "ary": "{ack} ما نقدرش نهضر على العروض ديال شي موردين آخرين، ولكن نعطيك الثمن الرسمي ديالنا باش تقارن. أشمن منتوج وشحال؟",
        "aryl": "{ack} Ma n9derch nhder 3la 3orod lkhrin, walakin n3tik taman rasmi dyalna. Achmen produit w ch7al?"},
    "jolt_reco": {
        "fr": "{ack} D'après ce que vous m'avez dit, je vous recommanderais {name}, à {price} {cur}. Je peux vous préparer un devis sans engagement ; vous déciderez ensuite à votre rythme. Ça vous irait ?",
        "en": "{ack} Based on what you've told me, I'd recommend {name}, at {price} {cur}. I can prepare a no-obligation quote and you decide in your own time. Would that work?",
        "ar": "{ack} بناءً على ما ذكرته، أنصحك بـ {name} بسعر {price} {cur}. يمكنني إعداد عرض سعر دون أي التزام وتقرر لاحقاً. هل يناسبك ذلك؟",
        "ary": "{ack} على حساب اللي قلتي، كننصحك بـ {name} بـ {price} {cur}. نقدر نوجد ليك دوفي بلا حتى التزام وتقرر من بعد. واخا؟",
        "aryl": "{ack} 3la 7sab li gelti, kan nse7ek b {name} b {price} {cur}. N9der nwjjed lik devis bla iltizam. Wakha?"},
    "jolt_ask": {
        "fr": "{ack} Qu'est-ce qui vous ferait hésiter le plus aujourd'hui ?",
        "en": "{ack} What's making you hesitate the most right now?",
        "ar": "{ack} ما الذي يجعلك تتردد أكثر الآن؟", "ary": "{ack} شنو اللي مخليك متردد كثر دابا؟",
        "aryl": "{ack} Chno li mkhallik mtredded ktar daba?"},
    "compare": {
        "fr": "Voici la comparaison selon notre catalogue : {items}. Lequel correspond le mieux à votre besoin ?",
        "en": "Here's the comparison from our catalogue: {items}. Which one fits your need best?",
        "ar": "إليك المقارنة حسب كتالوجنا: {items}. أيهما يناسب حاجتك أكثر؟",
        "ary": "ها المقارنة على حساب الكتالوج ديالنا: {items}. أشمن واحد مناسب ليك كثر؟",
        "aryl": "Ha lmo9arana 3la 7sab catalogue: {items}. Achmen wa7ed mnasb lik ktar?"},
    "recommend": {
        "fr": "Pour {need}, je vous propose {name} à {price} {cur}.{upsell} Souhaitez-vous vérifier la disponibilité ou recevoir un devis ?",
        "en": "For {need}, I'd suggest {name} at {price} {cur}.{upsell} Would you like to check availability or get a quote?",
        "ar": "بالنسبة لـ {need}، أقترح عليك {name} بسعر {price} {cur}.{upsell} هل تريد التحقق من التوفر أو الحصول على عرض سعر؟",
        "ary": "على ودّ {need}، كنقترح عليك {name} بـ {price} {cur}.{upsell} بغيتي تشوف واش متوفر ولا نوجد ليك دوفي؟",
        "aryl": "3la wed {need}, kan9tare7 3lik {name} b {price} {cur}.{upsell} Bghiti tchouf wach mtwfer wla devis?"},
    "upsell": {"fr": " Il existe aussi {name} à {price} {cur}.", "en": " There is also {name} at {price} {cur}.",
               "ar": " يوجد أيضاً {name} بسعر {price} {cur}.", "ary": " كاين حتى {name} بـ {price} {cur}.",
               "aryl": " Kayn 7ta {name} b {price} {cur}."},
    "need_no_match": {
        "fr": "{ack} Pour bien vous orienter, pouvez-vous me préciser l'usage prévu ?",
        "en": "{ack} To point you in the right direction, could you tell me how you plan to use it?",
        "ar": "{ack} لأوجهك بشكل صحيح، هل يمكنك توضيح الاستخدام المقصود؟",
        "ary": "{ack} باش نوجهك مزيان، فين غادي تستعملو؟", "aryl": "{ack} Bach nwjjhek mzyan, fin ghadi tsta3mlo?"},
    "close_ask_product": {
        "fr": "Avec plaisir. Quel produit et quelle quantité souhaitez-vous, afin que je calcule le tarif officiel ?",
        "en": "Happy to help. Which product and quantity would you like, so I can calculate the official price?",
        "ar": "بكل سرور. ما المنتج والكمية التي تريدها لأحسب لك السعر الرسمي؟",
        "ary": "مرحبا. أشمن منتوج وشحال بغيتي باش نحسب ليك الثمن الرسمي؟",
        "aryl": "Mar7ba. Achmen produit w ch7al bghiti bach n7seb lik taman rasmi?"},
    "follow_up_CALLBACK": {
        "fr": "Très bien, c'est noté : un conseiller vous recontactera{pref}. Puis-je vous aider pour autre chose ?",
        "en": "Noted: an advisor will get back to you{pref}. Is there anything else I can help with?",
        "ar": "تم التسجيل: سيتواصل معك مستشار{pref}. هل يمكنني مساعدتك في شيء آخر؟",
        "ary": "تسجلات: غادي يتاصل بيك مستشار{pref}. كاين شي حاجة أخرى نعاونك فيها؟",
        "aryl": "Tsjjlat: ghadi ytassel bik moustachar{pref}. Kayn chi 7aja khra?"},
    "follow_up_SEND_QUOTE": {
        "fr": "Bien sûr. Pour quel produit et quelle quantité dois-je établir le devis officiel ?",
        "en": "Of course. For which product and quantity should I prepare the official quote?",
        "ar": "بالتأكيد. لأي منتج وأي كمية أُعد عرض السعر الرسمي؟",
        "ary": "أكيد. على أشمن منتوج وشحال نوجد الدوفي الرسمي؟", "aryl": "Akid. 3la achmen produit w ch7al nwjjed devis?"},
    "offer_accepted": {
        "fr": "C'est noté, un conseiller commercial vous recontactera à ce sujet. Merci !",
        "en": "Noted, a sales advisor will get back to you about this. Thank you!",
        "ar": "تم التسجيل، سيتواصل معك مستشار تجاري بخصوص هذا الموضوع. شكراً!",
        "ary": "تسجلات، غادي يتاصل بيك مستشار تجاري على هاد الموضوع. شكراً!",
        "aryl": "Tsjjlat, ghadi ytassel bik moustachar. Chokran!"},
}
T.update({
    "close_via_advisor": {
        "fr": "Avec plaisir. Un conseiller commercial vous recontactera pour finaliser votre demande. Cela vous convient ?",
        "en": "Happy to help. A sales advisor will get back to you to finalise your request. Does that work for you?",
        "ar": "بكل سرور. سيتواصل معك مستشار تجاري لإتمام طلبك. هل يناسبك ذلك؟",
        "ary": "مرحبا. غادي يتاصل بيك مستشار تجاري باش يكمل معاك الطلب. واخا؟",
        "aryl": "Mar7ba. Ghadi ytassel bik moustachar bach ykemmel m3ak talab. Wakha?"},
    "discount_no_review": {
        "fr": "Je ne peux pas accorder de remise : nos tarifs sont fixés par notre système de prix. Je peux en revanche vous aider à trouver l'option la mieux adaptée à votre budget.",
        "en": "I can't grant a discount: our prices are set by our pricing system. I can help you find the option that best fits your budget, though.",
        "ar": "لا يمكنني منح تخفيض، فالأسعار يحددها نظام التسعير. لكن يمكنني مساعدتك في إيجاد الخيار الأنسب لميزانيتك.",
        "ary": "ما نقدرش نعطيك تخفيض، الأثمنة كيحددها النظام. ولكن نقدر نعاونك تلقى الحاجة اللي مناسبة للميزانية ديالك.",
        "aryl": "Ma n9derch n3tik takhfid, l2atmina kay7eddha nidam. Walakin n9der n3awnek tl9a l7aja li mnasba l budget dyalek."},
    "clarify": {
        "fr": "{ack} Pour être sûr de bien vous aider, pouvez-vous me dire ce que vous recherchez exactement ?",
        "en": "{ack} To make sure I help you properly, could you tell me exactly what you're looking for?",
        "ar": "{ack} لأتأكد من مساعدتك بشكل صحيح، هل يمكنك أن تخبرني بما تبحث عنه بالضبط؟",
        "ary": "{ack} باش نعاونك مزيان، قول ليا شنو كتقلب عليه بالضبط؟",
        "aryl": "{ack} Bach n3awnek mzyan, gol lia chno kat9elleb 3lih b dabt?"},
    "listening": {
        "fr": "Bien sûr, je vous écoute.", "en": "Of course, go ahead, I'm listening.",
        "ar": "بالتأكيد، أنا أستمع إليك.", "ary": "أكيد، تفضل، كنسمع ليك.", "aryl": "Akid, tfddel, kansme3 lik."},
    "incomplete": {
        "fr": "Je vous écoute, prenez votre temps.", "en": "I'm listening, take your time.",
        "ar": "أنا أستمع إليك، خذ وقتك.", "ary": "كنسمع ليك، خود الوقت ديالك.", "aryl": "Kansme3 lik, khoud l waqt dyalek."},
    "repeat_prefix": {"fr": "Je répète : ", "en": "Let me repeat: ", "ar": "أعيد: ", "ary": "نعاود: ", "aryl": "N3awed: "},
    "greeting": {
        "fr": "Bonjour, ici {agent}, l'assistante commerciale de {company}. Comment puis-je vous aider ?",
        "en": "Hello, this is {agent}, the sales assistant of {company}. How can I help you?",
        "ar": "مرحباً، معك {agent}، المساعدة التجارية لـ{company}. كيف يمكنني مساعدتك؟",
        "ary": "السلام، معاك {agent}، المساعدة التجارية ديال {company}. كيفاش نقدر نعاونك؟",
        "aryl": "Salam, m3ak {agent}, l'assistante commerciale dyal {company}. Kifach n9der n3awnek?"},
    "possible_rejection_check": {
        "fr": "{ack} Si je comprends bien, ce n'est pas le bon moment ou cela ne vous intéresse pas ? Je respecte votre choix.",
        "en": "{ack} If I understand correctly, this isn't of interest right now? I'll respect your choice.",
        "ar": "{ack} إذا فهمت جيداً، هذا لا يهمك حالياً؟ أحترم اختيارك.",
        "ary": "{ack} إلى فهمتك مزيان، هادشي ما كيهمكش دابا؟ كنحترم الاختيار ديالك.",
        "aryl": "{ack} Ila fhemtek mzyan, hadchi ma kayhemmekch daba? Kan7tarm ikhtiyar dyalek."},
})

PREF = {"WHATSAPP": {"fr": " par WhatsApp", "en": " via WhatsApp"}, "EMAIL": {"fr": " par e-mail", "en": " by email"},
        "SMS": {"fr": " par SMS", "en": " by SMS"}, "PHONE": {"fr": " par téléphone", "en": " by phone"}}


def fmt_money(cents: int) -> str:
    return f"{cents / 100.0:.2f}"


def compose(key: str, language: str, state: Optional[Dict[str, Any]] = None, **kw: Any) -> str:
    lg = _lang(language)
    tpl = T[key].get(lg) or T[key]["fr"]
    if "{ack}" in tpl:
        kw.setdefault("ack", pick_ack(state, lg))
    return tpl.format(**kw)


def pick_ack(state: Optional[Dict[str, Any]], lg: str) -> str:
    """Rotates acknowledgements and never repeats the previous one (avoids robotic repetition)."""
    acks = ACKS.get(lg, ACKS["fr"])
    if state is None:
        return acks[0]
    idx = (state["turn"]) % len(acks)
    if state.get("last_ack") == f"{lg}:{idx}":
        idx = (idx + 1) % len(acks)
    state["last_ack"] = f"{lg}:{idx}"
    return acks[idx]

QUESTIONS = {
    "needs": {"fr": "Pour bien vous conseiller, quel est votre besoin principal ?", "en": "To advise you well, what's your main need?",
              "ar": "لأنصحك جيداً، ما هي حاجتك الأساسية؟", "ary": "باش ننصحك مزيان، شنو هي الحاجة ديالك؟",
              "aryl": "Bach nse7ek mzyan, chno hiya l7aja dyalek?"},
    "timeline": {"fr": "Pour quand en auriez-vous besoin ?", "en": "When would you need it by?", "ar": "متى تحتاج إليه؟",
                 "ary": "إمتا محتاجو؟", "aryl": "Imta m7tajo?"},
    "budget": {"fr": "Avez-vous une enveloppe budgétaire en tête ?", "en": "Do you have a budget in mind?",
               "ar": "هل لديك ميزانية معينة؟", "ary": "واش عندك شي ميزانية فبالك؟", "aryl": "Wach 3andek chi budget f balek?"},
    "decision_authority": {"fr": "Qui d'autre participe à la décision de votre côté ?", "en": "Who else is involved in the decision on your side?",
                           "ar": "من يشارك أيضاً في اتخاذ القرار لديكم؟", "ary": "شكون آخر كيشارك فالقرار عندكم؟",
                           "aryl": "Chkoun akhor kaycharek f l9arar 3andkom?"},
    "decision_process": {"fr": "Comment se déroule habituellement un achat de ce type chez vous ?",
                         "en": "How does a purchase like this usually get approved at your company?",
                         "ar": "كيف تتم الموافقة عادة على شراء كهذا لديكم؟", "ary": "كيفاش كتدوز عادة شي شرية بحال هادي عندكم؟",
                         "aryl": "Kifach katdouz 3ada chi chraya b7al hadi 3andkom?"},
}


def question(slot: str, language: str) -> str:
    lg = _lang(language)
    return QUESTIONS[slot].get(lg) or QUESTIONS[slot]["fr"]
