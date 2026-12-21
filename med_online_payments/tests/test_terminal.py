"""The charge on a Mercado Pago Point terminal (#115), against the core's ``outbound_double``.

The terminal is the provider's sandbox one; the order's notice is signed like the payments' with
the clinic's secret. The CI never calls Mercado Pago.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from datetime import UTC, datetime
from typing import Any

import pytest
from django.test import Client
from django.urls import reverse

from skeleton.service_api import Conflict, InvalidInput
from skeleton.testing.jobs import run_pending_jobs
from skeleton.testing.outbound import outbound_double

from ..service_api import OnlinePaymentsService, TerminalInfo
from . import scenario
from .scenario import SECRET

ready = scenario.ready
TERMINAL = "NEWLAND_N950__SBX0000001"
ORDERS = "https://api.mercadopago.com/v1/orders"


def oid(key: str) -> str:
    """The order id the double gives for the terminal charge sent with ``key``."""
    return f"ORD{key.upper():0<26}"


def order(row: Any, order_id: str, status: str = "processed", **payment: Any) -> dict[str, Any]:
    """Mercado Pago's order of the terminal charge; ``payment`` overrides the credit card approved."""
    body = {
        "id": "PAY01JQ4S4KY8HWQ6NA5PXB65B3D3",
        "amount": f"{row.amount // 100}.{row.amount % 100:02d}",
        "paid_amount": f"{row.amount // 100}.{row.amount % 100:02d}",
        "status": "processed" if status == "processed" else status,
        "status_detail": "accredited" if status == "processed" else status,
        "reference_id": "123456789980",
        "payment_method": {"type": "credit_card", "installments": 1, "id": "visa"},
        "card": {"first_digits": "123456", "last_digits": "1234"},
    }
    body.update(payment)
    return {
        "id": order_id,
        "type": "point",
        "external_reference": str(row.sysid),
        "status": status,
        "status_detail": status,
        "last_updated_date": "2026-12-18T10:15:00.000-03:00",
        "transactions": {"payments": [body]},
    }


def send(ready, *, key: str = "t1", card_type: str = "credit_card", answer: Any = None, status: int = 201) -> Any:
    with ready.clinic.as_user(ready.side.reception) as actor:
        row = OnlinePaymentsService().charge_on_terminal(
            actor=actor,
            charge_id=ready.charge.sysid,
            terminal_id=TERMINAL,
            card_type=card_type,
            installments=1,
            idempotency_key=key,
        )
    with outbound_double() as outbound:
        outbound.respond(
            "POST", ORDERS, status=status, json=answer if answer is not None else {"id": oid(key), "status": "created"}
        )
        run_pending_jobs()
    ready.sent = outbound.requests
    return read(ready, row.sysid)


def read(ready, row_id: Any) -> Any:
    with ready.clinic.as_user(ready.side.reception) as actor:
        rows = OnlinePaymentsService().terminal_charges_for_charge(actor=actor, charge_id=ready.charge.sysid)
    return next(row for row in rows if row.sysid == row_id)


def notify_order(ready, order_id: str, *, notice_id: int, answers: tuple[tuple[int, Any], ...]) -> Any:
    body = {"id": notice_id, "type": "order", "action": "order.processed", "data": {"id": order_id}}
    ts, request_id = str(int(datetime.now(UTC).timestamp() * 1000)), f"req-{notice_id}"
    text = f"id:{order_id.lower()};request-id:{request_id};ts:{ts};"
    digest = hmac.new(SECRET.encode(), text.encode(), hashlib.sha256).hexdigest()
    response = Client().post(
        f"{ready.hook()}?data.id={order_id}&type=order",
        json.dumps(body).encode(),
        content_type="application/json",
        headers={"x-request-id": request_id, "x-signature": f"ts={ts},v1={digest}"},
    )
    with outbound_double() as outbound:
        for status, answer in answers:
            outbound.respond("GET", f"{ORDERS}/{order_id}", status=status, json=answer)
        run_pending_jobs()
    return response


@pytest.fixture
def point(ready, settings):
    ready.connect(settings)
    service = OnlinePaymentsService()
    with ready.clinic.as_user(ready.side.reception) as actor:
        account = service.account(actor=actor)
        with pytest.raises(InvalidInput):
            service.configure_terminals(
                actor=actor, terminals=(TerminalInfo("maquininha da recepção", ""),), expected_revision=account.revision
            )
        account = service.configure_terminals(
            actor=actor, terminals=(TerminalInfo(TERMINAL, "Recepção"),), expected_revision=account.revision
        )
    assert account.terminals == (TerminalInfo(TERMINAL, "Recepção"),)
    return ready


