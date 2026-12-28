"""
Customer Voice Agent Orchestrator.
Inbound voice calls, public catalog & scheduling, verified order inquiries,
mandatory recording disclosure, and secure human operator escalation.
Step 10: Complete Customer Voice AI & Step 09 Agent Ecosystem Integration
(Controls 04, 05, 06, 16, 33, 34, 40, 57, 65, 66, 67; SAI-01, SAI-03, SAI-04, SAI-11)
"""
import re
import logging
from typing import Dict, Any, List, Optional, Tuple
from sqlalchemy.ext.asyncio import AsyncSession

from src.backend.voice.security import (
    VoicePIIRedactor,
    VoicePromptInjectionGuard,
    CallerUnverifiedError,
)
from src.backend.domains.catalog.service import CatalogService
from src.backend.domains.inventory.service import InventoryService
from src.backend.domains.orders.service import OrderService
from src.backend.domains.logistics.service import LogisticsService
from src.backend.domains.scheduling.service import SchedulingService
from src.backend.domains.support.service import SupportService
from src.ai.agents.supervisors.conversation_supervisor import ConversationSupervisorAgent
from src.ai.agents.base import AgentInput
from src.ai.tool_gateway import ServerSecurityContext
from src.backend.voice.agent_texts import pick_cta as _pick_cta, t as _t
from src.backend.voice.asr_repair import fuzzy_match_catalog_products, repair_asr_utterance

logger = logging.getLogger("SalesAI.CustomerVoiceAgent")

_SERVICE_CATEGORIES = {
    "service", "services", "prestation", "prestations", "installation",
    "formation", "maintenance", "abonnement", "subscription", "support",
}
_SERVICE_SKU_PREFIXES = ("SRV-", "SER-", "SVC-", "INST-")
_SERVICE_NAME_KEYWORDS = (
    "installation", "maintenance", "formation", "prestation", "abonnement", "service sur site",
)

HUMAN_REQUEST = re.compile(
    r"\b(?:un|une|a|an|vrai|real)\s+(?:humain|human|personne|person|op[ée]rateur|operator)\b"
    r"|\b(?:parler|parle|passer|transf[ée]rer|mettre en relation)\b[^.?!]{0,25}\b(?:conseiller|conseill[èe]re|agent|"
    r"responsable|humain|op[ée]rateur|quelqu'un|commercial|vendeur)\b"
    r"|\b(?:speak|talk|transfer|connect)\b[^.?!]{0,25}\b(?:human|agent|person|someone|representative|advisor|manager)\b"
    r"|\bagent humain\b|\bhuman agent\b|\bop[ée]rateur\b|\boperator\b"
    r"|\bnhder m3a (?:chi )?(?:wa7ed|bnadem|moustachar|mostachar)\b|\bbnadem\b"
    r"|\bnhder m3a\b[^.?!]{0,30}\b(?:khddam|khddama|mowadaf|mowadafin|conseiller|insan)\b"
    r"|بشري|موظف|خدمة العملاء|بنادم|نهضر مع شي واحد|مستشار حقيقي", re.IGNORECASE)

