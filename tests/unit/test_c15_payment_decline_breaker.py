"""
C15: HTTP 402 means two different things.

Payments (Stripe shape): one customer's card was declined. The provider is healthy, so the decline is terminal for that
request, is sent once, and never opens the circuit breaker shared by every tenant's payments.
Messaging and n8n: our own account has a billing problem. It stays an account-level failure: the breaker opens for the
long cooldown and the error is not terminal, so the outbox retries later instead of dead-lettering on attempt 1.

No sockets: httpx.MockTransport under the real adapters and the real resilient client.
"""
from __future__ import annotations

import httpx
import pytest

from src.backend.core.config import Settings
from src.backend.integrations.n8n import N8NIntegrationGateway
from src.backend.integrations.providers.base import CircuitOpenError, HttpPolicy, ProviderError, ResilientHttpClient
from src.backend.integrations.providers.messaging import TwilioSmsProvider, WhatsAppCloudProvider
from src.backend.integrations.providers.payments import StripeShapedPaymentGateway
from src.backend.voice import tts_providers

BASE = "http://127.0.0.1:9"  # never dialled: every request is answered by the mock transport
POLICY = HttpPolicy(max_retries=2, breaker_threshold=3, breaker_cooldown=30.0)


class Script:
    """Answers with the queued status codes (the last one repeats) and counts the requests."""

    def __init__(self, *codes: int):
        self.codes, self.calls = list(codes), 0
        self.transport = httpx.MockTransport(self._handle)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.calls += 1
        code = self.codes.pop(0) if len(self.codes) > 1 else self.codes[0]
        return httpx.Response(code, json={
            "id": "pi_1", "client_secret": "cs_1", "status": "requires_payment_method", "amount": 1000,
            "currency": "mad", "payment_intent": "pi_1"})


async def no_sleep(_seconds: float) -> None:
    return None


def gateway(script: Script) -> StripeShapedPaymentGateway:
    return StripeShapedPaymentGateway(base_url=BASE, api_key="unit", mode="adapter", policy=POLICY, development=True,
                                      transport=script.transport, sleep=no_sleep)


def intent(gw: StripeShapedPaymentGateway, n: int = 0):
    return gw.create_intent(amount_minor=1000, currency="MAD", selia_ref=f"ref-{n}", idempotency_key=f"idem-{n}")


@pytest.mark.asyncio
async def test_payment_declines_are_terminal_sent_once_and_never_open_the_breaker():
    script = Script(*[402] * 10, 200)
    gw = gateway(script)
    for n in range(10):  # more than three times the breaker threshold
        with pytest.raises(ProviderError) as exc:
            await intent(gw, n)
        assert exc.value.status == 402 and exc.value.terminal
        assert not exc.value.retryable and not exc.value.ambiguous and not isinstance(exc.value, CircuitOpenError)
    assert script.calls == 10  # one request per decline: no blind retry
    assert gw.http.breaker.state == "closed"
    assert (await intent(gw, 99)).provider_intent_id == "pi_1"  # the next customer still pays


@pytest.mark.asyncio
async def test_a_declined_refund_is_terminal_and_keeps_the_breaker_closed():
    script = Script(402)
    gw = gateway(script)
    with pytest.raises(ProviderError) as exc:
        await gw.create_refund(provider_intent_id="pi_1", amount_minor=1000, currency="MAD", selia_ref="r1",
                               idempotency_key="refund-r1")
    assert exc.value.terminal and not exc.value.ambiguous and script.calls == 1
    assert gw.http.breaker.state == "closed"


@pytest.mark.asyncio
@pytest.mark.parametrize("code", [401, 403])
async def test_payment_credential_failures_still_open_the_breaker(code):
    script = Script(code)
    gw = gateway(script)
    with pytest.raises(ProviderError) as exc:
        await intent(gw)
    assert exc.value.status == code and not exc.value.terminal and gw.http.breaker.state == "open"
    with pytest.raises(CircuitOpenError):
        await intent(gw, 1)
    assert script.calls == 1  # nothing leaves while the breaker is open


@pytest.mark.asyncio
async def test_payment_outages_still_open_the_breaker():
    script = Script(503)
    gw = gateway(script)
    for n in range(POLICY.breaker_threshold):
        with pytest.raises(ProviderError) as exc:
            await intent(gw, n)
        assert exc.value.retryable
    assert script.calls == POLICY.breaker_threshold * (1 + POLICY.max_retries)
    assert gw.http.breaker.state == "open"


@pytest.mark.asyncio
@pytest.mark.parametrize("channel", ["whatsapp", "twilio"])
async def test_messaging_402_stays_retryable_by_the_outbox_and_opens_the_breaker(channel):
    script = Script(402)
    common = dict(base_url=BASE, mode="adapter", policy=POLICY, development=True, transport=script.transport, sleep=no_sleep)
    provider = (WhatsAppCloudProvider(api_version="v21.0", phone_number_id="pn", token="unit", **common)
                if channel == "whatsapp" else
                TwilioSmsProvider(account_sid="AC1", auth_token="unit", from_number="+15550001111",
                                  status_callback_base="", **common))
    with pytest.raises(ProviderError) as exc:
        await provider.send(recipient="+212600000001", content="Bonjour", idempotency_key="k1")
    assert exc.value.status == 402
    assert exc.value.terminal is False  # the outbox dead-letters on attempt 1 only when terminal
    assert provider.http.breaker.state == "open"


@pytest.mark.asyncio
async def test_n8n_402_stays_non_terminal():
    script = Script(402)
    cfg = Settings(_env_file=None, environment="development", n8n_provider_mode="adapter",
                   n8n_webhook_url=f"{BASE}/webhook/selia")
    with pytest.raises(ProviderError) as exc:
        await N8NIntegrationGateway.dispatch_event_to_n8n(
            None, "unit-secret", "order.confirmed", {"order_id": "o1"}, "k1", cfg=cfg, transport=script.transport,
            sleep=no_sleep)
    assert exc.value.status == 402 and exc.value.terminal is False


def test_402_override_is_opt_in_and_tts_is_unchanged():
    assert ResilientHttpClient("any", POLICY).decline_statuses == frozenset()
    assert 402 in tts_providers._FATAL_STATUS  # ElevenLabs: billing failure of our own account
