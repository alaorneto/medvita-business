"""The portal opens on the next appointment, and the patient moves or cancels it from there (#227).

"Remarcar" and "Cancelar" go by POST to a short public link of the person (``PortalService.change_link``),
whose page answers to the agenda with the patient's own rules. The tests walk it as a browser does, and
prove who does not get there: the companion, another person, a revoked access, a page left open.
"""

from __future__ import annotations

import re
from datetime import timedelta
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from applications.med_patients.service_api import GuardianInput, PatientService
from applications.med_scheduling.service_api import SchedulingService
from skeleton.service_api import Conflict, NotFound
from skeleton.testing.external import acting_external

from ..integration import booking_portal
from ..service_api import PortalService
from . import scenario
from .test_booking import booking  # noqa: F401 - the fixture

COMPANION = "carlos.lima@paciente.example.test"


@pytest.fixture
def booked(booking):  # noqa: F811 - the fixture imported above
    """Maria entered and booked Monday at 08:00."""
    booking.client = booking.enter()
    assert booking.book(booking.client, booking.ready.adult, 8).status_code == 302
    (booking.appointment,) = booking.booked()
    return booking


def change(booked, action, client=None, appointment=None):
    """The POST of the home's button: the answer that carries the link."""
    target = (appointment or booked.appointment).sysid
    return (client or booked.client).post(booked.url(f"consultas/{target}/mudar/"), {"acao": action})


def page_of(response):
    """The public page the redirect leads to, opened without any session, and its address."""
    assert response.status_code == 303 and "no-store" in response["Cache-Control"], response.status_code
    found = urlsplit(response["Location"])
    return Client(), found.path, dict(item.split("=", 1) for item in found.query.split("&"))


def form_of(text):
    return dict(re.findall(r'<input type="hidden" name="(\w+)" value="([^"]*)"', text))


def test_the_home_opens_on_the_next_appointment(booked):
    home = booked.client.get(booked.url()).content.decode()
    assert "Sua próxima consulta" in home and "às 08:00, com Dra. Ana" in home and "Na clínica" in home
    assert "Remarcar" in home and "Cancelar" in home and "Outras consultas" not in home
    assert home.index("Sua próxima consulta") < home.index("Outros serviços")
    # A second one is listed below, and opens on a page of its own.
    assert booked.book(booked.client, booked.ready.adult, 9).status_code == 302
    second = max(booked.booked(), key=lambda row: row.starts_at)
    home = booked.client.get(booked.url()).content.decode()
    one = booked.url(f"consultas/{second.sysid}/")
    assert "Outras consultas" in home and one in home and booked.url(f"consultas/{booked.appointment.sysid}/") in home
    text = booked.client.get(one).content.decode()
    assert "às 09:00, com Dra. Ana" in text and second.code in text and "Remarcar" in text
    assert booked.client.get(booked.url(f"consultas/{uuid4()}/")).status_code == 404


def test_the_patient_moves_the_appointment(booked):
    browser, path, query = page_of(change(booked, "remarcar"))
    assert query["acao"] == "remarcar" and "Maria" not in path + str(query)
    first = browser.get(path, {**query, "de": booked.monday.isoformat()})
    text = first.content.decode()
    assert first.status_code == 200 and "Remarcar para" not in text and "09:00" in text and ">08:00</a>" not in text
    text = browser.get(
        path, {**query, "de": booked.monday.isoformat(), "quando": booked.at(9).isoformat()}
    ).content.decode()
    assert f"Remarcar para {booked.monday:%d/%m}, às 09:00" in text
    form = form_of(text)
    done = browser.post(path, form)
    assert done.status_code == 200 and "Consulta remarcada" in done.content.decode()
    (row,) = booked.booked()
    assert (row.sysid, row.starts_at, row.status) == (booked.appointment.sysid, booked.at(9), "scheduled")
    assert browser.post(path, form).status_code != 200  # The link takes one answer.


def test_the_patient_cancels_knowing_what_happens(booked):
    browser, path, query = page_of(change(booked, "cancelar"))
    text = browser.get(path, query).content.decode()
    assert "Cancelar sua consulta?" in text and "O horário fica livre para outra pessoa." in text
    assert "Prefiro remarcar" in text and booked.booked()[0].status == "scheduled"
    done = browser.post(path, form_of(text))
    assert done.status_code == 200 and "Consulta cancelada" in done.content.decode()
    with booked.clinic.as_user(booked.clinic.a.reception) as actor:
        row = SchedulingService().appointment(actor=actor, appointment_id=booked.appointment.sysid)
    assert (row.appointment.status, row.cancel_reason) == ("cancelled", "patient")
    home = booked.client.get(booked.url()).content.decode()
    assert "Nenhuma consulta marcada" in home
    refused = change(booked, "cancelar")
    assert refused.status_code == 302
    assert "não pode mais ser mudada" in booked.client.get(refused.url).content.decode()