STOCK_QUERY = re.compile(
    r"\b(?:en\s+stock|stock|disponibilit[ée]s?|disponibles?|dispo|rupture(?:\s+de\s+stock)?|"
    r"en\s+reste|reste[- ]t[- ]il|il\s+(?:vous\s+|en\s+)?reste|"
    r"combien\b[^.?!]{0,60}\b(?:restent?|en\s+stock|disponibles?)|"
    r"in\s+stock|out\s+of\s+stock|availability|available|"
    r"how\s+many\b[^.?!]{0,60}\b(?:left|remaining|available|in\s+stock)|units?\s+left|"
    r"wach\s+kay[en]+|kay[en]+\s+(?:f\s*)?stock|ch[7h]al\s+ba[9q]i|ba[9q]i\s+f\s*stock|f\s*stock)\b"
    r"|المخزون|مخزون|متوفر(?:ة|ين)?|نفد|نفذ|الستوك|ستوك|شحال\s+باقي|واش\s+كاين",
    re.IGNORECASE,
)
PRICE_QUERY = re.compile(
    r"\b(?:prix|tarifs?|co[ûu]te|combien\s+(?:co[ûu]te|fait|vaut)|price|prices|cost|how\s+much|"
    r"taman|ch[7h]al\s+(?:taman|dayer|kaydir|bs7al)|bch[7h]al)\b"
    r"|السعر|الثمن|بكم|بشحال|شحال\s+داير",
    re.IGNORECASE,
)
_GENERAL_STOCK_LIST = re.compile(
    r"\b(?:quels?\s+(?:produits?|articles?|mod[èe]les?)|qu['’]avez[- ]vous|tout\s+ce\s+qui|"
    r"what\s+(?:products?|items?)|which\s+(?:products?|items?)|catalogue|catalog|liste|list)\b"
    r"|ما\s+هي\s+المنتجات|شنو\s+(?:كاين|عندكم)",
    re.IGNORECASE,
)
_STOCK_STOPWORDS = {
    # French
    "bonjour", "bonsoir", "salut", "merci", "svp", "s'il", "plait", "plaît", "vous", "nous", "ils", "elles",
    "est", "sont", "etre", "être", "avez", "avoir", "avec", "pour", "dans", "sur", "sous", "par", "chez",
    "que", "qui", "quoi", "quel", "quels", "quelle", "quelles", "combien", "reste", "restent", "reste-t-il",
    "stock", "disponible", "disponibles", "disponibilite", "disponibilité", "dispo", "rupture", "actuellement",
    "maintenant", "encore", "toujours", "vraiment", "bien", "tres", "très", "plus", "moins", "tout", "tous",
    "toute", "toutes", "une", "des", "les", "aux", "cet", "cette", "ces", "mon", "ton", "son", "notre", "votre",
    "leur", "produit", "produits", "article", "articles", "modele", "modèle", "modeles", "modèles", "catalogue",
    "unite", "unité", "unites", "unités", "piece", "pièce", "pieces", "pièces", "prix", "tarif", "tarifs",
    "chercher", "cherche", "voudrais", "veux", "savoir", "verifier", "vérifier", "voir", "dire", "pouvez",
    "est-ce", "qu'il", "qu'elle", "qu'on", "qu'ils", "en", "il", "elle", "ce", "ca", "ça", "cela", "celui", "celle",
    # English
    "hello", "hi", "hey", "thanks", "please", "the", "this", "that", "these", "those", "any", "some", "all",
    "are", "have", "you", "your", "still", "left", "many", "much", "how", "what", "which", "available",
    "availability", "stock", "out", "currently", "now", "item", "items", "product", "products", "catalog",
    "unit", "units", "price", "prices", "cost", "check", "know", "tell", "there", "here", "for", "with",
    # Arabic / Darija / Arabizi
    "salam", "3afak", "afak", "wach", "kayen", "kayn", "kaynin", "stock", "chhal", "ch7al", "baqi", "ba9i",
    "dyal", "had", "hada", "hadi", "chi", "taman", "bghit", "n3ref", "nchouf", "daba", "3andkom", "andkom",
    "منتج", "منتجات", "المنتج", "المنتجات", "مخزون", "المخزون", "متوفر", "متوفرة", "متوفرين", "كم", "هل",
    "في", "من", "على", "هذا", "هذه", "الآن", "حاليا", "حالياً", "السعر", "الثمن", "شحال", "باقي", "واش", "كاين", "فالستوك", "ستوك",
}


def _fold_ascii(text: str) -> str:
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFKD", text or "") if not unicodedata.combining(c)).lower()


