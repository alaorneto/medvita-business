"""The NFS-e pages: the list and its actions, the DANFSe, the month's file, the emitter's settings and the setup."""

from __future__ import annotations

import io
import zipfile

from django.test import Client
from django.urls import reverse

from skeleton.service_api.access import AccessService
from skeleton.testing.jobs import run_pending_jobs

from ..service_api import NfseService
from . import scenario as setup
from .scenario import CNPJ, SP

scenario = setup.scenario


def page(scenario, user=None) -> Client:
    client = Client()
    client.force_login(user or scenario.side.finance)
    return client


def url(scenario, name: str, *args) -> str:
    return reverse(f"med_nfse:{name}", args=(scenario.clinic.org_a.pk, *args))


def test_the_list_sends_the_invoice_and_prints_the_danfse(scenario):
    scenario.configure()
    scenario.pay(scenario.patient())
    client = page(scenario)
    text = client.get(url(scenario, "home")).content.decode()
    assert "Conferir 1 pagamento" in text and "produção restrita" in text
    response = client.post(url(scenario, "review"), follow=True)
    text = response.content.decode()
    assert "1 nota criada" in text and "Maria Paciente" in text
    invoice = scenario.only()
    response = client.post(
        url(scenario, "invoice_action", invoice.sysid, "emit"), {"expected_revision": invoice.revision}, follow=True
    )
    assert "Nota enviada para o emissor nacional." in response.content.decode()
    run_pending_jobs()
    invoice = scenario.only()
    text = client.get(url(scenario, "home") + "?tab=issued").content.decode()
    assert "Emitida" in text and "NFS-e 1" in text
    text = client.get(url(scenario, "danfse", invoice.sysid)).content.decode()
    assert invoice.access_key in text and "sem valor fiscal" in text
    # The values of the XML are read as people write them.
    assert "11.222.333/0001-81" in text and "<dd>250,00</dd>" in text and "2026-12-21T" not in text
    month = invoice.issued_at.astimezone(SP).strftime("%Y-%m")
    response = client.get(url(scenario, "report") + f"?month={month}&download=zip")
    assert response["Content-Type"] == "application/zip"
    assert response["Content-Disposition"] == f'attachment; filename="nfse-{CNPJ}-{month}.zip"'
    assert "Maria" not in response["Content-Disposition"]
    names = zipfile.ZipFile(io.BytesIO(response.content)).namelist()
    assert f"notas/{invoice.access_key}.xml" in names


def test_a_stale_action_is_refused_with_a_message(scenario):
    scenario.configure()
    scenario.pay(scenario.patient())
    scenario.review()
    invoice = scenario.only()
    response = page(scenario).post(
        url(scenario, "invoice_action", invoice.sysid, "discard"),
        {"expected_revision": invoice.revision + 1},
        follow=True,
    )
    assert "A nota mudou desde que a página abriu." in response.content.decode()
    assert scenario.only().status == "in_review"
    assert page(scenario).post(url(scenario, "invoice_action", invoice.sysid, "unknown")).status_code == 404


def test_the_settings_page_saves_the_emitter(scenario):
    client = page(scenario, scenario.side.admin)
    assert client.get(url(scenario, "settings")).status_code == 200
    values = {
        "enabled": "on",
        "mode": "review",
        "environment": "restricted",
        "cnpj": "11.222.333/0001-81",
        "municipality": "3550308",
        "simples": "1",
        "special_regime": "0",
        "service_code": "040101",
        "nbs": "123012200",
        "ibs_cst": "200",
        "ibs_class": "200029",
        "operation_code": "030101",
        "series": "1",
        "starts_on": "2025-01-01",
    }
    response = client.post(url(scenario, "settings"), values, follow=True)
    assert "Cadastro do emitente salvo." in response.content.decode()
    response = client.post(url(scenario, "settings"), {**values, "cnpj": "11222333000180"})
    assert response.status_code == 400 and "dígitos verificadores" in response.content.decode()


def test_who_does_not_read_the_book_sees_the_empty_page(scenario):
    response = page(scenario, scenario.side.reception).get(url(scenario, "home"))
    assert response.status_code == 200 and url(scenario, "setup") not in response.content.decode()


def test_the_setup_step_says_it_is_done(scenario):
    response = page(scenario, scenario.side.admin).get(url(scenario, "setup"))
    assert response.status_code == 200 and "A NFS-e está configurada." in response.content.decode()


def test_the_issued_invoice_is_replaced_from_its_page(scenario):
    scenario.configure()
    old = scenario.issued()
    client = page(scenario)
    text = client.get(url(scenario, "home") + "?tab=issued").content.decode()
    assert url(scenario, "replace", old.sysid) in text and "Substituir" in text
    text = client.get(url(scenario, "replace", old.sysid)).content.decode()
    assert "Substituir a NFS-e" in text and "Motivo" in text
    form = {
        "expected_revision": old.revision,
        "token": "8a1f8a49-46a6-4a8e-9d6f-0e0c2f9b3c11",
        "reason": "99",
        "reason_text": "curto",
        "payer_document": "390.533.447-05",
        "payer_name": "João Responsável",
        "description": "Consulta médica",
    }
    response = client.post(url(scenario, "replace", old.sysid), form)
    assert response.status_code == 400 and "pelo menos 15 caracteres" in response.content.decode()
    form["reason_text"] = "Tomador informado com o CPF de outra pessoa"
    response = client.post(url(scenario, "replace", old.sysid), form, follow=True)
    assert "Nota substituta enviada para o emissor nacional." in response.content.decode()
    run_pending_jobs()
    text = client.get(url(scenario, "home") + "?tab=closed").content.decode()
    assert "Substituída" in text and "Substituída pela NFS-e 2" in text
    text = client.get(url(scenario, "home") + "?tab=issued").content.decode()
    assert "Substitui a NFS-e 1" in text and "João Responsável" in text
    response = client.get(url(scenario, "replace", old.sysid), follow=True)
    assert "Só a nota emitida pode ser substituída." in response.content.decode()
    text = client.get(url(scenario, "danfse", old.sysid)).content.decode()
    assert "NFS-e substituída" in text


def test_who_only_reads_the_book_opens_the_pages_without_the_actions(scenario):
    side = scenario.side
    with scenario.clinic.as_user(side.admin) as admin:
        access = AccessService()
        access.grant_member_table_access(actor=admin, table_key="med_nfse.nfsebook", actions=("read",))
        access.grant_record_access(
            actor=admin,
            table_key="med_nfse.nfsebook",
            record_id=NfseService().book(actor=admin).sysid,
            action="read",
            group_id=side.groups["physicians"],
        )
    with scenario.clinic.as_user(side.doctor) as doctor:
        assert NfseService().book(actor=doctor).writable is False
    response = page(scenario, side.doctor).get(url(scenario, "home"))
    text = response.content.decode()
    assert response.status_code == 200 and "Conferir pagamentos" not in text and "Enviar todas" not in text
    assert page(scenario, side.doctor).get(url(scenario, "report")).status_code == 200
