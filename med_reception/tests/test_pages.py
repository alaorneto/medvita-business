"""The Recepção pages: the calls of today, the devices, the setup and the button of the appointment."""

from __future__ import annotations

from django.test import Client
from django.urls import reverse

from ..models import Device
from . import scenario as setup

scenario = setup.scenario


def page(scenario, user=None) -> Client:
    client = Client()
    client.force_login(user or scenario.side.reception)
    return client


def url(scenario, name: str, *args) -> str:
    return reverse(f"med_reception:{name}", args=(scenario.clinic.org_a.pk, *args))


def appointment_url(scenario, appointment) -> str:
    return reverse("med_scheduling:appointment", args=(scenario.clinic.org_a.pk, appointment.sysid))


def test_the_appointment_calls_the_patient_once_arrived(scenario):
    appointment = scenario.book(9)
    client = page(scenario)
    with scenario.on_monday():
        assert "Chamar no painel" not in client.get(appointment_url(scenario, appointment)).content.decode()
    scenario.arrive(appointment)
    with scenario.on_monday(9):
        assert "Chamar no painel" in client.get(appointment_url(scenario, appointment)).content.decode()
        answer = client.post(url(scenario, "call", appointment.sysid), follow=True)
        assert "Paciente chamado no painel: M. A. S." in answer.content.decode()
        again = client.post(url(scenario, "call", appointment.sysid), follow=True)
        assert "Chamada repetida no painel." in again.content.decode()
        home = client.get(url(scenario, "home")).content.decode()
    assert "M. A. S." in home and "Consultório 2" in home and "Business" not in home
    assert "Painéis e totens" not in home  # The reception does not manage the devices.


def test_the_address_of_a_device_is_shown_once(scenario):
    client = page(scenario, scenario.side.admin)
    listing = client.get(url(scenario, "devices"))
    assert listing.status_code == 200 and "Nenhum dispositivo." in listing.content.decode()
    added = client.post(
        url(scenario, "devices"),
        {"kind": Device.Kind.KIOSK, "name": "Totem da entrada", "room": "", "idempotency_key": "k1"},
    )
    text = added.content.decode()
    assert added.status_code == 200 and "/l/" in text and "<svg" in text and "Totem da entrada" in text
    again = client.get(url(scenario, "devices")).content.decode()
    assert "Totem da entrada" in again and "/l/" not in again
    refused = client.post(url(scenario, "devices"), {"kind": "panel", "name": "", "room": ""})
    assert refused.status_code == 400
    assert page(scenario).get(url(scenario, "devices")).status_code in (403, 404)


def test_the_link_sending_is_turned_off_by_the_administration(scenario):
    client = page(scenario, scenario.side.admin)
    desk = client.get(url(scenario, "devices")).context["desk"]
    client.post(url(scenario, "link-sending"), {"enabled": "0", "expected_revision": desk.revision})
    assert client.get(url(scenario, "devices")).context["desk"].send_check_in_link is False


def test_the_setup_step_and_the_empty_page(clinic):
    clinic.activate("med_reception")
    client = Client()
    client.force_login(clinic.a.admin)
    organization = clinic.org_a.pk
    empty = client.get(reverse("med_reception:home", args=(organization,)))
    assert empty.status_code == 200 and "ainda não foi configurada" in empty.content.decode()
    step = client.get(reverse("med_reception:setup", args=(organization,)))
    assert step.status_code == 200
    done = client.post(reverse("med_reception:setup", args=(organization,)), {"writer_groups": []})
    assert done.status_code == 302
    assert "está configurada" in client.get(reverse("med_reception:setup", args=(organization,))).content.decode()


def test_the_setup_step_is_refused_to_who_does_not_manage_the_access(clinic):
    """#221: the reception, the doctor and the finance get the page's refusal, never a server error."""
    clinic.activate("med_reception")
    for user in (clinic.a.reception, clinic.a.doctor, clinic.a.finance):
        client = Client()
        client.force_login(user)
        answer = client.get(reverse("med_reception:setup", args=(clinic.org_a.pk,)))
        assert answer.status_code in (403, 404), (user, answer.status_code)
