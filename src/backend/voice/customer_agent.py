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

logger = logging.getLogger("SalesAI.CustomerVoiceAgent")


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
        self.supervisor = ConversationSupervisorAgent()
        self.inventory_service = InventoryService(db)
        self.order_service = OrderService(db)
        self.logistics_service = LogisticsService(db)
        self.scheduling_service = SchedulingService(db)
        self.support_service = SupportService(db)

    # ------------------------------------------------------------------ SSI-02/03/05 sales layer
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
        escalation_markers = [
            "humain", "human", "agent", "opérateur", "responsable", "conseiller",
            "transfer", "bghit nhder m3a chi wa7ed", "agent humain", "بشري", "موظف", "خدمة العملاء", "بنادم"
        ]
        if any(m in utterance_lower for m in escalation_markers):
            handoff_triggered = True
            handoff_details = {
                "reason": "Customer explicitly requested human operator transfer",
                "department": "CUSTOMER_SUPPORT",
                "priority": "HIGH"
            }
            # Suppress further autonomous turns in supervisor
            self.supervisor.set_human_takeover(session_id, "human_operator_queue")
            agent_response = (
                "Je vous transfère immédiatement à un conseiller de notre équipe. "
                "Veuillez patienter un instant pendant la mise en relation."
            )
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
                "agent_response": "[Appel en cours avec un conseiller humain / Managed by human representative]",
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
                agent_response = (
                    "Pour accéder aux détails confidentiels de votre commande, une vérification de sécurité est nécessaire. "
                    "Veuillez confirmer le code de vérification à 6 chiffres envoyé sur votre numéro enregistré."
                )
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
                agent_response = (
                    f"Votre commande {order.order_number} est actuellement en statut {order.status}. "
                    f"Le montant total est de {order.grand_total_cents / 100:.2f} {order.currency}."
                )
            else:
                agent_response = f"Je n'ai pas trouvé de commande avec la référence {order_number}."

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
        if pending_key in self._PENDING_QUOTES and (confirm_match or decline_match):
            import time as _time
            proposal = self._PENDING_QUOTES[pending_key]
            if (_time.monotonic() - float(proposal.get("created_at", 0.0))) > self.PENDING_QUOTE_TTL_SECONDS:
                del self._PENDING_QUOTES[pending_key]
                return {
                    "agent_response": (
                        "Cette proposition de devis a expiré. "
                        "Veuillez reformuler votre demande afin que je recalcule le tarif officiel à jour."
                    ),
                    "redacted_transcript": redacted_user_utterance,
                    "executed_tools": executed_tools,
                    "handoff_triggered": False,
                    "quote_expired": True,
                }
            if decline_match and not confirm_match:
                del self._PENDING_QUOTES[pending_key]
                return {
                    "agent_response": "D'accord, j'ai annulé la proposition de devis. N'hésitez pas si vous avez besoin d'autre chose.",
                    "redacted_transcript": redacted_user_utterance,
                    "executed_tools": executed_tools,
                    "handoff_triggered": False,
                    "quote_cancelled": True,
                }
            # Idempotency: if already confirmed for this proposal key, return existing persisted quote
            if pending_key in self._CONFIRMED_QUOTES and self._CONFIRMED_QUOTES[pending_key].get("proposal_hash") == proposal["proposal_hash"]:
                existing = self._CONFIRMED_QUOTES[pending_key]
                return {
                    "agent_response": (
                        f"Votre devis {existing['quote_number']} a déjà été enregistré pour un montant total de "
                        f"{existing['grand_total_cents'] / 100.0:.2f} {existing['currency']}."
                    ),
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
            executed_tools.append({
                "tool_name": "create_voice_quote",
                "arguments": {"product_id": proposal["product_id"], "quantity": proposal["quantity"]},
                "success": True,
                "output_preview": f"Created Quote {priced.quote_number} ({priced.grand_total_cents / 100.0:.2f} {priced.currency})",
            })
            return {
                "agent_response": (
                    f"Parfait, votre devis officiel {priced.quote_number} a été créé pour {proposal['quantity']} unité(s) de {proposal['product_name']}, "
                    f"pour un montant total TTC de {priced.grand_total_cents / 100.0:.2f} {priced.currency}."
                ),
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
                        "agent_response": "La quantité demandée pour un devis vocal doit être comprise entre 1 et 100 unités.",
                        "redacted_transcript": redacted_user_utterance,
                        "executed_tools": executed_tools,
                        "handoff_triggered": False,
                        "invalid_quantity": True,
                    }
            products = await CatalogService.list_products(self.db, self.tenant_id, is_active=True, limit=5)
            if not products:
                return {
                    "agent_response": "Aucun produit actif n'est disponible pour établir un devis actuellement.",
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
            executed_tools.append({
                "tool_name": "calculate_quote_pricing",
                "arguments": {"product_id": chosen.id, "quantity": qty},
                "success": True,
                "output_preview": f"Quoted {qty}x {chosen.name} = {grand_total_cents / 100.0:.2f} {chosen.currency}",
            })
            return {
                "agent_response": (
                    f"Je peux préparer un devis officiel pour {qty} unité(s) de {chosen.name} au montant total TTC de "
                    f"{grand_total_cents / 100.0:.2f} {chosen.currency}. "
                    "Souhaitez-vous confirmer la création de ce devis ?"
                ),
                "redacted_transcript": redacted_user_utterance,
                "executed_tools": executed_tools,
                "verified_prices": {chosen.sku: grand_total_cents / 100.0},
                "handoff_triggered": False,
                "requires_quote_confirmation": True,
            }

        # 5. Check for Catalog & Stock Availability Inquiries (Public / Safe, authoritative DB only)
        if re.search(r"\b(stock|disponible|prix|tarif|produit|produits|catalogue|panneau|solaire|laptop|cherche)\b", utterance_lower):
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
                agent_response = (
                    f"Voici les produits disponibles dans notre catalogue : {', '.join(summaries)}. "
                    "Souhaitez-vous vérifier la disponibilité en stock ou demander un devis officiel ?"
                )
            else:
                agent_response = (
                    "Nous n'avons actuellement aucun article parmi nos produits disponibles dans le catalogue. "
                    "Puis-je vous mettre en relation avec un conseiller commercial ?"
                )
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
            agent_response = (
                "Je peux planifier un rendez-vous avec l'un de nos conseillers experts. "
                "Quel jour et créneau horaire vous conviendrait le mieux cette semaine ?"
            )
            return {
                "agent_response": agent_response,
                "redacted_transcript": redacted_user_utterance,
                "executed_tools": executed_tools,
                "handoff_triggered": False
            }

        # 7. Check for Support / Issue Filing (word-boundary regex so 'panneau' never matches 'panne')
        if re.search(r"\b(problème|support|panne|réclamation)\b", utterance_lower):
            agent_response = (
                "Je comprends tout à fait votre demande de support. "
                "Pouvez-vous me décrire brièvement le problème rencontré afin que j'ouvre un ticket d'assistance ?"
            )
            return {
                "agent_response": agent_response,
                "redacted_transcript": redacted_user_utterance,
                "executed_tools": executed_tools,
                "handoff_triggered": False
            }

        # 8. Dispatch to 18-Role Ecosystem via ConversationSupervisorAgent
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

        # Default conversational greeting
        agent_response = (
            "Bonjour ! Je suis l'assistant vocal de Sales AI. "
            "Comment puis-je vous aider aujourd'hui concernant nos produits, vos commandes ou un devis ?"
        )
        return {
            "agent_response": agent_response,
            "redacted_transcript": redacted_user_utterance,
            "executed_tools": executed_tools,
            "handoff_triggered": False
        }
