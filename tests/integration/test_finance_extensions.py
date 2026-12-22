"""What the fiscal and payment apps add to the pages of the finance (#231): panels, tab, link, notices and reversal."""

from __future__ import annotations

import pytest
from django.test import Client
from django.urls import reverse

from applications.med_finance import service_api as finance
from applications.med_finance.service_api import FinanceService
from applications.med_health_receipt.service_api import HealthReceiptService
from applications.med_health_receipt.tests import scenario as health_receipt
from applications.med_nfse.service_api import NfseService
from applications.med_nfse.tests import scenario as nfse
from applications.med_online_payments.tests import scenario as online_payments
from applications.med_online_payments.tests.scenario import PAGE

nfse_scenario = nfse.scenario

# The registries and the slots of medvita-core#465: before that release these contributions do not show.
needs_registries = pytest.mark.skipif(
    not hasattr(finance, "register_payment_link"), reason="Needs the Medvita Core that offers the registries (#465)."
)


def text_of(person, name: str, *args) -> str:
    client = Client()
    client.force_login(person)
    response = client.get(reverse(f"med_finance:{name}", args=args))
    assert response.status_code == 200
    return response.content.decode()


def receipt_of(clinic, actor_user, payment) -> object:
    with clinic.as_user(actor_user) as actor:
        return FinanceService().issue_receipt(actor=actor, payment_id=payment.sysid, idempotency_key="receipt")


def test_the_payment_receipt_shows_the_invoice_of_its_payment(nfse_scenario):
    ready = nfse_scenario
    ready.configure()
    paid = ready.pay(ready.patient())
    receipt = receipt_of(ready.clinic, ready.side.reception, paid)
    before = text_of(ready.side.finance, "receipt", ready.clinic.org_a.pk, receipt.sysid)
    assert 'data-panel="med_nfse.receipt_invoice"' not in before
    ready.review()
    page = text_of(ready.side.finance, "receipt", ready.clinic.org_a.pk, receipt.sysid)
    assert 'data-panel="med_nfse.receipt_invoice"' in page and "Em revisão" in page
    # Who reads the desk but not the invoices sees the receipt without the panel.
    page = text_of(ready.side.reception, "receipt", ready.clinic.org_a.pk, receipt.sysid)
    assert 'data-panel="med_nfse.receipt_invoice"' not in page


def test_the_payment_receipt_shows_its_receita_saude(clinic):
    ready = health_receipt.build(clinic)
    ready.configure()
    paid = ready.pay(ready.patient())
    ready.review()
    receipt = receipt_of(clinic, ready.side.reception, paid)
    page = text_of(ready.side.finance, "receipt", clinic.org_a.pk, receipt.sysid)
    assert 'data-panel="med_health_receipt.payment_receipt"' in page
    with clinic.as_user(ready.side.finance) as actor:
        (row,) = HealthReceiptService().receipts(actor=actor)
    assert row.payment_id == paid.sysid


@needs_registries
def test_reversing_a_payment_says_what_happens_to_the_invoice(nfse_scenario):
    ready = nfse_scenario
    ready.configure()
    paid = ready.pay(ready.patient())
    with ready.clinic.as_user(ready.side.finance) as actor:
        assert FinanceService().reversal_check(actor=actor, payment_id=paid.sysid).effects == ()
    ready.review()
    with ready.clinic.as_user(ready.side.finance) as actor:
        found = FinanceService().reversal_check(actor=actor, payment_id=paid.sysid)
        assert found.effects == ("A NFS-e deste pagamento é descartada sem envio.",)
    ready.emit(ready.only())
    with ready.clinic.as_user(ready.side.finance) as actor:
        found = FinanceService().reversal_check(actor=actor, payment_id=paid.sysid)
        assert NfseService().invoices(actor=actor)[0].status == "issued"
    assert found.effects == ("O cancelamento da NFS-e é pedido ao emissor nacional.",) and len(found.follow_ups) == 1


@needs_registries
def test_the_reminder_carries_the_live_link_and_the_finance_has_the_reconciliation_tab(clinic, settings):
    ready = online_payments.build(clinic)
    ready.connect(settings)
    with clinic.as_user(ready.side.reception) as actor:
        assert PAGE not in FinanceService().reminder_draft(actor=actor, charge_id=ready.charge.sysid).text
    ready.link()
    with clinic.as_user(ready.side.reception) as actor:
        assert PAGE in FinanceService().reminder_draft(actor=actor, charge_id=ready.charge.sysid).text
    tab = reverse("med_online_payments:reconciliation", args=(clinic.org_a.pk,))
    assert tab in text_of(ready.side.admin, "charges", clinic.org_a.pk)
    assert tab not in text_of(ready.side.reception, "charges", clinic.org_a.pk)
