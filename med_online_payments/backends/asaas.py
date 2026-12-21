"""Asaas, the second provider (#188, ADR 1): the clinic's own account, by its API key.

- **Link:** ``POST /v3/paymentLinks`` with the link's ``sysid`` as ``externalReference``, the
  amount, ``billingType`` ``UNDEFINED`` (Pix and card), ``PIX`` or ``CREDIT_CARD``, and the
  validity's last day as ``endDate``. Asaas has no idempotency header: before creating, the
  links of the same name are listed and the one with this reference is reused. A link is
  ``DETACHED`` (paid at once): Asaas makes each installment a payment of its own, which the cash
  desk does not register as one, so the card's installments stay out of this provider.
- **Notice:** the webhook carries only the static token the clinic chose (``asaas-access-token``),
  compared in constant time; it is a trigger. The payment is asked in ``GET /v3/payments/<id>``,
  the only source of what is registered. It names its link (``paymentLink``), the reference the
  app follows.
- **Fee:** the value minus the ``netValue``. Asaas gives no authorization code.

The API key goes only in the ``access_token`` header, never in a log, an error or a URL.
"""

from __future__ import annotations

import base64
import hmac
import json
import re
from datetime import date, datetime, time
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

from django.utils import timezone

from skeleton.service_api import Forbidden, InvalidInput, Unavailable

from .base import PAID, RETURNED, WAITING, LinkRequest, LinkResult, ProviderPayment
from .mercadopago import centavos, error_code

HOST = "api.asaas.com"
KEY_SECRET_NAME = "asaas_api_key"  # noqa: S105 - the name of the app secret, not its value
WEBHOOK_SECRET_NAME = "asaas_webhook_token"  # noqa: S105 - the name of the app secret, not its value
TOKEN_HEADER = "asaas-access-token"  # noqa: S105 - a header name
USER_AGENT = "Medvita"
ZONE = ZoneInfo("America/Sao_Paulo")
_PAYMENT_ID = re.compile(r"^pay_[0-9a-z]{6,40}$")
_LINK_ID = re.compile(r"^[0-9A-Za-z_-]{6,60}$")
_BILLING = {"all": "UNDEFINED", "pix": "PIX", "card": "CREDIT_CARD"}
_METHODS = {"PIX": "pix", "CREDIT_CARD": "credit_card", "DEBIT_CARD": "debit_card"}
_PAID = frozenset({"RECEIVED", "CONFIRMED"})
_RETURNED = {
    "REFUNDED": "refunded",
    "CHARGEBACK_REQUESTED": "charged_back",
    "CHARGEBACK_DISPUTE": "charged_back",
    "AWAITING_CHARGEBACK_REVERSAL": "charged_back",
}


def _secret(name: str) -> str:
    from skeleton.service_api.app_secrets import AppSecretService

    secret = AppSecretService().get(actor=None, name=name)
    return secret.reveal() if secret is not None else ""


def _call(method: str, path: str, *, key: str, body: Any = None) -> tuple[int, Any]:
    """One call to the API with the clinic's key; ``(0, None)`` for a network failure."""
    from skeleton.service_api.outbound import OutboundService

    headers = [("access_token", key), ("Accept", "application/json"), ("User-Agent", USER_AGENT)]
    if body is not None:
        headers.append(("Content-Type", "application/json"))
    try:
        response = OutboundService().request(
            actor=None,
            method=method,
            url=f"https://{HOST}{path}",
            headers=tuple(headers),
            body=json.dumps(body) if body is not None else None,
        )
    except Unavailable:
        return 0, None
    except (Forbidden, InvalidInput):
        return 400, None
    try:
        answer = json.loads(base64.b64decode(response.body_base64 or b"") or b"null")
    except ValueError:
        answer = None
    return response.status, answer


def _value(amount: int) -> float:
    return round(amount / 100, 2)


