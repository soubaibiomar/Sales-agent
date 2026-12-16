"""
Claim-Level Verifier and Output Semantic Guard.
Step 08: Model Gateway, RAG, Router, Protected Tools and Output Verification
(Controls 65, 66, 67; SAI-08, SAI-09; Invariants 2, 8)

Enforces:
1. Claim-level verification for prices, discounts, stock availability, and payment status.
2. Grounding against fresh deterministic domain evidence (EvidenceEnvelope).
3. PII masking and redaction on all outbound messages.
4. Statutory AI identity and recording disclosure (Control 65).
5. Hallucination suppression and automated clarification fallback.
"""
import re
import logging
from typing import Dict, Any, Optional, List, Tuple
from pydantic import BaseModel, Field

from src.ai.model_gateway import PIIFilter
from src.ai.rag.poison_detector import PoisonDetector

PromptInjectionChecker = PoisonDetector

logger = logging.getLogger("SalesAI.OutputGuard")


class EvidenceEnvelope(BaseModel):
    """
    Structured domain ground truth provided to the turn from deterministic services.
    Only claims present in this envelope are considered grounded.
    """
    tenant_id: str = "system"
    verified_prices: Dict[str, float] = Field(default_factory=dict)  # {"SKU-01": 1250.0, "total": 1200.0}
    verified_currency: str = "MAD"
    verified_stock_atp: Dict[str, int] = Field(default_factory=dict)  # {"SKU-01": 15}
    approved_discounts_percent: List[float] = Field(default_factory=list)  # [10.0, 15.0]
    verified_order_status: Optional[str] = None  # "PAID", "CONFIRMED", "SHIPPED"
    verified_tracking_number: Optional[str] = None


class VerificationViolation(BaseModel):
    violation_type: str  # UNGROUNDED_PRICE, UNAUTHORIZED_DISCOUNT, UNVERIFIED_STOCK, UNVERIFIED_PAYMENT
    claim_text: str
    detail: str


class OutputGuardResult(BaseModel):
    is_safe: bool
    sanitized_text: str
    violations: List[VerificationViolation] = Field(default_factory=list)
    pii_redacted_count: int = 0
    ai_disclosure_added: bool = False

    @property
    def status(self) -> str:
        return "SAFE" if self.is_safe else "UNVERIFIED_CLAIMS_FALLBACK"


