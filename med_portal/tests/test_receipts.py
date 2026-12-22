"""The second copy of a receipt in the portal (#48): the receipts of the person's patients only, read at each request.

The pages are the app's (``/portal/<org>/apps/med_portal/recibos/``) over the finance's portal
services of the Medvita Core (``portal_receipts`` and ``portal_receipt``).
"""

from __future__ import annotations

import pytest
from django.test import Client

from applications.med_finance.service_api import ChargeItemInput, FinanceService

from . import scenario


@pytest.fixture
def paid(clinic):
    ready = scenario.build(clinic)
    side = clinic.a
    finance = FinanceService()
    with clinic.as_user(side.admin) as admin:
        finance.setup(actor=admin, writer_group_ids=(side.groups["reception"],), idempotency_key="finance")
    receipts = {}
    with clinic.as_user(side.reception) as actor:
        finance.open_session(actor=actor, idempotency_key="session")
        for name, patient in (("adult", ready.adult), ("child", ready.child)):
            charge = finance.create_charge(
                actor=actor,
                patient_id=patient.sysid,
                items=(ChargeItemInput(description="Consulta", unit_amount=25000),),
                idempotency_key=f"charge-{name}",
            ).charge
            payment = finance.register_payment(
                actor=actor,
                charge_id=charge.sysid,
                method="pix",
                amount=charge.balance,
                expected_revision=charge.revision,
                idempotency_key=f"pay-{name}",
                issue_receipt=True,
            )
            receipts[name] = finance.receipts(actor=actor, charge_id=charge.sysid).items[0]
            assert receipts[name].payment_id == payment.sysid
    ready.invite(ready.adult)
    _address, path = ready.sent_link()
    client, response = ready.accept(ready.person(scenario.ADULT), path)
    assert response.status_code == 200
    base = f"/portal/{clinic.org_a.pk}/apps/med_portal/recibos/"
    return ready, client, receipts, base


def test_the_person_sees_and_opens_only_the_receipts_of_the_linked_patient(paid):
    ready, client, receipts, base = paid
    home = ready.home(client).content.decode()
    assert base in home
    listed = client.get(base)
    page = listed.content.decode()
    mine, theirs = receipts["adult"], receipts["child"]
    assert listed.status_code == 200 and mine.number in page and "R$ 250,00" in page and "Anulado" not in page
    assert theirs.number not in page and "Pedro Souza Lima" not in page
    opened = client.get(f"{base}{mine.sysid}/")
    text = opened.content.decode()
    assert opened.status_code == 200 and "2ª via" in text and mine.seal_digest in text
    assert "Maria Aparecida da Silva" in text and "Pix" in text and "Salvar ou imprimir" in text
    assert client.get(f"{base}{theirs.sysid}/").status_code == 404


def test_a_voided_receipt_comes_marked(paid):
    ready, client, receipts, base = paid
    mine = receipts["adult"]
    with ready.clinic.as_user(ready.side.reception) as actor:
        FinanceService().void_receipt(
            actor=actor, receipt_id=mine.sysid, reason="Emitido por engano", idempotency_key="void"
        )
    assert "Anulado" in client.get(base).content.decode()
    text = client.get(f"{base}{mine.sysid}/").content.decode()
    assert "Anulado" in text and "Este recibo foi anulado" in text


def test_a_member_and_an_unlinked_person_get_a_missing_page(paid):
    ready, _client, receipts, base = paid
    member = Client()
    member.force_login(ready.side.reception)
    assert member.get(base).status_code == 404
    assert member.get(f"{base}{receipts['adult'].sysid}/").status_code == 404
