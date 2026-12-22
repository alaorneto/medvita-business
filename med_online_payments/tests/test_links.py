"""The payment link (#114): Mercado Pago's page, its signed notice and the payment registered on the charge.

The signature check and the reading of Mercado Pago's payment are tested on their own; the webhook's
route (``/hooks/<org>/med_online_payments/mercadopago/``) is tested end to end, with the provider
always the core's ``outbound_double``.
"""

from __future__ import annotations

import hashlib
import hmac
import json

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from applications.med_finance.service_api import FinanceService
from skeleton.service_api import Conflict, Forbidden, NotFound

from ..backends.mercadopago import manifest, parse_payment, signature_ok
from ..service_api import OnlinePaymentsService
from . import scenario
from .scenario import PAGE, SECRET, mp_payment

ready = scenario.ready


def test_mercado_pago_signature(subtests):
    """Unit: the HMAC of ``id``, ``request-id`` and ``ts``; anything else is refused."""
    text = manifest(data_id="123", request_id="req", ts="1700")
    assert text == "id:123;request-id:req;ts:1700;"
    assert manifest(data_id="ABC", request_id="", ts="1") == "id:abc;ts:1;"
    good = "ts=1700,v1=" + hmac.new(SECRET.encode(), text.encode(), hashlib.sha256).hexdigest()
    assert signature_ok(header=good, data_id="123", request_id="req", secret=SECRET)
    for name, header, data_id, secret in (
        ("another secret", good, "123", "outro"),
        ("another payment", good, "124", SECRET),
        ("no secret", good, "123", ""),
        ("no header", "", "123", SECRET),
        ("no ts", good.replace("ts=1700,", ""), "123", SECRET),
    ):
        with subtests.test(name):
            assert not signature_ok(header=header, data_id=data_id, request_id="req", secret=secret)


def test_reading_mercado_pago_payments(subtests):
    """Unit: the method, the amount in centavos, the clinic's fee and the outcome."""

    class Link:
        sysid, amount = "ref", 25000

    pix = parse_payment(mp_payment(Link))
    assert (pix.outcome, pix.method, pix.amount, pix.fee, pix.reference) == ("paid", "pix", 25000, 248, "ref")
    card = parse_payment(
        mp_payment(
            Link, payment_type_id="credit_card", payment_method_id="visa", installments=3, authorization_code="A1"
        )
    )
    assert (card.method, card.installments, card.authorization_code) == ("credit_card", 3, "A1")
    with subtests.test("account money is not a method of the desk"):
        assert parse_payment(mp_payment(Link, payment_type_id="account_money")).method == ""
    with subtests.test("refunded"):
        refunded = parse_payment(mp_payment(Link, status="refunded"))
        assert (refunded.outcome, refunded.returned_reason) == ("returned", "refunded")
    with subtests.test("pending waits"):
        assert parse_payment(mp_payment(Link, status="pending", date_approved=None)).outcome == "waiting"
    with subtests.test("naive approval time"):
        assert parse_payment(mp_payment(Link, date_approved="2026-12-18T10:15:00")).error == "invalid_answer"
    with subtests.test("not a payment"):
        assert parse_payment([]).error == "invalid_answer"


def test_the_link_opens_with_the_page_of_mercado_pago(ready, settings):
    """Integration: the job creates the preference with the link's reference, without boleto, and opens the link."""
    ready.connect(settings)
    link = ready.link(methods="pix")
    assert (link.status, link.url, link.amount, link.max_installments) == ("open", PAGE, 25000, 1)
    (sent,) = ready.sent
    body = json.loads(sent.body)
    assert body["external_reference"] == str(link.sysid) and body["items"][0]["unit_price"] == 250.0
    assert {"id": "ticket"} in body["payment_methods"]["excluded_payment_types"]
    assert {"id": "credit_card"} in body["payment_methods"]["excluded_payment_types"]
    assert sent.headers["X-Idempotency-Key"] == str(link.sysid)
    assert "Maria" not in sent.body.decode()


def test_a_charge_has_one_live_link_and_a_refusal_fails_it(ready, settings, subtests):
    ready.connect(settings)
    with subtests.test("a refused token leaves the link failed with the code"):
        failed = ready.link(key="first", status=401, answer={"message": "invalid token"})
        assert (failed.status, failed.reason, failed.url) == ("failed", "not_connected", "")
    link = ready.link(key="second")
    with subtests.test("a second live link is refused"):
        with ready.clinic.as_user(ready.side.reception) as actor, pytest.raises(Conflict) as refused:
            OnlinePaymentsService().create_link(
                actor=actor, charge_id=ready.charge.sysid, methods="all", idempotency_key="third"
            )
        assert refused.value.code == "link_exists"
    with subtests.test("cancelled, it gives room to another"):
        with ready.clinic.as_user(ready.side.reception) as actor:
            OnlinePaymentsService().cancel_link(actor=actor, link_id=link.sysid, expected_revision=link.revision)
        page = Client()
        page.force_login(ready.side.reception)
        text = page.get(reverse("med_finance:charge", args=(ready.clinic.org_a.pk, ready.charge.sysid)))
        assert "Refazer link de R$ 250,00" in text.content.decode()
        assert ready.link(key="fourth").status == "open"


