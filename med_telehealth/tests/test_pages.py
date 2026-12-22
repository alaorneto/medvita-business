"""The pages of the teleconsultation: the day's rooms, the room, the entry, the link, the documents, the setup."""

from __future__ import annotations

import re
from unittest import mock
from urllib.parse import urlsplit

from django.test import Client
from django.urls import reverse

from applications.med_records.service_api import RecordsService
from skeleton.testing.documents import pdf_engine_double
from skeleton.testing.jobs import run_pending_jobs

from ..service_api import TelehealthService
from . import scenario as setup

scenario = setup.scenario
visit = setup.visit


def client_for(scenario, user):
    client = Client()
    client.force_login(user)
    return client


def base(scenario):
    return reverse("med_telehealth:home", args=(scenario.clinic.org_a.pk,)).rstrip("/")


def test_the_day_lists_the_rooms_and_the_room_page_shows_no_secret(scenario):
    booked = scenario.book(9)
    client = client_for(scenario, scenario.side.reception)
    page = client.get(f"{base(scenario)}/?dia={scenario.monday.isoformat()}").content.decode()
    assert "Maria Aparecida da Silva" in page and "09:00–09:30" in page and "Abre às 08:45" in page
    assert f'href="{base(scenario)}/appointments/{booked.sysid}/"' in page and "Dia anterior" in page
    room = client.get(f"{base(scenario)}/appointments/{booked.sysid}/").content.decode()
    assert "Sala da teleconsulta" in room and "A chamada não é gravada." in room and "/l/" not in room
    assert "mv-" not in room and "Gerar novo link do paciente" in room
    assert "Entrar na teleconsulta" not in room  # Only the professional of the schedule enters.
    with scenario.on_monday(9):
        issued = client.post(f"{base(scenario)}/appointments/{booked.sysid}/link/")
    text = issued.content.decode()
    assert issued.status_code == 200 and "/l/" in text and "no-store" in issued["Cache-Control"]
    assert "/l/" not in client.get(f"{base(scenario)}/appointments/{booked.sysid}/").content.decode()


def test_the_professional_enters_from_the_page_and_the_call_goes_to_the_draft(scenario):
    booked = scenario.book(9)
    client = client_for(scenario, scenario.side.doctor)
    with scenario.on_monday(8, 50):
        room = client.get(f"{base(scenario)}/appointments/{booked.sysid}/").content.decode()
        assert "Entrar na teleconsulta" in room
        entered = client.post(f"{base(scenario)}/appointments/{booked.sysid}/enter/")
        assert entered.status_code == 303 and "/l/" in entered["Location"]
        assert Client().get(urlsplit(entered["Location"]).path)["Location"].endswith("as=professional")
    with scenario.clinic.as_user(scenario.side.doctor) as doctor:
        assert TelehealthService().room(actor=doctor, appointment_id=booked.sysid).recorded_at is not None


def test_the_video_opens_apart_and_the_page_goes_on_to_the_encounter(scenario):
    """#230: one writer of the draft: the room's page, on its way to it; after the call, the encounter comes first."""
    booked = scenario.book(9)
    client = client_for(scenario, scenario.side.doctor)
    room, enter = f"{base(scenario)}/appointments/{booked.sysid}/", "enter/"
    with scenario.on_monday(8, 50):
        page = client.get(room).content.decode()
        form = page[page.index(f'action="{room}{enter}"') :].split(">")[0]
        assert 'target="_blank"' in form and 'data-then-submit="encounter-form"' in form
        assert "Abrir atendimento" in page and "<script>" not in page
        assert client.post(f"{room}{enter}", {"follow": "1"}).status_code == 303
        assert scenario.room(booked, scenario.side.doctor).recorded_at is None
        opened = client.post(f"{room}record/")
    encounter = scenario.room(booked, scenario.side.doctor).encounter_id
    assert opened.status_code == 302
    assert opened["Location"] == reverse("med_records:encounter_edit", args=(scenario.clinic.org_a.pk, encounter))
    with scenario.on_monday(9, 25):
        after = client.get(room).content.decode()
        assert "Continuar atendimento" in after and "Entrar de novo" in after and "Você entrou às 08:50." in after
    with scenario.on_monday(11):
        ended = client.get(room).content.decode()
        assert "Encerrada" in ended and "Continuar atendimento" in ended and "/enter/" not in ended