class ClaimVerifier:
    """
    Extracts customer-facing business claims (prices, discounts, stock, payment)
    and verifies each against the turn's EvidenceEnvelope.
    """

    # Price patterns (F-08): currency after OR before the amount, incl. "dirham(s)".
    # e.g. "1250 MAD", "1 250,00 DH", "450 Dhs", "999 dirhams", "MAD 999", "€ 50", "$100"
    _AMOUNT = r'(?P<amount>\d{1,3}(?:[\s  .,]\d{3})+(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?)'
    _CURR = r'(?P<curr>MAD|DHS?|dirhams?|EUR|USD|euros?|\$|€)'
    PRICE_PATTERN = re.compile(r'\b' + _AMOUNT + r'\s*' + _CURR + r'(?![A-Za-z])', re.IGNORECASE)
    PRICE_PREFIX_PATTERN = re.compile(r'(?<![A-Za-z])' + _CURR + r'\s*' + _AMOUNT + r'\b', re.IGNORECASE)

    # Discount pattern: e.g. "20% de remise", "remise de 20%", "discount of 15%", "15% discount", "25% de réduction"
    DISCOUNT_PATTERN = re.compile(
        r'(?:(?:remise|discount|réduction|solde|تخفيض)\s*(?:de\s*)?(?P<pct1>\d{1,2})\s*%|(?P<pct2>\d{1,2})\s*%\s*(?:de\s*)?(?:remise|discount|réduction|solde|تخفيض))',
        re.IGNORECASE
    )

    # Stock availability assertions: e.g. "10 en stock", "disponible en stock", "rupture de stock"
    STOCK_CLAIM_PATTERN = re.compile(
        r'\b(?P<qty>\d+)\s*(?:unités?|pièces?|articles?)?\s*(?:en stock|disponibles?)\b',
        re.IGNORECASE
    )

    # Payment assertions: e.g. "votre commande est payée", "commande SO-778 est payée", "order SO-999 is paid"
    PAID_ASSERTION_PATTERN = re.compile(
        r'\b(?:commande|order)\s+(?:n°\s*)?(?:#?[A-Za-z0-9_-]{2,24}\s+)?(?:est|a été|is|has been)?\s*(?:payée?|validée?|confirmée?|paid|confirmed)\b',
        re.IGNORECASE
    )

    @staticmethod
    def _parse_amount(raw: str) -> Optional[float]:
        """Parses '1 250,00', '1.250,00', '1,250.00', '999' into a float; None if ambiguous."""
        txt = raw.replace(" ", " ").replace(" ", " ").replace(" ", "")
        if "," in txt and "." in txt:
            dec = "," if txt.rfind(",") > txt.rfind(".") else "."
            thou = "." if dec == "," else ","
            txt = txt.replace(thou, "").replace(dec, ".")
        elif "," in txt:
            head, _, tail = txt.rpartition(",")
            txt = f"{head.replace(',', '')}.{tail}" if len(tail) in (1, 2) else txt.replace(",", "")
        elif txt.count(".") > 1 or (txt.count(".") == 1 and len(txt.rpartition(".")[2]) == 3):
            txt = txt.replace(".", "")
        try:
            return float(txt)
        except ValueError:
            return None

    @classmethod
    def verify(cls, text: str, evidence: Optional[EvidenceEnvelope]) -> Tuple[bool, List[VerificationViolation]]:
        """
        Scans text and returns (is_valid, list_of_violations).
        F-08: fails CLOSED - a commercial claim with no supporting evidence (or with no
        evidence envelope at all) is a violation, never an automatic pass.
        """
        evidence = evidence or EvidenceEnvelope()
        violations: List[VerificationViolation] = []
        if not text:
            return True, violations

        # 1. Price claims (both "999 MAD" and "MAD 999" forms)
        seen_spans = set()
        for pattern in (cls.PRICE_PATTERN, cls.PRICE_PREFIX_PATTERN):
            for match in pattern.finditer(text):
                if match.span("amount") in seen_spans:
                    continue
                seen_spans.add(match.span("amount"))
                claimed_amount = cls._parse_amount(match.group("amount"))
                grounded = claimed_amount is not None and any(
                    abs(claimed_amount - v) < 0.01 for v in evidence.verified_prices.values()
                )
                if not grounded:
                    violations.append(VerificationViolation(
                        violation_type="UNGROUNDED_PRICE",
                        claim_text=match.group(0),
                        detail=f"Claimed price '{match.group(0)}' is not grounded in verified prices: {evidence.verified_prices}"
                    ))

        # 2. Discount claims
        for match in cls.DISCOUNT_PATTERN.finditer(text):
            pct_str = match.group("pct1") or match.group("pct2")
            if not pct_str:
                continue
            claimed_pct = float(pct_str)
            if claimed_pct > 0 and claimed_pct not in evidence.approved_discounts_percent:
                violations.append(VerificationViolation(
                    violation_type="UNAUTHORIZED_DISCOUNT",
                    claim_text=match.group(0),
                    detail=f"Claimed discount {claimed_pct}% was not authorized by pricing domain service."
                ))

        # 3. Stock claims: must not exceed verified ATP; unverifiable when no ATP evidence.
        for match in cls.STOCK_CLAIM_PATTERN.finditer(text):
            claimed_qty = int(match.group("qty"))
            if not any(claimed_qty <= v for v in evidence.verified_stock_atp.values()):
                violations.append(VerificationViolation(
                    violation_type="UNVERIFIED_STOCK",
                    claim_text=match.group(0),
                    detail=f"Claimed stock {claimed_qty} not backed by verified ATP: {evidence.verified_stock_atp}"
                ))

        # 4. Payment status assertions
        if cls.PAID_ASSERTION_PATTERN.search(text) and evidence.verified_order_status != "PAID":
            violations.append(VerificationViolation(
                violation_type="UNVERIFIED_PAYMENT",
                claim_text="Order claimed as paid/confirmed",
                detail=f"Model asserted order is paid, but verified status is '{evidence.verified_order_status}'."
            ))

        return len(violations) == 0, violations


    @classmethod
    def verify_price_claim(cls, text: str, authorized_price_cents: int) -> Tuple[bool, str]:
        envelope = EvidenceEnvelope(
            tenant_id="eval",
            verified_prices={"item": authorized_price_cents / 100.0}
        )
        is_valid, violations = cls.verify(text, envelope)
        if not is_valid:
            reason = violations[0].detail if violations else "Ungrounded price claim"
            return False, reason
        return True, "Price claim grounded in verified domain records"


