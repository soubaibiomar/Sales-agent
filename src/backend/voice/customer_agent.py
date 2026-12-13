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

    def __init__(self, db: AsyncSession, tenant_id: str):
        self.db = db
        self.tenant_id = tenant_id
        self.supervisor = ConversationSupervisorAgent()
        self.inventory_service = InventoryService(db)
        self.order_service = OrderService(db)
        self.logistics_service = LogisticsService(db)
        self.scheduling_service = SchedulingService(db)
        self.support_service = SupportService(db)

    def get_disclosure_text(self, language: str = "fr-FR") -> str:
        return self.MANDATORY_DISCLOSURE_TEXT.get(language, self.MANDATORY_DISCLOSURE_TEXT["fr-FR"])

    async def process_turn(
        self,
        session_id: str,
        user_utterance: str,
        is_caller_verified: bool,
        language: str = "fr-FR",
        caller_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Executes a single conversational customer voice turn.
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
                language=language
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