def _day(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def parse_payment(body: Any) -> ProviderPayment:
    """Asaas's payment as the app reads it; anything malformed is ``invalid_answer``.

    Asaas gives the day of the payment, not the time: the payment is registered at noon of that day
    in Brasília, or now when that is still ahead.
    """
    if not isinstance(body, dict) or not _PAYMENT_ID.match(str(body.get("id") or "")):
        return ProviderPayment(error="invalid_answer")
    amount = centavos(body.get("value"))
    if amount is None:
        return ProviderPayment(error="invalid_answer")
    net = centavos(body.get("netValue"))
    status = str(body.get("status") or "")
    paid_on = _day(body.get("confirmedDate") or body.get("clientPaymentDate") or body.get("paymentDate") or "")
    if status in _RETURNED:
        outcome, returned = RETURNED, _RETURNED[status]
    elif status in _PAID and paid_on is not None:
        outcome, returned = PAID, ""
    else:
        outcome, returned = WAITING, ""
    paid_at = min(datetime.combine(paid_on, time(12), tzinfo=ZONE), timezone.now()) if paid_on else None
    link = str(body.get("paymentLink") or "")
    return ProviderPayment(
        provider_payment_id=str(body["id"])[:64],
        reference=str(body.get("externalReference") or "")[:64],
        link_ref=link[:64] if _LINK_ID.match(link) else "",
        outcome=outcome,
        returned_reason=returned,
        method=_METHODS.get(str(body.get("billingType") or ""), ""),
        amount=amount,
        fee=max(amount - net, 0) if net is not None else 0,
        installments=1,
        paid_at=paid_at,
    )


class WebhookVerifier:
    """The verifier of Asaas's notices: the clinic's token in ``asaas-access-token``, compared in constant time.

    A clinic without the token, a wrong token or a body that is not a JSON object answers 401 and
    nothing is written. The event id is the notice's own (``evt_...``, the same on retries).
    """

    def verify(self, request: Any) -> Any:
        from skeleton.service_api.inbound_webhooks import InboundEvent, InboundRejected

        secret = _secret(WEBHOOK_SECRET_NAME)
        if not secret:
            raise InboundRejected("not_configured")
        given = request.header(TOKEN_HEADER) or ""
        if not hmac.compare_digest(given.encode(), secret.encode()):
            raise InboundRejected("invalid_signature")
        try:
            payload = request.json()
        except ValueError:
            raise InboundRejected("invalid_body") from None
        if not isinstance(payload, dict) or not str(payload.get("id") or ""):
            raise InboundRejected("invalid_body")
        return InboundEvent(
            event_id=f"asaas:{str(payload['id'])[:110]}", event_type=str(payload.get("event") or "")[:40]
        )

    def challenge(self, request: Any) -> str | None:
        return None


class AsaasBackend:
    provider = "asaas"

    def create_link(self, *, request: LinkRequest) -> LinkResult:
        key = _secret(KEY_SECRET_NAME)
        if not key:
            return LinkResult(error="not_connected")
        name = request.title[:100]
        status, answer = _call("GET", f"/v3/paymentLinks?name={quote(name)}&limit=100", key=key)
        if status == 0:
            return LinkResult(error="network_error")
        if 200 <= status < 300 and isinstance(answer, dict):
            for item in answer.get("data") or ():
                if (
                    isinstance(item, dict)
                    and item.get("externalReference") == request.reference
                    and not item.get("deleted")
                    and str(item.get("url") or "").startswith("https://")
                ):
                    return LinkResult(provider_ref=str(item.get("id") or "")[:64], url=str(item["url"]))
        elif not 200 <= status < 300:
            return LinkResult(error=error_code(status))
        payload = {
            "name": name,
            "description": request.title[:500],
            "value": _value(request.amount),
            "billingType": _BILLING.get(request.methods, "UNDEFINED"),
            "chargeType": "DETACHED",
            "endDate": request.expires_at.astimezone(ZONE).date().isoformat(),
            "dueDateLimitDays": 1,
            "maxInstallmentCount": 1,
            "externalReference": request.reference,
            "notificationEnabled": False,
        }
        status, answer = _call("POST", "/v3/paymentLinks", key=key, body=payload)
        if status == 0:
            return LinkResult(error="network_error")
        if not 200 <= status < 300:
            return LinkResult(error=error_code(status))
        url = str(answer.get("url") or "") if isinstance(answer, dict) else ""
        link = str(answer.get("id") or "") if isinstance(answer, dict) else ""
        if not url.startswith("https://") or not _LINK_ID.match(link):
            return LinkResult(error="invalid_answer")
        return LinkResult(provider_ref=link, url=url)

    def fetch(self, *, provider_payment_id: str) -> ProviderPayment:
        if not _PAYMENT_ID.match(provider_payment_id or ""):
            return ProviderPayment(error="invalid_answer")
        key = _secret(KEY_SECRET_NAME)
        if not key:
            return ProviderPayment(error="not_connected")
        status, answer = _call("GET", f"/v3/payments/{provider_payment_id}", key=key)
        if status == 0:
            return ProviderPayment(error="network_error")
        if not 200 <= status < 300:
            return ProviderPayment(error=error_code(status))
        return parse_payment(answer)

    def verifier(self) -> WebhookVerifier:
        return WebhookVerifier()

    def notice_payment_id(self, payload: Any) -> str:
        """A notice of a payment event names the payment in ``payment.id``; anything else is ignored."""
        if not isinstance(payload, dict) or not str(payload.get("event") or "").startswith("PAYMENT_"):
            return ""
        payment = payload.get("payment")
        value = str(payment.get("id") or "") if isinstance(payment, dict) else ""
        return value if _PAYMENT_ID.match(value) else ""

    def notice_order_id(self, payload: Any) -> str:
        return ""  # Asaas has no terminal.