class CustomerVoiceAgent:
    """
    Handles conversational interactions for customer voice calls.
    Enforces deterministic commercial authority, zero-trust caller verification,
    and delegates to the 18-role agent ecosystem (ConversationSupervisorAgent).
    """
    MANDATORY_DISCLOSURE_TEXT = {
        "fr-FR": "Cet appel est enregistré à des fins de qualité et utilise un assistant d'intelligence artificielle. Vous pouvez vous exprimer en français, arabe ou darija.",
        "en-US": "This call is recorded for quality assurance and uses an artificial intelligence assistant. You may speak in English, French, Arabic or Darija.",
        "ar-MA": "هذه المكالمة مسجلة لضمان الجودة وتستخدم مساعد ذكاء اصطناعي. يمكنك التحدث بالعربية، الدارجة أو الفرنسية.",
        "ary-Arab": "هاد المكالمة مسجلة لضمان الجودة وكتستعمل مساعد ذكاء اصطناعي. تقدر تهضر بالدارجة، العربية ولا الفرنسية.",
        "ary-Latn": "Had l-moukalama mosajjala w katsta3mel moussa3id dkaye stina3i. T9der thder b Darija, Français wla Arabe."
    }

    # Per-session pending/confirmed voice quotation proposals (enforces explicit confirmation, TTL expiry & idempotency)
    _PENDING_QUOTES: Dict[Tuple[str, str], Dict[str, Any]] = {}
    _CONFIRMED_QUOTES: Dict[Tuple[str, str], Dict[str, Any]] = {}
    PENDING_QUOTE_TTL_SECONDS: float = 600.0

    def __init__(self, db: AsyncSession, tenant_id: str, playbook_id: str = "b2c_retail"):
        self.db = db
        self.tenant_id = tenant_id
        self.playbook_id = playbook_id
        self._turn_guidance = ""
        self._sales_ctx = None          # set per turn by the SSI sales layer
        self.sales_llm = None           # injectable LLM callable (tests / evaluation harness)
        self.supervisor = ConversationSupervisorAgent()
        self.inventory_service = InventoryService(db)
        self.order_service = OrderService(db)
        self.logistics_service = LogisticsService(db)
        self.scheduling_service = SchedulingService(db)
        self.support_service = SupportService(db)

    # ------------------------------------------------------------------ SSI-02/03/05 sales layer
    async def _session_row(self, session_id: str):
        from sqlalchemy import and_, select
        from src.backend.models.entities import VoiceSession
        return (await self.db.execute(select(VoiceSession).where(and_(
            VoiceSession.tenant_id == self.tenant_id, VoiceSession.session_id == session_id)))).scalar_one_or_none()

    async def _persist_pending_quote(self, session_id: str, proposal: Optional[Dict[str, Any]]) -> None:
        """Mirror the pending quotation proposal into the voice session so a confirmation that reaches another
        worker, or arrives after a restart, is still honoured (SSI-06). Wall-clock time is stored because the
        in-process monotonic clock does not survive a restart. Prices are re-read from the proposal hash only;
        the quote itself is still created by QuotationService."""
        import time as _time
        from sqlalchemy.orm.attributes import flag_modified
        row = await self._session_row(session_id)
        if row is None:
            return
        meta = dict(row.metadata_json or {})
        if proposal is None:
            if meta.pop("pending_quote", None) is None:
                return
        else:
            age = _time.monotonic() - float(proposal.get("created_at", _time.monotonic()))
            meta["pending_quote"] = {k: v for k, v in proposal.items() if k != "created_at"} | {"created_at_epoch": _time.time() - age}
        row.metadata_json = meta
        flag_modified(row, "metadata_json")
        await self.db.flush()

    async def _restore_pending_quote(self, session_id: str) -> None:
        import time as _time
        row = await self._session_row(session_id)
        stored = (row.metadata_json or {}).get("pending_quote") if row is not None else None
        if not stored:
            return
        age = max(0.0, _time.time() - float(stored.get("created_at_epoch", 0.0)))
        self._PENDING_QUOTES[(self.tenant_id, session_id)] = {k: v for k, v in stored.items() if k != "created_at_epoch"} | {
            "created_at": _time.monotonic() - age}

    @staticmethod
    def _named_products(products, utterance: str) -> list:
        """The products the caller named, best match only; empty when none is named."""
        from src.backend.sales_intel.dialogue_state import DialogueStateTracker  # lazy: avoids an import cycle
        by_id = {p.id: p for p in products}
        tracker = DialogueStateTracker([{"id": p.id, "sku": p.sku, "name": p.name} for p in products])
        matched = [by_id[m["id"]] for m in tracker.match_products(utterance)]
        if matched:
            return matched
        # Accent-insensitive and French -eau/-eaux plural fallback (e.g. "bureaux" -> "bureau", "ecran" -> "Écran")
        folded = _fold_ascii(utterance)
        scored = []
        for p in products:
            sku_f = _fold_ascii(p.sku or "")
            if sku_f and re.search(rf"\b{re.escape(sku_f)}\b", folded):
                scored.append((100, p))
                continue
            toks = [w for w in re.split(r"[^\w]+", _fold_ascii(p.name or ""))
                    if len(w) >= 4 or (any(c.isdigit() for c in w) and len(w) >= 2)]
            sc = sum((3 if any(c.isdigit() for c in w) else 1) for w in toks
                     if re.search(rf"\b{re.escape(w)}[sx]?\b", folded))
            if sc:
                scored.append((sc, p))
        if not scored:
            # Bounded fuzzy fallback for Whisper slips (ratio >= 0.80, len >= 5)
            cat_dicts = [{"id": p.id, "sku": p.sku, "name": p.name} for p in products]
            fuzzy = fuzzy_match_catalog_products(utterance, cat_dicts)
            return [by_id[m["id"]] for m in fuzzy if m["id"] in by_id]
        top = max(s for s, _ in scored)
        return [p for s, p in scored if s == top]

    @staticmethod
    def _is_non_physical_service_product(product, atp: int = 0) -> bool:
        """
        Identifies non-physical service/subscription SKUs so unknown-product and general
        "in stock" suggestions list physical inventory items first.
        Prefers authoritative Product.product_type / uom / category metadata, with a
        graceful SKU/name+sentinel fallback when legacy seeds leave product_type='PHYSICAL'.
        """
        ptype = (getattr(product, "product_type", None) or "").strip().upper()
        if ptype in ("SERVICE", "SUBSCRIPTION", "DIGITAL"):
            return True
        uom = (getattr(product, "uom", None) or "").strip().upper()
        if uom in ("HOUR", "DAY", "MONTH", "YEAR"):
            return True
        cat_f = _fold_ascii(getattr(product, "category", None) or "")
        if cat_f in _SERVICE_CATEGORIES:
            return True
        sku_u = (getattr(product, "sku", None) or "").strip().upper()
        if sku_u.startswith(_SERVICE_SKU_PREFIXES):
            return True
        name_f = _fold_ascii(getattr(product, "name", None) or "")
        if atp >= 999 and any(kw in name_f for kw in _SERVICE_NAME_KEYWORDS):
            return True
        return False

    def _current_sales_state(self) -> Optional[Dict[str, Any]]:
        sales_ctx = getattr(self, "_sales_ctx", None)
        if isinstance(sales_ctx, dict):
            return sales_ctx.get("state")
        return None

    @staticmethod
    def _has_unknown_product_mention(utterance: str) -> bool:
        """True when the caller appears to have named a specific product that matched nothing in the catalogue."""
        if _GENERAL_STOCK_LIST.search(utterance or ""):
            return False
        folded = _fold_ascii(utterance)
        tokens = re.findall(r"[a-z0-9\u0600-\u06ff]{3,}", folded)
        for tok in tokens:
            if tok in _STOCK_STOPWORDS:
                continue
            if tok.rstrip("sx") in _STOCK_STOPWORDS:
                continue
            if tok.isdigit():
                continue
            return True
        return False

    async def _compute_inventory_snapshot(self, products) -> Dict[str, Dict[str, Any]]:
        """
        Real database ATP snapshot per active product across all active warehouses:
          ATP = sum(max(0, on_hand - reserved - allocated)) over matching active-warehouse InventoryItem rows.
        Safely handles 0, 1, or multiple warehouses without MultipleResultsFound or 500s.
        """
        warehouses = await self.inventory_service.list_warehouses(self.tenant_id)
        wh_by_id = {w.id: w for w in warehouses}
        items = await self.inventory_service.get_inventory_items(self.tenant_id)

        by_product_id = {p.id: p for p in products}
        by_sku = {(p.sku or "").upper(): p for p in products if p.sku}

        snap: Dict[str, Dict[str, Any]] = {
            p.id: {"product": p, "total_atp": 0, "backorder_allowed": False, "by_warehouse": {}, "row_count": 0}
            for p in products
        }
        seen_item_ids = set()
        for it in items:
            if it.id in seen_item_ids:
                continue
            seen_item_ids.add(it.id)
            prod = by_product_id.get(it.product_id) if it.product_id else None
            if prod is None and it.sku:
                prod = by_sku.get(it.sku.upper())
            if prod is None:
                continue
            wh = wh_by_id.get(it.warehouse_id) if it.warehouse_id else None
            if wh is not None and not wh.is_active:
                continue
            atp = max(0, int(it.on_hand_quantity or 0) - int(it.reserved_quantity or 0) - int(it.allocated_quantity or 0))
            entry = snap[prod.id]
            entry["row_count"] += 1
            entry["total_atp"] += atp
            if it.backorder_allowed:
                entry["backorder_allowed"] = True
            wh_label = (wh.name or wh.code) if wh is not None else ""
            if atp > 0:
                entry["by_warehouse"][wh_label] = entry["by_warehouse"].get(wh_label, 0) + atp
        return snap

    @staticmethod
    def _unit_word(qty: int, language: str) -> str:
        from src.backend.voice.agent_texts import lang_key
        lk = lang_key(language)
        if lk == "en":
            return "unit" if qty == 1 else "units"
        if lk == "aryl":
            return "unité disponible" if qty == 1 else "unités disponibles"
        return "unité disponible" if qty == 1 else "unités disponibles"

    async def _handle_stock_query(
        self,
        *,
        user_utterance: str,
        redacted_user_utterance: str,
        language: str,
        executed_tools: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        products = await CatalogService.list_products(self.db, self.tenant_id, is_active=True, limit=25)
        if not products:
            executed_tools.append({
                "tool_name": "check_inventory_stock",
                "arguments": {"scope": "ALL"},
                "success": True,
                "output_preview": "No active products in catalog.",
            })
            return {
                "agent_response": _t("catalog_empty", language),
                "redacted_transcript": redacted_user_utterance,
                "executed_tools": executed_tools,
                "handoff_triggered": False,
            }

        snap = await self._compute_inventory_snapshot(products)
        named = self._named_products(products, user_utterance)
        wants_price = bool(PRICE_QUERY.search(user_utterance))

        # Resolve focused product from prior turn state when caller asks a follow-up ("Est-ce en stock ?", "Combien il en reste ?")
        target = named[0] if named else None
        if target is None and not self._has_unknown_product_mention(user_utterance) and not _GENERAL_STOCK_LIST.search(user_utterance):
            sales_ctx = getattr(self, "_sales_ctx", None)
            state = sales_ctx.get("state") if isinstance(sales_ctx, dict) else None
            if state:
                by_id = {p.id: p for p in products}
                for coll in ("product_interests", "recommendations"):
                    for item in reversed(state.get("lists", {}).get(coll, [])):
                        pid = item.get("value")
                        if pid in by_id:
                            target = by_id[pid]
                            break
                    if target is not None:
                        break

        # Case 1: Specific known product
        if target is not None:
            info = snap[target.id]
            qty = info["total_atp"]
            wh_items = sorted(info["by_warehouse"].items(), key=lambda kv: (-kv[1], kv[0]))
            executed_tools.append({
                "tool_name": "check_inventory_stock",
                "arguments": {"product_id": target.id, "sku": target.sku},
                "success": True,
                "output_preview": f"SKU {target.sku}: ATP={qty}, warehouses={len(wh_items)}, backorder={info['backorder_allowed']}",
            })
            price_part = ""
            verified_prices: Dict[str, float] = {}
            if wants_price:
                price_part = _t(
                    "stock_price_addon",
                    language,
                    price=f"{target.base_price_cents / 100.0:.2f}",
                    cur=target.currency,
                )
                verified_prices[target.sku] = target.base_price_cents / 100.0

            cta = _pick_cta("quote_or_next", language, self._current_sales_state())
            if qty > 0:
                unit = self._unit_word(qty, language)
                non_empty_wh = [(w, q) for w, q in wh_items if w]
                if len(non_empty_wh) > 1:
                    breakdown = ", ".join(f"{w} : {q}" for w, q in non_empty_wh)
                    agent_response = _t(
                        "stock_in_multi", language,
                        name=target.name, qty=qty, unit=unit, breakdown=breakdown, price_part=price_part, cta=cta,
                    )
                else:
                    wh_str = f" ({non_empty_wh[0][0]})" if len(non_empty_wh) == 1 else ""
                    agent_response = _t(
                        "stock_in_single", language,
                        name=target.name, qty=qty, unit=unit, wh=wh_str, price_part=price_part, cta=cta,
                    )
            elif info["backorder_allowed"]:
                agent_response = _t("stock_backorder", language, name=target.name, price_part=price_part, cta=cta)
            else:
                agent_response = _t("stock_out", language, name=target.name, price_part=price_part)

            res: Dict[str, Any] = {
                "agent_response": agent_response,
                "redacted_transcript": redacted_user_utterance,
                "executed_tools": executed_tools,
                "handoff_triggered": False,
                "inventory": {
                    "product_id": target.id,
                    "sku": target.sku,
                    "product_name": target.name,
                    "available_quantity": qty,
                    "in_stock": qty > 0,
                    "backorder_allowed": info["backorder_allowed"],
                    "warehouses": {w: q for w, q in wh_items if w},
                },
            }
            if verified_prices:
                res["verified_prices"] = verified_prices
            return res

        # Case 2 & 3: Either an unknown named product OR a general inventory overview
        in_stock_entries = [snap[p.id] for p in products if snap[p.id]["total_atp"] > 0]
        physical_in_stock = [
            e for e in in_stock_entries
            if not self._is_non_physical_service_product(e["product"], e["total_atp"])
        ]
        # Prefer physical inventory items when listing "in stock" items; fall back only for service-only catalogs
        suggested_entries = (physical_in_stock or in_stock_entries)[:3]
        executed_tools.append({
            "tool_name": "check_inventory_stock",
            "arguments": {"scope": "ALL"},
            "success": True,
            "output_preview": f"{len(in_stock_entries)}/{len(products)} active products currently in stock.",
        })

        if self._has_unknown_product_mention(user_utterance):
            if suggested_entries:
                items_str = ", ".join(f"{e['product'].name} ({e['total_atp']})" for e in suggested_entries)
                agent_response = _t("stock_unknown", language, items=items_str)
            else:
                agent_response = _t("stock_unknown_none", language)
            return {
                "agent_response": agent_response,
                "redacted_transcript": redacted_user_utterance,
                "executed_tools": executed_tools,
                "handoff_triggered": False,
                "inventory": {
                    "product_found": False,
                    "in_stock_count": len(physical_in_stock or in_stock_entries),
                },
            }

        if suggested_entries:
            items_str = ", ".join(f"{e['product'].name} ({e['total_atp']})" for e in suggested_entries)
            agent_response = _t("stock_summary", language, items=items_str)
        else:
            agent_response = _t("stock_all_out", language)

        return {
            "agent_response": agent_response,
            "redacted_transcript": redacted_user_utterance,
            "executed_tools": executed_tools,
            "handoff_triggered": False,
            "inventory": {
                "scope": "ALL",
                "in_stock_count": len(physical_in_stock or in_stock_entries),
                "total_products": len(products),
            },
        }

    async def process_turn(
        self,
        session_id: str,
        user_utterance: str,
        is_caller_verified: bool,
        language: str = "fr-FR",
        caller_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """Customer turn = security gates + dialogue state + strategy + authoritative core paths."""
        from src.backend.sales_intel.sales_turn import process_sales_turn  # lazy: avoids an import cycle
        return await process_sales_turn(self, session_id, user_utterance, is_caller_verified, language, caller_id)

    def get_disclosure_text(self, language: str = "fr-FR") -> str:
        return self.MANDATORY_DISCLOSURE_TEXT.get(language, self.MANDATORY_DISCLOSURE_TEXT["fr-FR"])

    async def _process_turn_core(
        self,
        session_id: str,
        user_utterance: str,
        is_caller_verified: bool,
        language: str = "fr-FR",
        caller_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Executes a single conversational customer voice turn (pre-SSI authoritative paths).
        Checks prompt injection, enforces verification gates, dispatches domain tools,
        and returns structured response with tool provenance.
        """
        # 1. Inspect for prompt injection in transcribed speech
        VoicePromptInjectionGuard.refuse_injection(user_utterance, "customer_voice")

        # 2. Redact PII in user utterance for transcript storage
        redacted_user_utterance = VoicePIIRedactor.redact_transcript(user_utterance)
        utterance_lower = user_utterance.lower().strip()

        executed_tools = []
        handoff_triggered = False
        handoff_details = None

        # 3. Check for human escalation intent (SAI-11)
        # Request phrases, not bare words: "pouvez-vous me conseiller ?" must not transfer the call.
        if HUMAN_REQUEST.search(utterance_lower):
            handoff_triggered = True
            handoff_details = {
                "reason": "Customer explicitly requested human operator transfer",
                "department": "CUSTOMER_SUPPORT",
                "priority": "HIGH"
            }
            # Suppress further autonomous turns in supervisor
            self.supervisor.set_human_takeover(session_id, "human_operator_queue")
            agent_response = _t("handoff", language)
            return {
                "agent_response": agent_response,
                "redacted_transcript": redacted_user_utterance,
                "executed_tools": executed_tools,
                "handoff_triggered": handoff_triggered,
                "handoff_details": handoff_details
            }

        # Check if conversation is currently owned by human takeover
        if self.supervisor.is_human_owned(session_id):
            return {
                "agent_response": _t("human_owned", language),
                "redacted_transcript": redacted_user_utterance,
                "executed_tools": [],
                "handoff_triggered": True,
                "handoff_details": {"reason": "Human takeover active"}
            }

        # 4. Check for Order Status or Tracking Inquiries (Requires Customer Identity Verification)
        order_match = re.search(r"\bORD-[0-9A-Z-]+\b", user_utterance, re.IGNORECASE)
        track_match = re.search(r"\b(TRK-[0-9A-Z-]+|AMN-[0-9A-Z-]+)\b", user_utterance, re.IGNORECASE)

        is_sensitive_order_query = bool(
            order_match or track_match or "commande" in utterance_lower or "order" in utterance_lower or "colis" in utterance_lower
        )

        if is_sensitive_order_query:
            if not is_caller_verified:
                # Enforce Caller ID Anti-Spoofing Gate (SAI-01, SAI-03)
                agent_response = _t("verify", language)
                return {
                    "agent_response": agent_response,
                    "redacted_transcript": redacted_user_utterance,
                    "executed_tools": executed_tools,
                    "handoff_triggered": False,
                    "requires_verification": True
                }

            # If verified, look up order
            order_number = order_match.group(0).upper() if order_match else "ORD-20261118-0001"
            from src.backend.models.entities import SalesOrder
            from sqlalchemy import select, and_
            stmt = select(SalesOrder).where(
                and_(SalesOrder.tenant_id == self.tenant_id, SalesOrder.order_number == order_number)
            )
            order_res = await self.db.execute(stmt)
            order = order_res.scalar_one_or_none()
            if order:
                executed_tools.append({
                    "tool_name": "get_order_status",
                    "arguments": {"order_number": order_number},
                    "success": True,
                    "output_preview": f"Order {order.order_number}: Status {order.status}, Total {order.grand_total_cents / 100:.2f} {order.currency}"
                })
                agent_response = _t("order_status", language, num=order.order_number, status=order.status,
                                    total=f"{order.grand_total_cents / 100:.2f}", cur=order.currency)
            else:
                agent_response = _t("order_not_found", language, num=order_number)

            return {
                "agent_response": agent_response,
                "redacted_transcript": redacted_user_utterance,
                "executed_tools": executed_tools,
                "handoff_triggered": False
            }

        # 4b. Explicit Confirmation of a Pending Voice Quotation Proposal (Idempotent + Authoritative QuotationService)
        pending_key = (self.tenant_id, session_id)
        confirm_match = re.search(r"\b(oui|je confirme|confirme|confirmer|d'accord|valider|yes|confirm)\b", utterance_lower)
        decline_match = re.search(r"\b(non|annuler|refuse|no|cancel)\b", utterance_lower)
        if pending_key not in self._PENDING_QUOTES and (confirm_match or decline_match):
            await self._restore_pending_quote(session_id)  # worker restart / another worker: persisted proposal
        if pending_key in self._PENDING_QUOTES and (confirm_match or decline_match):
            import time as _time
            proposal = self._PENDING_QUOTES[pending_key]
            if (_time.monotonic() - float(proposal.get("created_at", 0.0))) > self.PENDING_QUOTE_TTL_SECONDS:
                del self._PENDING_QUOTES[pending_key]
                await self._persist_pending_quote(session_id, None)
                return {
                    "agent_response": _t("quote_expired", language),
                    "redacted_transcript": redacted_user_utterance,
                    "executed_tools": executed_tools,
                    "handoff_triggered": False,
                    "quote_expired": True,
                }
            if decline_match and not confirm_match:
                del self._PENDING_QUOTES[pending_key]
                await self._persist_pending_quote(session_id, None)
                return {
                    "agent_response": _t("quote_cancelled", language),
                    "redacted_transcript": redacted_user_utterance,
                    "executed_tools": executed_tools,
                    "handoff_triggered": False,
                    "quote_cancelled": True,
                }
            # Idempotency: if already confirmed for this proposal key, return existing persisted quote
            if pending_key in self._CONFIRMED_QUOTES and self._CONFIRMED_QUOTES[pending_key].get("proposal_hash") == proposal["proposal_hash"]:
                existing = self._CONFIRMED_QUOTES[pending_key]
                return {
                    "agent_response": _t("quote_replay", language, num=existing["quote_number"],
                                         total=f"{existing['grand_total_cents'] / 100.0:.2f}", cur=existing["currency"]),
                    "redacted_transcript": redacted_user_utterance,
                    "executed_tools": [{"tool_name": "create_voice_quote", "idempotent_replay": True, "quote_number": existing["quote_number"]}],
                    "verified_prices": {existing["quote_number"]: existing["grand_total_cents"] / 100.0},
                    "handoff_triggered": False,
                    "quote_created": existing,
                    "idempotent_replay": True,
                }

            from src.backend.domains.quotations.service import QuotationService
            from src.backend.models.entities import AuditEvent
            import uuid as _uuid

            draft = await QuotationService.create_draft_quote(
                session=self.db,
                tenant_id=self.tenant_id,
                currency=proposal["currency"],
                notes=f"Voice session {session_id} (caller={caller_id or 'sip'}, verified={is_caller_verified})",
            )
            priced = await QuotationService.update_and_price_quote(
                session=self.db,
                tenant_id=self.tenant_id,
                quote_id=draft.id,
                item_requests=[{"product_id": proposal["product_id"], "quantity": proposal["quantity"]}],
                expected_version=draft.version,
            )
            self.db.add(
                AuditEvent(
                    id=str(_uuid.uuid4()),
                    tenant_id=self.tenant_id,
                    actor_id=caller_id or f"voice:{session_id}",
                    event_type="VOICE_QUOTE_CREATED",
                    action="VOICE_QUOTE_CREATED",
                    resource_type="quote",
                    resource_id=priced.id,
                    payload={
                        "quote_number": priced.quote_number,
                        "session_id": session_id,
                        "quantity": proposal["quantity"],
                        "grand_total_cents": priced.grand_total_cents,
                        "currency": priced.currency,
                        "terms_hash": priced.terms_hash,
                    },
                )
            )
            await self.db.flush()
            record = {
                "quote_id": priced.id,
                "quote_number": priced.quote_number,
                "grand_total_cents": priced.grand_total_cents,
                "currency": priced.currency,
                "terms_hash": priced.terms_hash,
                "proposal_hash": proposal["proposal_hash"],
            }
            self._CONFIRMED_QUOTES[pending_key] = record
            await self._persist_pending_quote(session_id, None)  # consumed: a later 'oui' on another worker cannot re-create it
            executed_tools.append({
                "tool_name": "create_voice_quote",
                "arguments": {"product_id": proposal["product_id"], "quantity": proposal["quantity"]},
                "success": True,
                "output_preview": f"Created Quote {priced.quote_number} ({priced.grand_total_cents / 100.0:.2f} {priced.currency})",
            })
            return {
                "agent_response": _t("quote_created", language, num=priced.quote_number, qty=proposal["quantity"],
                                     name=proposal["product_name"], total=f"{priced.grand_total_cents / 100.0:.2f}",
                                     cur=priced.currency),
                "redacted_transcript": redacted_user_utterance,
                "executed_tools": executed_tools,
                "verified_prices": {priced.quote_number: priced.grand_total_cents / 100.0},
                "handoff_triggered": False,
                "quote_created": record,
            }

        # 4c. Quotation Proposal Request (Deterministic PricingService preview; requires explicit confirmation)
        if re.search(r"\b(devis|de\s+vie|quote|quotation|proposition commerciale)\b", utterance_lower):
            import time as _time
            # Reject explicit zero or out-of-range quantities (>100) before pricing
            explicit_qty = re.search(r"\b(\d{1,5})\s*(?:x|unités?|panneaux?|pièces?|articles?)\b", utterance_lower)
            if explicit_qty:
                raw_q = int(explicit_qty.group(1))
                if raw_q <= 0 or raw_q > 100:
                    return {
                        "agent_response": _t("invalid_qty", language),
                        "redacted_transcript": redacted_user_utterance,
                        "executed_tools": executed_tools,
                        "handoff_triggered": False,
                        "invalid_quantity": True,
                    }
            products = await CatalogService.list_products(self.db, self.tenant_id, is_active=True, limit=25)
            if not products:
                return {
                    "agent_response": _t("no_products", language),
                    "redacted_transcript": redacted_user_utterance,
                    "executed_tools": executed_tools,
                    "handoff_triggered": False,
                }
            # The named product, else a looser keyword match, else the first active item (always read back for confirmation)
            named = self._named_products(products, user_utterance)
            chosen = named[0] if named else next(
                (p for p in products if p.sku.lower() in utterance_lower
                 or any(w in utterance_lower for w in p.name.lower().split() if len(w) >= 4)), products[0])
            qty = 1
            qty_match = re.search(r"\b([1-9][0-9]{0,2})\s*(?:x|unités?|panneaux?|pièces?|articles?)?\b", utterance_lower)
            if qty_match and int(qty_match.group(1)) <= 100:
                qty = int(qty_match.group(1))
            else:
                word_nums = {
                    "deux": 2, "trois": 3, "quatre": 4, "cinq": 5,
                    "six": 6, "sept": 7, "huit": 8, "neuf": 9, "dix": 10,
                }
                for w, val in word_nums.items():
                    if re.search(rf"\b{w}\b", utterance_lower):
                        qty = val
                        break

            from src.backend.domains.pricing.service import PricingService
            pricing = await PricingService.calculate_quote_pricing(
                session=self.db,
                tenant_id=self.tenant_id,
                item_requests=[{"product_id": chosen.id, "quantity": qty}],
                currency=chosen.currency,
                payment_terms="NET_30",
            )
            grand_total_cents = int(pricing["grand_total_cents"])
            self._PENDING_QUOTES[pending_key] = {
                "product_id": chosen.id,
                "product_name": chosen.name,
                "quantity": qty,
                "currency": chosen.currency,
                "grand_total_cents": grand_total_cents,
                "proposal_hash": pricing["terms_hash"],
                "created_at": _time.monotonic(),
            }
            await self._persist_pending_quote(session_id, self._PENDING_QUOTES[pending_key])
            executed_tools.append({
                "tool_name": "calculate_quote_pricing",
                "arguments": {"product_id": chosen.id, "quantity": qty},
                "success": True,
                "output_preview": f"Quoted {qty}x {chosen.name} = {grand_total_cents / 100.0:.2f} {chosen.currency}",
            })
            return {
                "agent_response": _t("quote_proposal", language, qty=qty, name=chosen.name,
                                     total=f"{grand_total_cents / 100.0:.2f}", cur=chosen.currency),
                "redacted_transcript": redacted_user_utterance,
                "executed_tools": executed_tools,
                "verified_prices": {chosen.sku: grand_total_cents / 100.0},
                "handoff_triggered": False,
                "requires_quote_confirmation": True,
            }

        # 5a. Real Inventory Stock & Availability Inquiries (Authoritative InventoryService across warehouses)
        if STOCK_QUERY.search(user_utterance):
            return await self._handle_stock_query(
                user_utterance=user_utterance,
                redacted_user_utterance=redacted_user_utterance,
                language=language,
                executed_tools=executed_tools,
            )

        # 5b. Catalog & Price Inquiries (Public / Safe, authoritative DB only)
        if re.search(r"\b(prix|tarifs?|produits?|products?|catalogue|catalog|panneaux?|solaire|laptop|cherche|price|prices|taman)\b|السعر|الثمن", utterance_lower):
            products = await CatalogService.list_products(self.db, self.tenant_id, is_active=True, limit=25)
            executed_tools.append({
                "tool_name": "list_catalog_products",
                "arguments": {"category": "ALL"},
                "success": True,
                "output_preview": f"Found {len(products)} active products in catalog."
            })
            shown = (self._named_products(products, user_utterance) or products)[:3]
            if len(shown) == 1 and len(products) > 1:
                p = shown[0]
                cta = _pick_cta("quote_or_next", language, self._current_sales_state())
                agent_response = _t(
                    "product_price", language,
                    name=p.name, price=f"{p.base_price_cents / 100.0:.2f}", cur=p.currency, cta=cta,
                )
            elif products:
                summaries = [
                    f"{p.name} ({p.base_price_cents / 100.0:.2f} {p.currency})"
                    for p in shown
                ]
                agent_response = _t("catalog", language, items=", ".join(summaries))
            else:
                agent_response = _t("catalog_empty", language)
            verified_prices = {p.sku: p.base_price_cents / 100.0 for p in shown}
            return {
                "agent_response": agent_response,
                "redacted_transcript": redacted_user_utterance,
                "executed_tools": executed_tools,
                "verified_prices": verified_prices,
                "handoff_triggered": False
            }

        # 6. Check for Appointment Booking Inquiries
        if re.search(r"\b(rendez-vous|appointment|booking|visite)\b", utterance_lower):
            agent_response = _t("appointment", language)
            return {
                "agent_response": agent_response,
                "redacted_transcript": redacted_user_utterance,
                "executed_tools": executed_tools,
                "handoff_triggered": False
            }

        # 7. Check for Support / Issue Filing (word-boundary regex so 'panneau' never matches 'panne')
        if re.search(r"\b(problème|support|panne|réclamation)\b", utterance_lower):
            agent_response = _t("support", language)
            return {
                "agent_response": agent_response,
                "redacted_transcript": redacted_user_utterance,
                "executed_tools": executed_tools,
                "handoff_triggered": False
            }

        # 8a. Sales channel: the single-call Selia sales responder (identity, language lock, strategy,
        # verified facts, semantic extraction). Set by the SSI sales layer for the turn.
        sales_ctx = getattr(self, "_sales_ctx", None)
        if sales_ctx is not None:
            from src.backend.sales_intel.responder import respond
            return await respond(self, sales_ctx, user_utterance, redacted_user_utterance)

        # 8b. Dispatch to 18-Role Ecosystem via ConversationSupervisorAgent (non-sales callers)
        try:
            agent_inp = AgentInput(
                agent_role="conversation_supervisor",
                user_prompt=user_utterance,
                conversation_id=session_id,
                channel="VOICE",
                language=language,
                parameters={"sales_strategy": getattr(self, "_turn_guidance", "")} if getattr(self, "_turn_guidance", "") else {},
            )
            sec_ctx = ServerSecurityContext(
                tenant_id=self.tenant_id,
                user_id=caller_id or "anonymous-voice-caller",
                role="CUSTOMER"
            )
            supervisor_out = await self.supervisor.handle_turn(
                input_data=agent_inp,
                security_context=sec_ctx,
                expected_turn_version=self.supervisor._turn_versions.get(session_id, 0),
                db_session=self.db
            )
            if supervisor_out and supervisor_out.response_text:
                return {
                    "agent_response": supervisor_out.response_text,
                    "redacted_transcript": redacted_user_utterance,
                    "executed_tools": supervisor_out.tools_called or [],
                    "handoff_triggered": False
                }
        except Exception as e:
            logger.warning(f"Supervisor dispatch fallback: {e}")

        # Default conversational greeting (fixed identity, caller's language)
        from src.backend.sales_intel.strategy import compose as _compose
        agent_response = _compose("greeting", language, agent="Selia", company="notre entreprise")
        return {
            "agent_response": agent_response,
            "redacted_transcript": redacted_user_utterance,
            "executed_tools": executed_tools,
            "handoff_triggered": False
        }
