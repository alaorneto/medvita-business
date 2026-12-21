"""The Asaas provider (#188), against the core's ``outbound_double``: link, notice, ask, register.

The notice carries only the clinic's static token; the payment is asked to Asaas before anything is
registered. The CI never calls Asaas.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from django.test import Client

from skeleton.testing.jobs import run_pending_jobs
from skeleton.testing.outbound import outbound_double

from ..backends.asaas import parse_payment
from ..service_api import OnlinePaymentsService
from . import scenario

KEY = "$aact_prod_000000000000000000000000000000"
TOKEN = "token-do-webhook-da-clinica-0123456789"  # noqa: S105 - a test value
API = "https://api.asaas.com/v3"
PAGE = "https://www.asaas.com/c/abc123def456"
LINK_ID = "abc123def456"


def asaas_payment(payment_id: str = "pay_080225913252", status: str = "RECEIVED", **values: Any) -> dict[str, Any]:
    body = {
        "object": "payment",
        "id": payment_id,
        "status": status,
        "value": 250.0,
        "netValue": 249.01,
        "billingType": "PIX",
        "paymentLink": LINK_ID,
        "externalReference": None,
        "paymentDate": "2026-12-18",
        "clientPaymentDate": "2026-12-18",
        "customer": "cus_000005219613",
    }
    body.update(values)
    return body


@pytest.mark.parametrize(
    ("status", "outcome", "reason"),
    [
        ("RECEIVED", "paid", ""),
        ("CONFIRMED", "paid", ""),
        ("PENDING", "waiting", ""),
        ("OVERDUE", "waiting", ""),
        ("REFUND_IN_PROGRESS", "waiting", ""),
        ("REFUNDED", "returned", "refunded"),
        ("CHARGEBACK_REQUESTED", "returned", "charged_back"),
    ],
)
def test_the_states_of_asaas(status, outcome, reason):
    found = parse_payment(asaas_payment(status=status))
    assert (found.outcome, found.returned_reason, found.link_ref, found.fee) == (outcome, reason, LINK_ID, 99)
    assert parse_payment({"id": "1234"}).error == "invalid_answer"
    assert parse_payment(asaas_payment(billingType="BOLETO")).method == ""


@pytest.fixture
def asaas(clinic, settings):
    from cryptography.fernet import Fernet

    settings.APP_SECRET_ENCRYPTION_KEYS = [Fernet.generate_key().decode()]
    ready = scenario.build(clinic, provider="asaas")
    clinic.write_app_secret("med_online_payments", "asaas_api_key", KEY)
    clinic.write_app_secret("med_online_payments", "asaas_webhook_token", TOKEN)
    return ready


def notify(ready, payment_id: str, *, token: str = TOKEN, notice: str = "evt_1", answers=()) -> int:
    body = {"id": notice, "event": "PAYMENT_RECEIVED", "payment": {"object": "payment", "id": payment_id}}
    response = Client().post(
        f"/hooks/{ready.clinic.org_a.pk}/med_online_payments/asaas/",
        json.dumps(body).encode(),
        content_type="application/json",
        headers={"asaas-access-token": token},
    )
    with outbound_double() as outbound:
        for status, answer in answers:
            outbound.respond("GET", f"{API}/payments/{payment_id}", status=status, json=answer)
        run_pending_jobs()
    return response.status_code


def test_the_link_pays_the_charge_once_and_a_refund_reverses_it(asaas):
    ready = asaas
    with ready.clinic.as_user(ready.side.reception) as actor:
        assert OnlinePaymentsService().account(actor=actor).provider == "asaas"
        created = OnlinePaymentsService().create_link(
            actor=actor, charge_id=ready.charge.sysid, methods="all", idempotency_key="asaas"
        )
    with outbound_double() as outbound:
        outbound.respond("GET", f"{API}/paymentLinks?name=Conta%20{ready.charge.code}&limit=100", json={"data": []})
        outbound.respond("POST", f"{API}/paymentLinks", json={"id": LINK_ID, "url": PAGE, "active": True})
        run_pending_jobs()
    listing, sent = outbound.requests
    assert sent.headers["access_token"] == KEY and KEY not in sent.url and KEY not in listing.url
    body = json.loads(sent.body)
    assert (body["value"], body["billingType"], body["chargeType"], body["externalReference"]) == (
        250.0,
        "UNDEFINED",
        "DETACHED",
        str(created.sysid),
    )
    link = ready.read_link(created.sysid)
    assert (link.status, link.url) == ("open", PAGE)

    assert notify(ready, "pay_080225913252", token="outro-token-qualquer-0123456789") == 401
    assert ready.read_charge()[1] == ()
    assert notify(ready, "pay_080225913252", notice="evt_2", answers=((200, asaas_payment(status="PENDING")),)) == 200
    assert ready.read_charge()[1] == ()
    notify(ready, "pay_080225913252", notice="evt_3", answers=((200, asaas_payment()),))
    notify(ready, "pay_080225913252", notice="evt_4", answers=((200, asaas_payment()),))
    charge, (payment,) = ready.read_charge()
    assert (charge.status, payment.method, payment.amount) == ("paid", "pix", 25000)
    notify(ready, "pay_080225913252", notice="evt_5", answers=((200, asaas_payment(status="REFUNDED")),))
    charge, (payment,) = ready.read_charge()
    assert (charge.status, payment.status) == ("open", "reversed")
    assert ready.read_link(created.sysid).reason == "refunded"


def test_a_retried_link_job_reuses_the_link_asaas_already_made(asaas):
    ready = asaas
    with ready.clinic.as_user(ready.side.reception) as actor:
        created = OnlinePaymentsService().create_link(
            actor=actor, charge_id=ready.charge.sysid, methods="pix", idempotency_key="again"
        )
    existing = {"id": LINK_ID, "url": PAGE, "externalReference": str(created.sysid), "deleted": False}
    with outbound_double() as outbound:
        outbound.respond(
            "GET", f"{API}/paymentLinks?name=Conta%20{ready.charge.code}&limit=100", json={"data": [existing]}
        )
        run_pending_jobs()
    assert len(outbound.requests) == 1
    assert ready.read_link(created.sysid).url == PAGE
