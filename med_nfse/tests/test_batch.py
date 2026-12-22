"""Sending in batch, the check before it and the correction of a refused invoice (#231)."""

from __future__ import annotations

import pytest
from django.test import Client
from django.urls import reverse

from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound
from skeleton.testing.jobs import run_pending_jobs

from .. import backends
from ..service_api import NfseService
from . import scenario as setup
from .scenario import PATIENT_CPF

scenario = setup.scenario
OTHER_CPF = "39053344705"


def page(scenario, user=None) -> Client:
    client = Client()
    client.force_login(user or scenario.side.finance)
    return client


def url(scenario, name: str, *args) -> str:
    return reverse(f"med_nfse:{name}", args=(scenario.clinic.org_a.pk, *args))


def check(scenario, user=None):
    with scenario.clinic.as_user(user or scenario.side.finance) as actor:
        return NfseService().sending_check(actor=actor)


def send(scenario, items, user=None):
    with scenario.clinic.as_user(user or scenario.side.finance) as actor:
        return NfseService().send_batch(actor=actor, items=tuple(items))


def two_ready(scenario):
    """Two complete invoices in review and one without the payer's CPF."""
    scenario.configure()
    patient = scenario.patient()
    scenario.pay(patient)
    scenario.pay(patient)
    scenario.pay(patient, payer=("Sem Documento", ""))
    scenario.review()


def test_the_check_says_what_goes_and_what_is_missing(scenario):
    two_ready(scenario)
    found = check(scenario)
    assert found.emitter_problems == () and len(found.ready) == 2 and found.total == 50_000
    (held,) = found.held
    assert "payer_document_missing" in held.problems
    assert scenario.issuer.sent == []
    with scenario.clinic.as_user(scenario.side.finance) as actor:
        pending = NfseService().pending(actor=actor)
    assert (pending.to_send, pending.ready, pending.to_send_total, pending.rejected) == (3, 2, 75_000, 0)


def test_the_check_names_what_the_emitter_lacks_before_any_call(scenario):
    scenario.configure(certificate=False)
    scenario.pay(scenario.patient())
    scenario.review()
    found = check(scenario)
    assert found.emitter_problems == ("certificate_missing",)
    invoice = scenario.only()
    with pytest.raises(Conflict) as error:
        send(scenario, [(invoice.sysid, invoice.revision)])
    assert error.value.code == "emitter_incomplete"
    assert scenario.only().status == "in_review" and scenario.issuer.sent == []


def test_a_batch_goes_one_job_per_invoice_and_a_second_click_sends_nothing(scenario):
    two_ready(scenario)
    found = check(scenario)
    items = [(row.sysid, row.revision) for row in found.ready]
    result = send(scenario, [*items, (found.held[0].invoice.sysid, found.held[0].invoice.revision)])
    assert (result.sent, result.total) == (2, 50_000)
    assert dict(result.not_sent) == {found.held[0].invoice.sysid: "payer_document_missing"}
    again = send(scenario, items)
    assert again.sent == 0 and {code for _pk, code in again.not_sent} == {"already_sent"}
    run_pending_jobs()
    assert len(scenario.issuer.sent) == 2
    assert sorted(row.status for row in scenario.invoices()) == ["in_review", "issued", "issued"]
    assert send(scenario, items).sent == 0
    run_pending_jobs()
    assert len(scenario.issuer.sent) == 2


def test_one_refused_invoice_does_not_stop_the_others(scenario):
    two_ready(scenario)
    scenario.issuer.answers.append(backends.Submission(backends.REJECTED, codes=("E0312",)))
    send(scenario, [(row.sysid, row.revision) for row in check(scenario).ready])
    run_pending_jobs()
    assert sorted(row.status for row in scenario.invoices()) == ["in_review", "issued", "rejected"]
    assert len(check(scenario).rejected) == 1


def test_a_batch_is_refused_to_who_only_reads_or_is_elsewhere(scenario):
    two_ready(scenario)
    items = [(row.sysid, row.revision) for row in check(scenario).ready]
    with pytest.raises(NotFound):
        send(scenario, items, scenario.side.reception)
    with scenario.clinic.as_user(scenario.clinic.b.finance, scenario.clinic.org_b) as actor:
        for call in (
            lambda: NfseService().sending_check(actor=actor),
            lambda: NfseService().pending(actor=actor),
            lambda: NfseService().invoice_page(actor=actor, statuses=("in_review",)),
            lambda: NfseService().send_batch(actor=actor, items=tuple(items)),
        ):
            with pytest.raises((NotFound, Forbidden)):
                call()
    stale = send(scenario, [(items[0][0], items[0][1] + 1)])
    assert stale.sent == 0 and stale.not_sent == ((items[0][0], "stale_revision"),)
    for wrong in ((), (items[0], items[0]), ("x",)):
        with pytest.raises(InvalidInput):
            send(scenario, wrong)


def rejected(scenario):
    scenario.configure()
    scenario.issuer.answers.append(backends.Submission(backends.REJECTED, codes=("E0312",)))
    scenario.pay(scenario.patient())
    scenario.review()
    scenario.emit(scenario.only())
    invoice = scenario.only()
    assert invoice.status == "rejected"
    return invoice


