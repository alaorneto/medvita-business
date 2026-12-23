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
    listing = client.get(url(scenario, "settings_devices"))
    html = listing.content.decode()
    assert listing.status_code == 200 and "Nenhum dispositivo." in html and "Cadastrar dispositivo" in html
    assert "Check-in pelo link: ligado" in html
    added = client.post(
        url(scenario, "settings_device_new"),
        {"kind": Device.Kind.KIOSK, "name": "Totem da entrada", "room": "", "idempotency_key": "k1"},
    )
    text = added.content.decode()
    assert added.status_code == 200 and "/l/" in text and "<svg" in text and "Totem da entrada" in text
    twice = client.post(
        url(scenario, "settings_device_new"),
        {"kind": Device.Kind.KIOSK, "name": "Totem da entrada", "room": "", "idempotency_key": "k1"},
    )
    assert twice.status_code == 200 and "/l/" not in twice.content.decode()  # The same device, no second address.
    again = client.get(url(scenario, "settings_devices")).content.decode()
    assert again.count('<span class="cell-primary">Totem da entrada</span>') == 1 and "/l/" not in again
    refused = client.post(url(scenario, "settings_device_new"), {"kind": "panel", "name": "", "room": ""})
    assert refused.status_code == 400
    for name in ("settings_devices", "settings_device_new"):
        assert page(scenario).get(url(scenario, name)).status_code in (403, 404)


def test_the_old_address_and_the_settings_screen_lead_to_the_devices(scenario):
    client = page(scenario, scenario.side.admin)
    for name in ("devices", "settings"):
        answer = client.get(url(scenario, name))
        assert answer.status_code == 302 and answer["Location"] == url(scenario, "settings_devices")


def test_a_device_is_revoked_after_the_page_says_what_happens(scenario):
    device, _path = scenario.add_device(Device.Kind.KIOSK, "Totem da entrada")
    client = page(scenario, scenario.side.admin)
    address = url(scenario, "revoke", device.sysid)
    html = client.get(address).content.decode()
    assert "Revogar Totem da entrada" in html and "cadastre outro dispositivo" in html
    assert page(scenario).get(address).status_code in (403, 404)
    assert page(scenario).post(address, {"expected_revision": device.revision}).status_code in (403, 404)
    client.post(address, {"expected_revision": device.revision + 1})
    listing = url(scenario, "settings_devices")
    assert address in client.get(listing).content.decode()  # A stale page revokes nothing.
    client.post(address, {"expected_revision": device.revision})
    assert address not in client.get(listing).content.decode()
    assert client.get(address)["Location"] == listing


def test_the_page_of_the_calls_is_a_tab_of_the_schedule(scenario):
    from skeleton.testing.slots import resolve_slot_for

    clinic = scenario.clinic

    def tabs(user, organization):
        found = resolve_slot_for(
            "med_scheduling.tabs", actor=user, organization=organization, organization_id=organization.pk
        )
        return [item.contribution.name for item in found if item.contribution.owner_app == "med_reception"]

    assert tabs(scenario.side.reception, clinic.org_a) == ["med_reception.panel_tab"]
    assert tabs(scenario.side.finance, clinic.org_a) == []
    assert tabs(clinic.b.reception, clinic.org_b) == []
    home = page(scenario).get(url(scenario, "home")).content.decode()
    assert "<h1>Painel de chamadas</h1>" in home and "Chegadas pelo totem" in home and "Ninguém foi chamado" in home


def test_the_link_sending_is_turned_off_by_the_administration(scenario):
    client = page(scenario, scenario.side.admin)
    desk = client.get(url(scenario, "settings_devices")).context["desk"]
    client.post(url(scenario, "link-sending"), {"enabled": "0", "expected_revision": desk.revision})
    after = client.get(url(scenario, "settings_devices"))
    assert (
        after.context["desk"].send_check_in_link is False and "Check-in pelo link: desligado" in after.content.decode()
    )


def test_the_setup_step_and_the_empty_page(clinic):
    clinic.activate("med_reception")
    client = Client()
    client.force_login(clinic.a.admin)
    organization = clinic.org_a.pk
    empty = client.get(reverse("med_reception:home", args=(organization,)))
    html = empty.content.decode()
    assert empty.status_code == 200 and "O painel de chamadas ainda não está configurado" in html
    assert "Configurar o painel" in html
    client.force_login(clinic.a.reception)
    html = client.get(reverse("med_reception:home", args=(organization,))).content.decode()
    assert "Configurar o painel" not in html and "administração" in html
    client.force_login(clinic.a.admin)
    step = client.get(reverse("med_reception:setup", args=(organization,)))
    html = step.content.decode()
    assert step.status_code == 200 and "Não é preciso para começar a atender" in html and "Agora não" in html
    done = client.post(reverse("med_reception:setup", args=(organization,)), {"writer_groups": []})
    assert done.status_code == 302
    assert "A recepção está criada" in client.get(reverse("med_reception:setup", args=(organization,))).content.decode()


def test_the_setup_step_is_refused_to_who_does_not_manage_the_access(clinic):
    """#221: the reception, the doctor and the finance get the page's refusal, never a server error."""
    clinic.activate("med_reception")
    for user in (clinic.a.reception, clinic.a.doctor, clinic.a.finance):
        client = Client()
        client.force_login(user)
        answer = client.get(reverse("med_reception:setup", args=(clinic.org_a.pk,)))
        assert answer.status_code in (403, 404), (user, answer.status_code)
