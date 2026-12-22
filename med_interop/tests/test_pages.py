"""The Interoperabilidade pages: the patient's tab, the list, the vaccines, the correction, the settings and the setup."""

from __future__ import annotations

from datetime import timedelta
from zoneinfo import ZoneInfo

from django.test import Client
from django.urls import reverse
from django.utils import timezone

from skeleton.testing.jobs import run_pending_jobs

from . import scenario as setup

scenario = setup.scenario
CLINIC_ZONE = ZoneInfo("America/Sao_Paulo")


def page(scenario, user=None) -> Client:
    client = Client()
    client.force_login(user or scenario.side.doctor)
    return client


def url(scenario, name: str, *args) -> str:
    return reverse(f"med_interop:{name}", args=(scenario.clinic.org_a.pk, *args))


def _form(scenario, **values) -> dict[str, str]:
    data = {
        "vaccine": str(scenario.vaccine.sysid),
        "professional": str(scenario.professional.sysid),
        # The page reads the moment in the clinic's zone.
        "applied_at": (timezone.now() - timedelta(minutes=10)).astimezone(CLINIC_ZONE).strftime("%Y-%m-%dT%H:%M"),
        "lot": "LOTE9",
        "dose": "1",
        "route": "10890",
        "site": "2",
        "strategy": "1",
        "group": "000210",
        "maternal": "1",
        "leprosy_contact": "",
        "token": "6f1f7d8e-0c0a-4d1b-9b1e-3c1a2f0e9d11",
    }
    data.update(values)
    return data


def test_the_tab_registers_the_dose_and_shows_it_sent(scenario):
    scenario.configure()
    patient = scenario.patient()
    client = page(scenario)
    text = client.get(url(scenario, "patient", patient.sysid)).content.decode()
    assert "Registrar uma dose" in text and "Hepatite B" in text
    response = client.post(url(scenario, "patient", patient.sysid), _form(scenario), follow=True)
    assert "o envio à RNDS sai em instantes" in response.content.decode()
    run_pending_jobs()
    text = client.get(url(scenario, "patient", patient.sysid)).content.decode()
    assert "Enviado" in text and "LOTE9" in text and "Corrigir" in text
    assert setup.PATIENT_CPF not in text and setup.ANA_CNS not in text
    assert len(scenario.rnds.sent) == 1


def test_the_tab_says_what_is_missing(scenario):
    scenario.configure()
    patient = scenario.patient(cpf="")
    found = scenario.dose(patient)
    text = page(scenario).get(url(scenario, "patient", patient.sysid)).content.decode()
    assert "A enviar" in text and "O cadastro do paciente não tem CPF nem CNS válido." in text
    assert "Enviar de novo" in text
    response = page(scenario).post(
        url(scenario, "send", found.sysid), {"expected_revision": found.revision}, follow=True
    )
    assert "A dose ainda não pode ser enviada" in response.content.decode()


def test_a_refusal_shows_the_code_in_fixed_words(scenario):
    from .. import backends

    scenario.configure()
    patient = scenario.patient()
    scenario.rnds.answers = [backends.Answer(backends.REFUSED, code="EHR-ERR924")]
    scenario.dose(patient)
    text = page(scenario).get(url(scenario, "home")).content.decode()
    assert "Recusado" in text and "EHR-ERR924" in text and "não estar finalizado" in text


def test_the_correction_page_replaces_the_dose(scenario):
    scenario.configure()
    patient = scenario.patient()
    original = scenario.get(scenario.dose(patient).sysid)
    client = page(scenario)
    assert "Corrigir a dose" in client.get(url(scenario, "correct", original.sysid)).content.decode()
    data = _form(scenario, lot="LOTE10", expected_revision=str(original.revision))
    response = client.post(url(scenario, "correct", original.sysid), data, follow=True)
    assert "Correção registrada" in response.content.decode()
    run_pending_jobs()
    assert scenario.get(original.sysid).status == "replaced"


def test_reception_does_not_reach_the_tab(scenario):
    patient = scenario.patient()
    client = page(scenario, scenario.side.reception)
    assert client.get(url(scenario, "patient", patient.sysid)).status_code == 404
    assert "ainda não foi configurada" in client.get(url(scenario, "home")).content.decode()


def test_the_settings_are_for_the_administrator(scenario):
    client = page(scenario, scenario.side.admin)
    text = client.get(url(scenario, "settings")).content.decode()
    assert "Estabelecimento na RNDS" in text
    response = client.post(
        url(scenario, "settings"),
        {"cnes": setup.CNES, "requester_id": setup.REQUESTER, "environment": "homologation", "uf": "SP"},
        follow=True,
    )
    assert "Configuração da RNDS salva." in response.content.decode()
    doctor = page(scenario).get(url(scenario, "settings"))
    assert doctor.status_code in (403, 404)


def test_the_vaccines_page_adds_one(scenario):
    client = page(scenario)
    response = client.post(
        url(scenario, "vaccines"),
        {
            "name": "Febre amarela",
            "immunobiological_code": "21",
            "manufacturer_code": "4",
            "active": "on",
            "token": "4a2b0e7c-1c3d-4e5f-8a9b-0c1d2e3f4a5b",
        },
        follow=True,
    )
    text = response.content.decode()
    assert "Vacina salva." in text and "Febre amarela" in text


def test_the_setup_step_is_done(scenario):
    text = page(scenario, scenario.side.admin).get(url(scenario, "setup")).content.decode()
    assert "A Interoperabilidade está configurada." in text
