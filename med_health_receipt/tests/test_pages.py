"""The Receita Saúde pages (#231): every professional at once, the next step of each receipt and one month report."""

from __future__ import annotations

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from skeleton.service_api import InvalidInput, NotFound, Unavailable
from skeleton.service_api.access import AccessService

from ..service_api import HealthReceiptService
from .scenario import build


@pytest.fixture
def scenario(clinic):
    return build(clinic)


def page(scenario, user=None) -> Client:
    client = Client()
    client.force_login(user or scenario.side.finance)
    return client


def url(scenario, name: str, *args) -> str:
    return reverse(f"med_health_receipt:{name}", args=(scenario.clinic.org_a.pk, *args))


def only(scenario):
    with scenario.clinic.as_user(scenario.side.finance) as actor:
        (row,) = HealthReceiptService().receipts(actor=actor)
    return row


@pytest.fixture
def received(scenario):
    scenario.configure()
    scenario.pay(scenario.patient())
    scenario.review()
    return scenario


def test_what_waits_is_counted_for_who_reads_the_receipts(received):
    clinic = received.clinic
    with clinic.as_user(received.side.finance) as actor:
        service = HealthReceiptService()
        pending = service.pending(actor=actor)
        assert (pending.to_approve, pending.to_issue, pending.to_cancel, pending.amount) == (0, 1, 0, 25_000)
        found = service.receipt_page(actor=actor, statuses=("pending",), query="Maria")
        assert (found.total, found.amount, found.pages) == (1, 25_000, 1)
        assert service.receipt_page(actor=actor, statuses=("pending",), query="Ninguém").total == 0
        for wrong in ({"query": "x" * 101}, {"page": 0}):
            with pytest.raises(InvalidInput):
                service.receipt_page(actor=actor, statuses=("pending",), **wrong)
        with pytest.raises(InvalidInput):
            service.receipt_page(actor=actor, statuses=("unknown",))
    bruno, _professional = received.second_professional()
    with clinic.as_user(bruno) as actor:
        assert HealthReceiptService().pending(actor=actor).to_issue == 0
        assert HealthReceiptService().receipt_page(actor=actor, statuses=("pending",)).total == 0
    with clinic.as_user(received.side.reception) as actor:
        for call in (
            lambda: HealthReceiptService().pending(actor=actor),
            lambda: HealthReceiptService().receipt_page(actor=actor, statuses=("pending",)),
            lambda: HealthReceiptService().open_batches(actor=actor),
            lambda: HealthReceiptService().month_summary(actor=actor, year=2026, month=12),
        ):
            with pytest.raises(NotFound):
                call()
    with clinic.as_user(clinic.b.finance, clinic.org_b) as actor, pytest.raises(Unavailable):
        HealthReceiptService().pending(actor=actor)


def test_the_batches_without_numbers_are_listed_and_undone(received):
    receipt = only(received)
    year = timezone.localtime(receipt.paid_at).year
    with received.clinic.as_user(received.side.doctor) as doctor:
        service = HealthReceiptService()
        assert service.open_batches(actor=doctor) == ()
        made = service.export_batch(actor=doctor, professional_id=received.professional.sysid, year=year)
        (batch,) = service.open_batches(actor=doctor)
        assert (batch.batch_key, batch.receipts, batch.amount) == (made.batch_key, 1, 25_000)
    client = page(received, received.side.doctor)
    text = client.get(url(received, "batch_undo")).content.decode()
    assert made.batch_key in text and "Maria" not in text
    response = client.post(
        url(received, "batch_undo"),
        {"professional": str(received.professional.sysid), "batch_key": made.batch_key},
        follow=True,
    )
    assert "1 recibo voltou para a emissão." in response.content.decode()
    assert only(received).status == "pending"


def test_the_list_opens_with_every_professional_and_the_next_step(received):
    receipt = only(received)
    client = page(received)
    text = client.get(url(received, "home")).content.decode()
    assert "Maria Paciente" in text and "Dra. Ana" in text and "1 recibo por emitir, R$ 250,00" in text
    assert url(received, "issue", receipt.sysid) in text
    text = client.post(url(received, "home"), {"q": "Outra Pessoa"}).content.decode()
    assert "Maria Paciente" not in text and "q=" not in text.partition("<main")[2]


def test_the_number_is_registered_on_its_own_page(received):
    receipt = only(received)
    client = page(received, received.side.doctor)
    text = client.get(url(received, "issue", receipt.sysid)).content.decode()
    assert "Maria Paciente" in text and "R$ 250,00" in text
    target = url(received, "issue", receipt.sysid)
    assert client.post(target, {"protocol": "", "expected_revision": receipt.revision}).status_code == 400
    response = client.post(target, {"protocol": "RS-1", "expected_revision": receipt.revision + 1})
    assert response.status_code == 400 and "mudou desde que a página abriu" in response.content.decode()
    response = client.post(target, {"protocol": "RS-1", "expected_revision": receipt.revision}, follow=True)
    assert "Emissão registrada." in response.content.decode()
    assert only(received).protocol == "RS-1"
    assert page(received, received.side.reception).get(target).status_code == 404


def test_one_month_report_for_every_professional(received):
    paid = timezone.localtime(only(received).paid_at)
    with received.clinic.as_user(received.side.finance) as actor:
        service = HealthReceiptService()
        found = service.month_summary(actor=actor, year=paid.year, month=paid.month)
        assert (found.receipts, found.issued, found.to_issue, found.total) == (1, 0, 25_000, 25_000)
        assert [line.professional_id for line in found.professionals] == [received.professional.sysid]
        with pytest.raises(InvalidInput):
            service.month_summary(actor=actor, year=paid.year, month=13)
    client = page(received)
    month = f"{paid.year:04d}-{paid.month:02d}"
    text = client.get(url(received, "report") + f"?month={month}").content.decode()
    assert "Dra. Ana" in text and "R$ 250,00" in text and "Maria" not in text
    response = client.get(url(received, "report_csv") + f"?month={month}")
    assert "Maria" not in response["Content-Disposition"] and "Maria Paciente" in response.content.decode()


def test_the_settings_of_the_professionals_and_of_one(scenario):
    scenario.configure()
    client = page(scenario, scenario.side.doctor)
    text = client.get(url(scenario, "settings_professionals")).content.decode()
    assert "Dra. Ana" in text


def test_who_only_reads_the_book_opens_the_pages_without_the_actions(scenario):
    side = scenario.side
    with scenario.clinic.as_user(side.admin) as admin:
        access = AccessService()
        access.grant_member_table_access(
            actor=admin, table_key="med_health_receipt.healthreceiptbook", actions=("read",)
        )
        access.grant_record_access(
            actor=admin,
            table_key="med_health_receipt.healthreceiptbook",
            record_id=HealthReceiptService().book(actor=admin).sysid,
            action="read",
            group_id=side.groups["reception"],
        )
    with scenario.clinic.as_user(side.reception) as reception:
        assert HealthReceiptService().book(actor=reception).writable is False
    response = page(scenario, side.reception).get(url(scenario, "home"))
    text = response.content.decode()
    assert response.status_code == 200 and "Conferir pagamentos" not in text and "Enviar todas" not in text
    assert page(scenario, side.reception).get(url(scenario, "report")).status_code == 200