def test_the_paid_order_registers_the_payment_once_and_a_refund_reverses_it(point):
    row = send(point)
    assert row.status == "at_terminal"
    (call,) = point.sent
    sent = json.loads(call.body)
    assert sent["type"] == "point" and sent["external_reference"] == str(row.sysid)
    assert sent["transactions"]["payments"] == [{"amount": "250.00"}]
    assert sent["config"]["point"]["terminal_id"] == TERMINAL
    assert sent["config"]["payment_method"] == {"default_type": "credit_card"}
    assert call.headers["X-Idempotency-Key"] == str(row.sysid)
    order_id = oid("t1")
    with point.clinic.as_user(point.side.reception) as actor, pytest.raises(Conflict):
        OnlinePaymentsService().charge_on_terminal(
            actor=actor,
            charge_id=point.charge.sysid,
            terminal_id=TERMINAL,
            card_type="any",
            installments=1,
            idempotency_key="second",
        )
    assert notify_order(point, order_id, notice_id=1, answers=((200, order(row, order_id)),)).status_code == 200
    paid = read(point, row.sysid)
    assert (paid.status, paid.reason) == ("paid", "")
    charge, (payment,) = point.read_charge()
    assert (charge.status, payment.method, payment.amount, payment.authorization_code) == (
        "paid",
        "credit_card",
        25000,
        "123456789980",
    )
    notify_order(point, order_id, notice_id=2, answers=((200, order(row, order_id)),))
    assert len(point.read_charge()[1]) == 1
    notify_order(point, order_id, notice_id=3, answers=((200, order(row, order_id, status="refunded")),))
    assert read(point, row.sysid).status == "returned"
    charge, (payment,) = point.read_charge()
    assert (charge.status, payment.status) == ("open", "reversed")


def test_a_refused_card_nobody_paying_and_the_cancellations_close_the_charge(point):
    refused = send(point, key="r1")
    order_id = oid("r1")
    notify_order(
        point,
        order_id,
        notice_id=10,
        answers=((200, order(refused, order_id, status="failed", status_detail="insufficient_amount")),),
    )
    assert (read(point, refused.sysid).status, read(point, refused.sysid).reason) == ("failed", "insufficient_amount")
    late = send(point, key="e1")
    order_id = oid("e1")
    notify_order(point, order_id, notice_id=11, answers=((200, order(late, order_id, status="expired")),))
    assert read(point, late.sysid).status == "expired"
    assert len(point.read_charge()[1]) == 0
    busy = send(point, key="b1", status=409, answer={"errors": [{"code": "already_queued_order_for_terminal"}]})
    assert (busy.status, busy.reason) == ("failed", "terminal_busy")
    waiting = send(point, key="c1")
    service = OnlinePaymentsService()
    with point.clinic.as_user(point.side.reception) as actor:
        cancelling = service.cancel_terminal_charge(
            actor=actor, terminal_charge_id=waiting.sysid, expected_revision=waiting.revision
        )
    assert cancelling.status == "cancelling"
    with outbound_double() as outbound:
        outbound.respond("POST", f"{ORDERS}/{oid('c1')}/cancel", status=200, json={"status": "canceled"})
        run_pending_jobs()
    (call,) = outbound.requests
    assert call.headers["x-allow-cancelable-status"] == "at_terminal"
    assert (read(point, waiting.sysid).status, read(point, waiting.sysid).reason) == ("cancelled", "canceled_by_api")


def test_the_panel_sends_the_balance_to_the_terminal(point):
    page = Client()
    page.force_login(point.side.reception)
    url = reverse("med_finance:charge", args=(point.clinic.org_a.pk, point.charge.sysid))
    assert "Cobrar R$ 250,00 na maquininha" in page.get(url).content.decode()
    send_url = reverse("med_online_payments:terminal_send", args=(point.clinic.org_a.pk, point.charge.sysid))
    response = page.post(send_url, {"terminal_id": TERMINAL, "card_type": "debit_card", "nonce": "1"}, follow=True)
    text = response.content.decode()
    assert response.status_code == 200 and "Cobrança enviada à maquininha." in text and "Enviando" in text