def test_the_room_shows_the_allergies_only_to_who_reads_the_chart(scenario):
    booked = scenario.book(9)
    with scenario.clinic.as_user(scenario.side.doctor) as doctor:
        records = RecordsService()
        (chart,) = records.charts_for_patient(actor=doctor, patient_id=scenario.patient.sysid)
        records.add_allergy(
            actor=doctor, chart_id=chart.sysid, substance="Penicilina", severity="severe", idempotency_key="a1"
        )
    room = f"{base(scenario)}/appointments/{booked.sysid}/"
    seen = client_for(scenario, scenario.side.doctor).get(room).content.decode()
    assert "Penicilina" in seen and "GRAVE" in seen
    reception = client_for(scenario, scenario.side.reception).get(room).content.decode()
    assert "Penicilina" not in reception and "Documentos da teleconsulta" not in reception
    assert "encounter-form" not in reception and "Ver consulta" in reception


def test_the_teleconsultations_are_a_tab_of_the_agenda(scenario):
    organization = scenario.clinic.org_a.pk
    day = reverse("med_scheduling:day", args=(organization,))
    doctor = client_for(scenario, scenario.side.doctor)
    assert f'href="{base(scenario)}/"' in doctor.get(day).content.decode()
    page = doctor.get(f"{base(scenario)}/").content.decode()
    assert f'href="{base(scenario)}/" aria-current="page"' in page and f'href="{day}"' in page
    finance = client_for(scenario, scenario.side.finance)
    assert f'href="{base(scenario)}/"' not in finance.get(day).content.decode()
    assert finance.get(f"{base(scenario)}/").status_code == 403  # The core's page for who has no access to the app.


def test_a_document_of_the_teleconsultation_reaches_the_patient_by_its_link(scenario):
    """Acceptance (#22): the PDF issued in the call, by a link of 30 days, with the notice."""
    booked = scenario.book(9)
    records = RecordsService()
    with scenario.on_monday(9, 20), scenario.clinic.as_user(scenario.side.doctor) as doctor:
        (chart,) = records.charts_for_patient(actor=doctor, patient_id=scenario.patient.sysid)
        draft = records.draft_document(
            actor=doctor, chart_id=chart.sysid, kind="med_records.simple_prescription", idempotency_key="rx"
        )
        draft = records.update_document(
            actor=doctor,
            document_id=draft.header.sysid,
            title="Receita simples",
            body="Dipirona 500 mg, 1 comprimido de 6/6 h se dor.",
            expected_revision=draft.header.revision,
        )
        document = records.issue_document(
            actor=doctor, document_id=draft.header.sysid, expected_revision=draft.header.revision
        )
        records.issue_document_pdf(actor=doctor, document_id=document.header.sysid, idempotency_key="pdf")
    with mock.patch("django.utils.timezone.now", return_value=scenario.at(9, 21)), pdf_engine_double():
        run_pending_jobs()
    client = client_for(scenario, scenario.side.doctor)  # The reception does not read the chart.
    with scenario.on_monday(9, 30):
        room = client.get(f"{base(scenario)}/appointments/{booked.sysid}/").content.decode()
        assert "Receita simples" in room and "Enviar ao paciente" in room
        sent = client.post(f"{base(scenario)}/appointments/{booked.sysid}/documents/{document.header.sysid}/")
    assert sent.status_code == 302
    (notice,) = scenario.sent
    assert "Dipirona" not in notice["text"] and "documento da sua teleconsulta" in notice["text"]
    path = urlsplit(re.search(r"https?://\S+/l/\S+/", notice["text"]).group(0)).path
    with scenario.on_monday(10):
        pdf = Client().get(path)
    assert pdf.status_code == 200 and pdf["Content-Type"] == "application/pdf"
    page = client.get(f"{base(scenario)}/appointments/{booked.sysid}/").content.decode()
    assert "Enviar de novo" in page


def test_the_setup_step_and_the_link_setting(scenario):
    found, clinic = scenario, scenario.clinic
    client = client_for(found, found.side.admin)
    page = client.get(reverse("med_telehealth:setup", args=(clinic.org_a.pk,))).content.decode()
    assert "A telemedicina está ligada." in page
    settings_page = client.get(reverse("med_telehealth:settings", args=(clinic.org_a.pk,))).content.decode()
    assert "O link é enviado automaticamente." in settings_page
    revision = re.search(r'name="expected_revision" value="(\d+)"', settings_page).group(1)
    client.post(
        reverse("med_telehealth:settings", args=(clinic.org_a.pk,)), {"enabled": "0", "expected_revision": revision}
    )
    assert "Mensagens e portal" in settings_page
    with clinic.as_user(found.side.admin) as admin:
        assert TelehealthService().telehealth(actor=admin).send_link is False