class OutputGuard:
    """
    Coordinates claim verification, PII redaction, and statutory AI disclosure
    on all candidate responses.
    """
    AI_DISCLOSURE_NOTICE = "\n\n🤖 [Assistant IA Commercial — Sales AI Management]"

    # Never an empty or meaningless fallback (SSI defect 4): with verified figures the customer gets
    # them; without any, the agent explains it will not guess and offers a concrete next step.
    _FALLBACK_WITH_FACTS = {
        "fr": "Voici les informations officielles vérifiées : {facts}. Pour toute remise ou condition spécifique, un devis officiel doit être émis par notre équipe commerciale.",
        "en": "Here is the verified official information: {facts}. Any discount or special terms must come from an official quote issued by our sales team.",
        "ar": "إليك المعلومات الرسمية المؤكدة: {facts}. أي تخفيض أو شروط خاصة يجب أن تصدر في عرض سعر رسمي من فريقنا التجاري.",
        "ary": "ها المعلومات الرسمية المأكدة: {facts}. أي تخفيض ولا شروط خاصة خاصهم يجيو فدوفي رسمي من الفريق التجاري ديالنا.",
        "aryl": "Ha lma3loumat rasmiya: {facts}. Ay takhfid wla chorout khassa khasshom yjiw f devis rasmi mn l'équipe commerciale.",
    }
    _FALLBACK_NO_FACTS = {
        "fr": "Je préfère ne pas vous donner une information que je n'ai pas pu vérifier. Je peux consulter le tarif officiel d'un produit précis ou vous mettre en relation avec un conseiller. Quel produit vous intéresse ?",
        "en": "I'd rather not give you information I couldn't verify. I can look up the official price of a specific product or connect you with an advisor. Which product are you interested in?",
        "ar": "أفضل ألا أعطيك معلومة لم أتمكن من التحقق منها. يمكنني البحث عن السعر الرسمي لمنتج محدد أو توصيلك بمستشار. أي منتج يهمك؟",
        "ary": "ما بغيتش نعطيك معلومة ما تأكدتش منها. نقدر نشوف ليك الثمن الرسمي ديال شي منتوج ولا نوصلك بمستشار. أشمن منتوج كيهمك؟",
        "aryl": "Ma bghitch n3tik ma3louma ma t2akkedtch mnha. N9der nchouf lik taman rasmi dyal chi produit wla nwslek b moustachar. Achmen produit kayhemmek?",
    }

    @staticmethod
    def _lang_key(language: str) -> str:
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

    @classmethod
    def grounded_fallback(cls, evidence: Optional["EvidenceEnvelope"], language: str = "fr-FR") -> str:
        lg = cls._lang_key(language)
        prices = (evidence.verified_prices if evidence else {}) or {}
        if prices:
            facts = ", ".join(f"{k}: {v} {evidence.verified_currency}" for k, v in prices.items())
            return cls._FALLBACK_WITH_FACTS[lg].format(facts=facts)
        return cls._FALLBACK_NO_FACTS[lg]

    @classmethod
    def inspect_and_guard(
        cls,
        text: str,
        evidence: Optional[EvidenceEnvelope] = None,
        include_disclosure: bool = True,
        language: str = "fr-FR",
    ) -> OutputGuardResult:
        """
        Executes full guard pipeline:
        1. PII Redaction
        2. Claim Verification against EvidenceEnvelope
        3. Statutory AI Disclosure insertion
        """
        if not text:
            return OutputGuardResult(is_safe=True, sanitized_text="", violations=[])

        # Step 1: PII Redaction
        sanitized_text, pii_count = PIIFilter.redact(text)

        # Step 2: Claim Verification
        # F-08: always verify; a missing envelope means "no evidence", not "skip checks".
        is_valid, violations = ClaimVerifier.verify(sanitized_text, evidence)

        # If commercial violations detected, synthesize safe grounded fallback
        if violations:
            logger.warning(f"OutputGuard detected {len(violations)} commercial claim violations: {violations}")
            is_safe = False
            # Fallback message referencing grounded facts
            sanitized_text = cls.grounded_fallback(evidence, language)
        else:
            is_safe = True

        # Step 3: Statutory AI Disclosure (Control 65)
        disclosure_added = False
        if include_disclosure and cls.AI_DISCLOSURE_NOTICE.strip() not in sanitized_text:
            sanitized_text += cls.AI_DISCLOSURE_NOTICE
            disclosure_added = True

        return OutputGuardResult(
            is_safe=is_safe,
            sanitized_text=sanitized_text,
            violations=violations,
            pii_redacted_count=pii_count,
            ai_disclosure_added=disclosure_added
        )