def test_a_page_left_open_changes_nothing(booked):
    """The time moved, the slot was taken, the answer without the time shown, or the access revoked meanwhile."""
    browser, path, query = page_of(change(booked, "cancelar"))
    form = form_of(browser.get(path, query).content.decode())
    without = browser.post(path, {key: value for key, value in form.items() if key != "inicio"})
    assert without.status_code == 409
    scheduling = SchedulingService()
    with booked.clinic.as_user(booked.clinic.a.reception) as actor:
        row = scheduling.appointment(actor=actor, appointment_id=booked.appointment.sysid).appointment
        scheduling.reschedule(
            actor=actor, appointment_id=row.sysid, starts_at=booked.at(9), expected_revision=row.revision
        )
    stale = browser.post(path, form)
    assert stale.status_code == 409 and "mudou enquanto a página estava aberta" in stale.content.decode()
    taken = browser.post(
        path, {**form, "acao": "remarcar", "inicio": booked.at(9).isoformat(), "quando": booked.at(15).isoformat()}
    )
    assert taken.status_code == 409 and "Escolha outro" in taken.content.decode()
    assert booked.booked()[0].status == "scheduled"
    booked.ready.revoke(booked.ready.links(booked.ready.adult)[0])
    assert browser.get(path, query).status_code == 404
    assert browser.post(path, {**form, "inicio": booked.at(9).isoformat()}).status_code == 404
    assert booked.booked()[0].status == "scheduled"


def test_only_who_acts_for_the_patient_gets_the_link(booked):
    ready, clinic = booked.ready, booked.clinic
    mother_user = ready.person(scenario.MOTHER)
    ready.invite(ready.child, str(ready.mother.sysid))
    mother, response = ready.accept(mother_user, ready.sent_link()[1])
    assert response.status_code == 200
    # Another person of the same portal: neither the page, nor the link, nor this one's page with her own link.
    assert mother.get(booked.url(f"consultas/{booked.appointment.sysid}/")).status_code == 404
    assert change(booked, "cancelar", client=mother).status_code == 404
    assert booked.book(mother, ready.child, 9).status_code == 302
    hers = next(row for row in booked.booked() if row.patient_id == ready.child.sysid)
    browser, path, _query = page_of(change(booked, "cancelar", client=mother, appointment=hers))
    crossed = {"consulta": str(booked.appointment.sysid), "acao": "cancelar"}
    assert browser.get(path, crossed).status_code == 404
    crossed["inicio"] = booked.appointment.starts_at.isoformat()
    assert browser.post(path, crossed).status_code == 404
    assert "Pedro Souza Lima" in mother.get(booked.url()).content.decode()  # Whose appointment it is.
    # The companion sees the appointment and has no button, page or link to change it.
    with clinic.as_user(clinic.a.reception) as actor:
        guardian = PatientService().add_guardian(
            actor=actor,
            patient_id=ready.adult.sysid,
            data=GuardianInput(name="Carlos Lima", relationship="spouse", email=COMPANION),
        )
    ready.invite(ready.adult, str(guardian.sysid), key="companion", scopes=("appointments",))
    user = ready.person(COMPANION)
    companion, response = ready.accept(user, ready.sent_link()[1])
    assert response.status_code == 200
    home = companion.get(booked.url()).content.decode()
    assert "às 08:00, com Dra. Ana" in home and "Maria Aparecida da Silva" in home
    assert "Remarcar" not in home and "/mudar/" not in home and "Marcar consulta" not in home
    assert change(booked, "cancelar", client=companion).status_code == 404
    with acting_external(user, clinic.org_a) as actor, pytest.raises(NotFound):
        PortalService().change_link(actor=actor, appointment_id=booked.appointment.sysid)
    member = Client()
    member.force_login(clinic.a.reception)
    assert change(booked, "cancelar", client=member).status_code == 404
    assert {row.status for row in booked.booked()} == {"scheduled"}


def test_the_link_lives_a_short_time_and_never_past_the_start(booked, monkeypatch):
    user = booked.client.get(booked.url()).wsgi_request.user
    with acting_external(user, booked.clinic.org_a) as actor:
        issued = PortalService().change_link(actor=actor, appointment_id=booked.appointment.sysid)
    assert issued.expires_at <= timezone.now() + timedelta(minutes=30)
    later = booked.appointment.starts_at + timedelta(minutes=1)
    monkeypatch.setattr(timezone, "now", lambda: later)
    with acting_external(user, booked.clinic.org_a) as actor, pytest.raises(Conflict) as started:
        PortalService().change_link(actor=actor, appointment_id=booked.appointment.sysid)
    assert started.value.code == "not_changeable"


