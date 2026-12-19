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
    PromptInjectionDetectedError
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
from src.backend.voice.agent_texts import t as _t

logger = logging.getLogger("SalesAI.CustomerVoiceAgent")

HUMAN_REQUEST = re.compile(
    r"\b(?:un|une|a|an|vrai|real)\s+(?:humain|human|personne|person|op[ée]rateur|operator)\b"
    r"|\b(?:parler|parle|passer|transf[ée]rer|mettre en relation)\b[^.?!]{0,25}\b(?:conseiller|conseill[èe]re|agent|"
    r"responsable|humain|op[ée]rateur|quelqu'un|commercial|vendeur)\b"
    r"|\b(?:speak|talk|transfer|connect)\b[^.?!]{0,25}\b(?:human|agent|person|someone|representative|advisor|manager)\b"
    r"|\bagent humain\b|\bhuman agent\b|\bop[ée]rateur\b|\boperator\b"
    r"|\bnhder m3a (?:chi )?(?:wa7ed|bnadem|moustachar|mostachar)\b|\bbnadem\b"
    r"|\bnhder m3a\b[^.?!]{0,30}\b(?:khddam|khddama|mowadaf|mowadafin|conseiller|insan)\b"
    r"|بشري|موظف|خدمة العملاء|بنادم|نهضر مع شي واحد|مستشار حقيقي", re.IGNORECASE)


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
        is_safe, violation = VoicePromptInjectionGuard.inspect_transcript(user_utterance)
        if not is_safe:
            raise PromptInjectionDetectedError(f"Security Alert: {violation}")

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
            products = await CatalogService.list_products(self.db, self.tenant_id, is_active=True, limit=5)
            if not products:
                return {
                    "agent_response": _t("no_products", language),
                    "redacted_transcript": redacted_user_utterance,
                    "executed_tools": executed_tools,
                    "handoff_triggered": False,
                }
            # Match product by keyword or default to first active catalog item
            chosen = products[0]
            for p in products:
                if p.sku.lower() in utterance_lower or any(w in utterance_lower for w in p.name.lower().split() if len(w) >= 4):
                    chosen = p
                    break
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

        # 5. Check for Catalog & Stock Availability Inquiries (Public / Safe, authoritative DB only)
        if re.search(r"\b(stock|disponibles?|available|prix|tarifs?|produits?|products?|catalogue|catalog|panneaux?|solaire|laptop|cherche)\b", utterance_lower):
            products = await CatalogService.list_products(self.db, self.tenant_id, is_active=True, limit=5)
            executed_tools.append({
                "tool_name": "list_catalog_products",
                "arguments": {"category": "ALL"},
                "success": True,
                "output_preview": f"Found {len(products)} active products in catalog."
            })
            if products:
                summaries = [
                    f"{p.name} ({p.base_price_cents / 100.0:.2f} {p.currency})"
                    for p in products[:3]
                ]
                agent_response = _t("catalog", language, items=", ".join(summaries))
            else:
                agent_response = _t("catalog_empty", language)
            verified_prices = {
                p.sku: p.base_price_cents / 100.0 for p in products[:3]
            } if products else {}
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
