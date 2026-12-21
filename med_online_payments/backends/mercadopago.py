"""Mercado Pago (ADR 1): Checkout Pro for the link and the payments API for what is registered.

The clinic uses its own Mercado Pago account: it creates an application in its panel, writes the
production access token and the webhook's secret key as secrets of this app (Configurações ›
Aplicativos), and saves in the application the webhook address shown in Configurações › Pagamento
online, with the "Pagamentos" topic. The token, the secret, the provider's answer and the payer's
data never go to a log, an error, an event or a row.

- **Link:** ``POST /checkout/preferences`` with the link's ``sysid`` as ``external_reference`` and
  as the idempotency key, the amount of the charge, the validity and the methods (Pix, card or both;
  boleto is always out). The page is the provider's: no card data passes through the system.
- **Notice:** ``x-signature`` is ``ts=<ts>,v1=<HMAC-SHA256 hex>`` of
  ``id:<data.id>;request-id:<x-request-id>;ts:<ts>;`` with the secret key, compared in constant time.
  The body only says which payment changed.
- **Payment:** ``GET /v1/payments/<id>`` with the clinic's token is the only source of what is
  registered: status, method, amount, the fees the clinic pays (``fee_details`` of the collector),
  installments, authorization code and the approval time.
- **Terminal (#115):** Point in PDV mode, by the Orders API: ``POST /v1/orders`` (``type: point``)
  with the terminal charge's ``sysid`` as ``external_reference`` and idempotency key, the amount as
  a string with two decimals and 15 minutes to pay. The notice of the ``order`` topic is signed like
  the payments' and only says which order changed; ``GET /v1/orders/<id>`` is what is registered.
  ``POST /v1/orders/<id>/cancel`` cancels an order still at the terminal (asynchronously when the
  terminal already shows it). The card's digits in the answer are never read.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from skeleton.service_api import Forbidden, InvalidInput, Unavailable

from .base import (
    CANCELLED,
    EXPIRED,
    FAILED,
    PAID,
    RETURNED,
    WAITING,
    LinkRequest,
    LinkResult,
    OrderResult,
    ProviderOrder,
    ProviderPayment,
    TerminalRequest,
)

HOST = "api.mercadopago.com"
PAGE_PREFIXES = ("https://www.mercadopago.com.br/", "https://mercadopago.com.br/")
TOKEN_SECRET_NAME = "mercadopago_access_token"  # noqa: S105 - the name of the app secret, not its value
WEBHOOK_SECRET_NAME = "mercadopago_webhook_secret"  # noqa: S105 - the name of the app secret, not its value
SIGNATURE_HEADER = "x-signature"
REQUEST_ID_HEADER = "x-request-id"
_PAYMENT_ID = re.compile(r"^[0-9]{1,20}$")
_ORDER_ID = re.compile(r"^ORD[0-9A-Z]{10,40}$")
TERMINAL_ID = re.compile(r"^[A-Z0-9][A-Z0-9_]{1,29}__[A-Za-z0-9]{4,30}$")
ORDER_EXPIRATION = "PT15M"
_ORDER_OUTCOMES = {
    "processed": PAID,
    "refunded": RETURNED,
    "failed": FAILED,
    "canceled": CANCELLED,
    "expired": EXPIRED,
}
_RETURNED = {"refunded": "refunded", "charged_back": "charged_back"}
# Excluded payment types of Checkout Pro for each choice of the link; boleto and ATM are always out.
_ALWAYS_OUT = ("ticket", "atm")
_EXCLUDED = {
    "all": _ALWAYS_OUT,
    "pix": (*_ALWAYS_OUT, "credit_card", "debit_card", "prepaid_card"),
    "card": (*_ALWAYS_OUT, "bank_transfer"),
}


def reais(centavos: int) -> float:
    return float(Decimal(centavos) / 100)


def centavos(value: Any) -> int | None:
    """Mercado Pago's amount in reais (a JSON number) as centavos; None when it is not a number."""
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        return None
    try:
        return int((Decimal(str(value)) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    except InvalidOperation:
        return None


def _signature_parts(header: str) -> dict[str, str]:
    parts = {}
    for item in (header or "").split(","):
        name, _sep, value = item.strip().partition("=")
        if name and value:
            parts[name.strip()] = value.strip()
    return parts


def manifest(*, data_id: str, request_id: str, ts: str) -> str:
    """The text Mercado Pago signs; a value it did not send is left out, as its documentation says."""
    text = ""
    if data_id:
        text += f"id:{data_id.lower() if data_id.isalnum() else data_id};"
    if request_id:
        text += f"request-id:{request_id};"
    if ts:
        text += f"ts:{ts};"
    return text


def signature_ok(*, header: str, data_id: str, request_id: str, secret: str) -> bool:
    """Whether ``x-signature`` is Mercado Pago's HMAC of the notice with the clinic's secret key."""
    parts = _signature_parts(header)
    given, ts = parts.get("v1", ""), parts.get("ts", "")
    if not secret or not given or not ts:
        return False
    text = manifest(data_id=data_id, request_id=request_id, ts=ts)
    expected = hmac.new(secret.encode("utf-8"), text.encode("utf-8"), hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, given.lower())


def notice_data_id(query: dict[str, str], payload: Any) -> str:
    """The id a notice is about: ``data.id`` of the query string, or of the body."""
    value = query.get("data.id", "")
    if not value and isinstance(payload, dict) and isinstance(payload.get("data"), dict):
        value = str(payload["data"].get("id") or "")
    return value[:64]


def parse_payment(body: Any) -> ProviderPayment:
    """Mercado Pago's payment as the app reads it; anything malformed is ``invalid_answer``."""
    if not isinstance(body, dict) or not body.get("id"):
        return ProviderPayment(error="invalid_answer")
    status = str(body.get("status") or "")
    amount = centavos(body.get("transaction_amount"))
    if amount is None:
        return ProviderPayment(error="invalid_answer")
    kind, method_id = str(body.get("payment_type_id") or ""), str(body.get("payment_method_id") or "")
    if kind == "bank_transfer" and method_id == "pix":
        method = "pix"
    elif kind == "credit_card":
        method = "credit_card"
    elif kind in ("debit_card", "prepaid_card"):
        method = "debit_card"
    else:
        method = ""
    fee = 0
    for item in body.get("fee_details") or ():
        if isinstance(item, dict) and item.get("fee_payer") == "collector":
            fee += centavos(item.get("amount")) or 0
    paid_at = None
    if body.get("date_approved"):
        try:
            paid_at = datetime.fromisoformat(str(body["date_approved"]))
        except ValueError:
            return ProviderPayment(error="invalid_answer")
        if paid_at.tzinfo is None:
            return ProviderPayment(error="invalid_answer")
    if status in _RETURNED:
        outcome, returned = RETURNED, _RETURNED[status]
    elif status == "approved" and paid_at is not None:
        outcome, returned = PAID, ""
    else:
        outcome, returned = WAITING, ""
    installments = body.get("installments")
    return ProviderPayment(
        provider_payment_id=str(body["id"])[:64],
        reference=str(body.get("external_reference") or "")[:64],
        outcome=outcome,
        returned_reason=returned,
        method=method,
        amount=amount,
        fee=fee,
        installments=installments if type(installments) is int and 1 <= installments <= 24 else 1,
        authorization_code=str(body.get("authorization_code") or "")[:40],
        paid_at=paid_at,
    )


def order_amount(centavos_value: int) -> str:
    """The Orders API's amount: a string with two decimals."""
    whole, cents = divmod(centavos_value, 100)
    return f"{whole}.{cents:02d}"


def parse_order(body: Any) -> ProviderOrder:
    """Mercado Pago's order of a terminal as the app reads it; anything malformed is ``invalid_answer``."""
    if not isinstance(body, dict) or not _ORDER_ID.match(str(body.get("id") or "")):
        return ProviderOrder(error="invalid_answer")
    payments = (body.get("transactions") or {}).get("payments") if isinstance(body.get("transactions"), dict) else None
    payment = payments[0] if isinstance(payments, list) and payments and isinstance(payments[0], dict) else {}
    amount = centavos(payment.get("paid_amount") or payment.get("amount"))
    if amount is None:
        return ProviderOrder(error="invalid_answer")
    status = str(body.get("status") or "")
    outcome = _ORDER_OUTCOMES.get(status, WAITING)
    if outcome == PAID and str(payment.get("status") or "processed") != "processed":
        outcome = WAITING
    method_info = payment.get("payment_method") if isinstance(payment.get("payment_method"), dict) else {}
    kind = str(method_info.get("type") or "")
    method = kind if kind in ("credit_card", "debit_card") else ""
    installments = method_info.get("installments")
    paid_at = None
    if outcome == PAID:
        try:
            paid_at = datetime.fromisoformat(str(body.get("last_updated_date") or ""))
        except ValueError:
            return ProviderOrder(error="invalid_answer")
        if paid_at.tzinfo is None:
            return ProviderOrder(error="invalid_answer")
    return ProviderOrder(
        order_id=str(body["id"])[:64],
        reference=str(body.get("external_reference") or "")[:64],
        outcome=outcome,
        detail=str(payment.get("status_detail") or body.get("status_detail") or "")[:40],
        method=method,
        amount=amount,
        installments=installments if type(installments) is int and 1 <= installments <= 12 else 1,
        payment_id=str(payment.get("id") or "")[:64],
        nsu=re.sub(r"[^0-9A-Za-z]", "", str(payment.get("reference_id") or ""))[:40],
        paid_at=paid_at,
    )


def error_code(status: int) -> str:
    if status in (401, 403):
        return "not_connected"
    if status == 429:
        return "rate_limited"
    if status >= 500:
        return "network_error"
    return "provider_error"


def _secret(name: str) -> str:
    from skeleton.service_api.app_secrets import AppSecretService

    secret = AppSecretService().get(actor=None, name=name)
    return secret.reveal() if secret is not None else ""


def _call(
    method: str, path: str, *, token: str, body: Any = None, key: str = "", extra: tuple[tuple[str, str], ...] = ()
) -> tuple[int, Any]:
    """One call to the API with the clinic's token; ``(0, None)`` for a network failure."""
    from skeleton.service_api.outbound import OutboundService

    headers = [("Authorization", f"Bearer {token}"), ("Accept", "application/json"), *extra]
    if body is not None:
        headers.append(("Content-Type", "application/json"))
    if key:
        headers.append(("X-Idempotency-Key", key))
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


class WebhookVerifier:
    """The verifier of Mercado Pago's notices, called by the core in ``system_context`` of the organization.

    A notice is accepted only signed with the clinic's own secret key: a clinic without the secret,
    a wrong signature or a body that is not a JSON object answers 401 and nothing is written. The
    event id is the notice's own id (one per change, the same on retries). Nothing of the body,
    the headers or the secret is logged.
    """

    def verify(self, request: Any) -> Any:
        from skeleton.service_api.inbound_webhooks import InboundEvent, InboundRejected

        secret = _secret(WEBHOOK_SECRET_NAME)
        if not secret:
            raise InboundRejected("not_configured")
        try:
            payload = request.json()
        except ValueError:
            raise InboundRejected("invalid_body") from None
        if not isinstance(payload, dict):
            raise InboundRejected("invalid_body")
        request_id = request.header(REQUEST_ID_HEADER)[:120]
        data_id = notice_data_id(request.query, payload)
        if not signature_ok(
            header=request.header(SIGNATURE_HEADER), data_id=data_id, request_id=request_id, secret=secret
        ):
            raise InboundRejected("invalid_signature")
        event = str(payload.get("id") or request_id or data_id)[:120]
        if not event:
            raise InboundRejected("invalid_body")
        return InboundEvent(event_id=f"mp:{event}", event_type=str(payload.get("type") or "")[:40])

    def challenge(self, request: Any) -> str | None:
        return None


class MercadoPagoBackend:
    provider = "mercadopago"

    def create_link(self, *, request: LinkRequest) -> LinkResult:
        token = _secret(TOKEN_SECRET_NAME)
        if not token:
            return LinkResult(error="not_connected")
        payload = {
            "items": [
                {
                    "id": request.reference,
                    "title": request.title[:120],
                    "quantity": 1,
                    "currency_id": "BRL",
                    "unit_price": reais(request.amount),
                }
            ],
            "external_reference": request.reference,
            "expires": True,
            "expiration_date_to": request.expires_at.isoformat(timespec="milliseconds"),
            "payment_methods": {
                "excluded_payment_types": [{"id": kind} for kind in _EXCLUDED[request.methods]],
                "installments": request.max_installments,
            },
        }
        status, answer = _call("POST", "/checkout/preferences", token=token, body=payload, key=request.reference)
        if status == 0:
            return LinkResult(error="network_error")
        if not 200 <= status < 300:
            return LinkResult(error=error_code(status))
        if not isinstance(answer, dict):
            return LinkResult(error="invalid_answer")
        url = str(answer.get("init_point") or "")
        if not answer.get("id") or not url.startswith(PAGE_PREFIXES) or len(url) > 500:
            return LinkResult(error="invalid_answer")
        return LinkResult(provider_ref=str(answer["id"])[:120], url=url)

    def fetch(self, *, provider_payment_id: str) -> ProviderPayment:
        if not _PAYMENT_ID.match(provider_payment_id or ""):
            return ProviderPayment(error="invalid_answer")
        token = _secret(TOKEN_SECRET_NAME)
        if not token:
            return ProviderPayment(error="not_connected")
        status, answer = _call("GET", f"/v1/payments/{provider_payment_id}", token=token)
        if status == 0:
            return ProviderPayment(error="network_error")
        if not 200 <= status < 300:
            return ProviderPayment(error=error_code(status))
        return parse_payment(answer)

    def verifier(self) -> WebhookVerifier:
        return WebhookVerifier()

    def notice_payment_id(self, payload: Any) -> str:
        """A notice of the "payment" topic names the payment in ``data.id``; anything else is ignored."""
        if not isinstance(payload, dict) or payload.get("type") != "payment":
            return ""
        value = notice_data_id({}, payload)
        return value if _PAYMENT_ID.match(value) else ""

    # ---------------------------------------------------------------- terminal (#115)

    def create_order(self, *, request: TerminalRequest) -> OrderResult:
        token = _secret(TOKEN_SECRET_NAME)
        if not token:
            return OrderResult(error="not_connected")
        payment_method: dict[str, Any] = {}
        if request.card_type in ("debit_card", "credit_card"):
            payment_method["default_type"] = request.card_type
        if request.card_type == "credit_card" and request.installments > 1:
            payment_method["default_installments"] = request.installments
            payment_method["installments_cost"] = "seller"
        config: dict[str, Any] = {"point": {"terminal_id": request.terminal_id, "print_on_terminal": "seller_ticket"}}
        if payment_method:
            config["payment_method"] = payment_method
        payload = {
            "type": "point",
            "external_reference": request.reference,
            "expiration_time": ORDER_EXPIRATION,
            "description": request.description[:150],
            "transactions": {"payments": [{"amount": order_amount(request.amount)}]},
            "config": config,
        }
        status, answer = _call("POST", "/v1/orders", token=token, body=payload, key=request.reference)
        if status == 0:
            return OrderResult(error="network_error")
        if status == 409:
            return OrderResult(error="terminal_busy")
        if not 200 <= status < 300:
            return OrderResult(error=error_code(status))
        if not isinstance(answer, dict) or not _ORDER_ID.match(str(answer.get("id") or "")):
            return OrderResult(error="invalid_answer")
        return OrderResult(order_id=str(answer["id"]))

    def cancel_order(self, *, order_id: str, reference: str) -> OrderResult:
        if not _ORDER_ID.match(order_id or ""):
            return OrderResult(error="invalid_answer")
        token = _secret(TOKEN_SECRET_NAME)
        if not token:
            return OrderResult(error="not_connected")
        status, answer = _call(
            "POST",
            f"/v1/orders/{order_id}/cancel",
            token=token,
            key=f"cancel-{reference}",
            extra=(("x-allow-cancelable-status", "at_terminal"),),
        )
        if status == 0:
            return OrderResult(order_id=order_id, error="network_error")
        if status == 409:
            return OrderResult(order_id=order_id, error="cannot_cancel")
        if not 200 <= status < 300:
            return OrderResult(order_id=order_id, error=error_code(status))
        done = status == 200 and isinstance(answer, dict) and answer.get("status") == "canceled"
        return OrderResult(order_id=order_id, cancelled=done)

    def fetch_order(self, *, order_id: str) -> ProviderOrder:
        if not _ORDER_ID.match(order_id or ""):
            return ProviderOrder(error="invalid_answer")
        token = _secret(TOKEN_SECRET_NAME)
        if not token:
            return ProviderOrder(error="not_connected")
        status, answer = _call("GET", f"/v1/orders/{order_id}", token=token)
        if status == 0:
            return ProviderOrder(error="network_error")
        if not 200 <= status < 300:
            return ProviderOrder(error=error_code(status))
        return parse_order(answer)

    def notice_order_id(self, payload: Any) -> str:
        """A notice of the "order" topic names the order in ``data.id``; anything else is ignored."""
        if not isinstance(payload, dict) or payload.get("type") != "order":
            return ""
        value = notice_data_id({}, payload)
        return value if _ORDER_ID.match(value) else ""