def test_a_time_no_longer_published_is_for_the_clinic_to_move(booked):
    browser, path, query = page_of(change(booked, "remarcar"))
    scheduling = SchedulingService()
    with booked.clinic.as_user(booked.clinic.a.reception) as actor:
        schedule = scheduling.schedule(actor=actor, schedule_id=booked.schedule.sysid)
        scheduling.set_online_booking(
            actor=actor, schedule_id=schedule.sysid, enabled=False, expected_revision=schedule.revision
        )
    answer = browser.get(path, query)
    assert answer.status_code == 409 and "fale com a clínica" in answer.content.decode()
    home = booked.client.get(booked.url()).content.decode()
    assert "Cancelar" in home and "Remarcar" not in home


def test_who_books_for_several_patients_says_for_whom(booked):
    """The representative sees what she is to the patient and the age; the button waits for the choice."""
    ready = booked.ready
    mother = booked.enter(ready.child, str(ready.mother.sysid), scenario.MOTHER)
    with booked.clinic.as_user(booked.clinic.a.reception) as actor:
        patients = PatientService()
        own = patients.create(actor=actor, data=scenario.PatientInput(full_name="Ana Souza", email=scenario.MOTHER))
    ready.invite(own, key="own")
    user = mother.get(booked.url()).wsgi_request.user
    _client, response = ready.accept(user, ready.sent_link()[1])
    assert response.status_code == 200
    asked = {"de": booked.monday.isoformat(), "quando": booked.at(9).isoformat()}
    text = mother.get(booked.slots_url(), asked).content.decode()
    assert "Para quem é a consulta?" in text and "Você é a mãe" in text and ">Você<" in text
    assert "Escolha para quem é a consulta." in text and "Marcar para" not in text
    text = mother.get(booked.slots_url(), {**asked, "para": str(ready.child.sysid)}).content.decode()
    assert f"Marcar para Pedro: {booked.monday:%d/%m}, às 09:00" in text
    assert "Olá, Ana" in mother.get(booked.url()).content.decode()
    # A patient that is not hers, in the address, is nobody.
    text = mother.get(booked.slots_url(), {**asked, "para": str(ready.adult.sysid)}).content.decode()
    assert "Marcar para" not in text and "Maria" not in text


def test_every_page_of_the_portal_ends_with_how_to_reach_the_clinic(booked):
    pages = ["", "marcar/", "documentos/", "recibos/", "acompanhantes/", f"consultas/{booked.appointment.sysid}/"]
    addresses = [booked.url(page) for page in pages] + [booked.slots_url()]
    for address in addresses:
        text = booked.client.get(address).content.decode()
        assert "Falar com a clínica" not in text, address  # Neither a phone nor an address in the agenda.
    scheduling = SchedulingService()
    with booked.clinic.as_user(booked.clinic.a.admin) as admin:
        practice = scheduling.practice(actor=admin)
        scheduling.update_practice(
            actor=admin,
            changes=(("phone", "9233334444"), ("address", "Rua A, 10"), ("city", "Manaus"), ("state", "AM")),
            expected_revision=practice.revision,
        )
    for address in addresses:
        response = booked.client.get(address)
        text = response.content.decode()
        assert response.status_code == 200 and "tel:9233334444" in text and "Como chegar" in text, address
        assert text.index("Rua A, 10, Manaus/AM") > text.index("</h1>")
    browser, path, query = page_of(change(booked, "cancelar"))
    assert "tel:9233334444" in browser.get(path, query).content.decode()
    gone = browser.get(path, {**query, "consulta": str(uuid4())})
    assert gone.status_code == 404


def test_the_checklist_of_the_agenda_knows_the_portal(booking, settings):  # noqa: F811
    """medvita-core#463: a portal nobody was invited to yet is not said to be open."""
    settings.SKELETON_PUBLIC_URL = "https://app.example.test"
    clinic = booking.clinic
    address = reverse("med_scheduling:settings-schedule-online", args=(clinic.org_a.pk, booking.schedule.sysid))
    admin = Client()
    admin.force_login(clinic.a.admin)
    text = admin.get(address).content.decode()
    assert "Falta ligar" in text and reverse("med_portal:settings_portal", args=(clinic.org_a.pk,)) in text
    booking.ready.invite(booking.ready.adult)
    text = admin.get(address).content.decode()
    assert "A página da clínica está aberta aos pacientes" in text and "Falta ligar" not in text
    assert f"https://app.example.test/portal/{clinic.org_a.pk}/" in text and "Copiar endereço" in text
    with clinic.as_user(clinic.a.reception) as actor:
        status = booking_portal(actor=actor)
    assert status.is_open and status.configure_url_name == ""  # Who does not manage the apps is not sent there.
    with clinic.as_user(clinic.b.admin, clinic.org_b) as actor:
        assert PortalService().is_in_use(actor=actor) is False