def test_a_refused_invoice_is_corrected_and_sent_again_with_the_same_number(scenario):
    invoice = rejected(scenario)
    values = {"payer_name": "João Responsável", "payer_document": "390.533.447-05", "description": "Consulta médica"}
    with scenario.clinic.as_user(scenario.side.finance) as actor:
        service = NfseService()
        with pytest.raises(Conflict) as error:
            service.correct(actor=actor, invoice_id=invoice.sysid, expected_revision=invoice.revision + 1, **values)
        assert error.value.code == "stale_revision"
        with pytest.raises(InvalidInput) as error:
            service.correct(
                actor=actor,
                invoice_id=invoice.sysid,
                expected_revision=invoice.revision,
                **{**values, "payer_document": "11111111111"},
            )
        assert set(error.value.errors) == {"payer_document"} and "111" not in str(error.value.errors)
        service.correct(actor=actor, invoice_id=invoice.sysid, expected_revision=invoice.revision, **values)
    run_pending_jobs()
    found = scenario.only()
    assert (found.status, found.payer_document, found.payer_name) == ("issued", OTHER_CPF, "João Responsável")
    assert len(scenario.issuer.sent) == 2
    numbers = {xml.split("<nDPS>", 1)[1].split("<", 1)[0] for xml in scenario.issuer.sent}
    assert len(numbers) == 1
    with scenario.clinic.as_user(scenario.side.finance) as actor, pytest.raises(Conflict) as error:
        NfseService().correct(actor=actor, invoice_id=found.sysid, expected_revision=found.revision, **values)
    assert error.value.code == "invalid_transition"


def test_the_search_finds_by_payer_and_the_month_filters(scenario):
    scenario.configure()
    invoice = scenario.issued()
    with scenario.clinic.as_user(scenario.side.finance) as actor:
        service = NfseService()
        month = (invoice.issued_at.year, invoice.issued_at.month)
        arguments = {"actor": actor, "statuses": ("issued",)}
        assert service.invoice_page(**arguments, month=month, query="Maria").total == 1
        assert service.invoice_page(**arguments, query="Ninguém").total == 0
        assert service.invoice_page(**arguments, month=(2020, 1)).total == 0
        assert service.invoice_page(**arguments, page=9).page == 1
        for wrong in ({"month": (2020, 13)}, {"query": "x" * 101}, {"page": 0}):
            with pytest.raises(InvalidInput):
                service.invoice_page(**arguments, **wrong)


# ------------------------------------------------------------------------------------ pages


def test_all_the_ready_invoices_go_from_one_confirmation(scenario):
    two_ready(scenario)
    client = page(scenario)
    text = client.get(url(scenario, "home")).content.decode()
    assert "Enviar todas (2)" in text and "R$ 750,00" in text and "Enviar sem tomador" in text
    text = client.get(url(scenario, "send_batch")).content.decode()
    assert "Enviar 2 notas" in text and "Total de R$ 500,00." in text and "Não vão neste envio" in text
    assert "Falta o CPF ou CNPJ" in text
    items = [f"{row.sysid}:{row.revision}" for row in check(scenario).ready]
    response = client.post(url(scenario, "send_batch"), {"invoice": items}, follow=True)
    text = response.content.decode()
    assert "2 notas enviadas para o emissor nacional, R$ 500,00." in text
    response = client.post(url(scenario, "send_batch"), {"invoice": items}, follow=True)
    assert "2 notas não foram" in response.content.decode()
    run_pending_jobs()
    assert len(scenario.issuer.sent) == 2
    assert client.post(url(scenario, "send_batch"), {"invoice": ["x"]}).status_code == 404


def test_the_correction_page_has_the_reason_on_top(scenario):
    invoice = rejected(scenario)
    client = page(scenario)
    text = client.get(url(scenario, "home")).content.decode()
    assert "Corrigir" in text and url(scenario, "correct", invoice.sysid) in text
    text = client.get(url(scenario, "correct", invoice.sysid)).content.decode()
    assert "Motivo da recusa" in text and "Salvar e enviar de novo" in text
    form = {
        "expected_revision": invoice.revision,
        "payer_document": "1",
        "payer_name": "Maria Paciente",
        "description": "Consulta",
    }
    assert client.post(url(scenario, "correct", invoice.sysid), form).status_code == 400
    response = client.post(
        url(scenario, "correct", invoice.sysid), {**form, "payer_document": PATIENT_CPF}, follow=True
    )
    assert "Nota corrigida e enviada para o emissor nacional." in response.content.decode()
    run_pending_jobs()
    assert scenario.only().status == "issued"


def test_the_send_and_discard_pages_say_the_consequence_first(scenario):
    scenario.configure()
    scenario.pay(scenario.patient())
    scenario.review()
    invoice = scenario.only()
    client = page(scenario)
    text = client.get(url(scenario, "send", invoice.sysid)).content.decode()
    assert "Enviar a nota de Maria Paciente" in text and "use Substituir" in text and "Estornar o pagamento" in text
    text = client.get(url(scenario, "invoice_action", invoice.sysid, "discard")).content.decode()
    assert "Descartar nota" in text and scenario.only().status == "in_review"


def test_the_search_is_posted_and_never_in_the_address(scenario):
    scenario.configure()
    scenario.issued()
    client = page(scenario)
    text = client.post(url(scenario, "home") + "?tab=issued", {"q": "Maria"}).content.decode()
    assert "Maria Paciente" in text and "q=Maria" not in text
    assert (
        "Nenhuma nota com esta busca."
        in client.post(url(scenario, "home") + "?tab=issued", {"q": "Outra Pessoa"}).content.decode()
    )


def test_who_does_not_read_the_book_does_not_reach_the_new_pages(scenario):
    invoice = rejected(scenario)
    client = page(scenario, scenario.side.reception)
    for target in (url(scenario, "send_batch"), url(scenario, "correct", invoice.sysid)):
        assert client.get(target).status_code == 404