def test_a_paid_link_registers_the_payment_once_and_a_refund_reverses_it(ready, settings):
    """Integration: the signed notice, the payment fetched, registered without an open session, then refunded."""
    ready.connect(settings)
    link = ready.link()
    first = ready.notify("1234567890", answers=((200, mp_payment(link)),))
    assert first.status_code == 200
    paid = ready.read_link(link.sysid)
    assert (paid.status, paid.reason) == ("paid", "")
    charge, (payment,) = ready.read_charge()
    assert (charge.status, charge.balance) == ("paid", 0)
    assert (payment.origin, payment.method, payment.amount, payment.fee) == ("med_online_payments", "pix", 25000, 248)
    assert payment.session_id is None
    with ready.clinic.as_user(ready.side.admin) as admin:  # #117: the ledger shows the provider's fee
        from skeleton.contrib.ledger.service_api import LedgerService

        ledger = LedgerService()
        fees = next(
            item.account_id for item in ledger.account_keys(actor=admin) if item.code == "med_finance.payment_fees"
        )
        day = payment.received_at.astimezone(timezone.get_current_timezone()).date()
        lines = ledger.account_statement(actor=admin, account_id=fees, start=day, end=day).page.items
        assert [(line.debit, line.credit) for line in lines] == [(248, 0)]
    with ready.clinic.as_user(ready.side.reception) as actor:  # the desk's session was never opened
        assert FinanceService().current_session(actor=actor) is None
    again = ready.notify("1234567890", answers=((200, mp_payment(link)),))
    assert again.status_code == 200 and again.json().get("duplicate") is True
    later = ready.notify("1234567890", notice_id=100, answers=((200, mp_payment(link)),))
    assert later.status_code == 200 and len(ready.read_charge()[1]) == 1
    ready.notify("1234567890", notice_id=101, answers=((200, mp_payment(link, status="refunded")),))
    returned = ready.read_link(link.sysid)
    charge, (payment,) = ready.read_charge()
    assert (returned.status, returned.reason) == ("returned", "refunded")
    assert (charge.status, charge.balance) == ("open", 25000)
    assert payment.reversed_at is not None


def test_a_payment_that_does_not_fit_the_charge_is_kept_for_the_reception(ready, settings):
    ready.connect(settings)
    link = ready.link()
    ready.notify("555", answers=((200, mp_payment(link, "555", transaction_amount=100.0)),))
    kept = ready.read_link(link.sysid)
    assert (kept.status, kept.reason, kept.payment_id) == ("paid", "amount_mismatch", None)
    assert ready.read_charge()[0].balance == 25000


def test_the_webhook_refuses_what_mercado_pago_did_not_sign(ready, settings, subtests):
    """Negative: no secret, another secret, no signature or another clinic answer 401 and register nothing."""
    link = ready.link()
    with subtests.test("no webhook secret written yet"):
        assert ready.notify("1234567890").status_code == 401
    ready.connect(settings)
    with subtests.test("signed with another secret"):
        assert ready.notify("1234567890", secret="outro-segredo").status_code == 401
    with subtests.test("no signature"):
        assert ready.notify("1234567890", signed=False).status_code == 401
    with subtests.test("organization B has no secret"):
        assert ready.notify("1234567890", organization=ready.clinic.org_b).status_code in (401, 404)
    assert ready.fetched == [] and ready.read_charge()[0].balance == 25000
    assert ready.read_link(link.sysid).status in ("open", "failed")


def test_who_does_not_write_the_account_does_not_create_a_link(ready, settings, subtests):
    ready.connect(settings)
    with subtests.test("a doctor without the account"):
        with ready.clinic.as_user(ready.side.doctor) as actor, pytest.raises((NotFound, Forbidden)):
            OnlinePaymentsService().create_link(
                actor=actor, charge_id=ready.charge.sysid, methods="all", idempotency_key="x"
            )
    with subtests.test("the charge page shows the panel to the reception"):
        page = Client()
        page.force_login(ready.side.reception)
        response = page.get(reverse("med_finance:charge", args=(ready.clinic.org_a.pk, ready.charge.sysid)))
        assert response.status_code == 200 and "Gerar link de R$ 250,00" in response.content.decode()
    with subtests.test("the settings page shows the webhook address"):
        page = Client()
        page.force_login(ready.side.admin)
        response = page.get(reverse("med_online_payments:settings_account", args=(ready.clinic.org_a.pk,)))
        hook = f"/hooks/{ready.clinic.org_a.pk}/med_online_payments/mercadopago/"
        assert response.status_code == 200 and hook in response.content.decode()
