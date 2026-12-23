"""The teleconsultation (#17): the room follows the appointment, the term before each call, the record, the provider."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

import pytest

from applications.med_patients.service_api import PatientService
from applications.med_records.service_api import RecordsService
from applications.med_scheduling.service_api import SchedulingService
from skeleton.service_api import Conflict, Forbidden, NotFound

from ..backends import PATIENT, PROFESSIONAL, Participant, ProviderSettings
from ..backends.jitsi import JitsiBackend, token
from ..models import Room
from ..service_api import PURPOSE, SECTION_TYPE, TERM_VERSION, TelehealthService
from . import scenario as setup

scenario = setup.scenario
visit = setup.visit


def test_a_teleconsultation_gets_a_room_and_an_in_person_one_does_not(scenario):
    """Acceptance (#19): the room is the appointment's, with a name nobody guesses and nobody sees."""
    video = scenario.book(9)
    scenario.book(10, modality="in_person")
    room = scenario.room(video)
    assert (room.status, room.starts_at, room.opens_at) == ("open", scenario.at(9), scenario.at(8, 45))
    assert room.closes_at == scenario.at(10, 30)  # 30 minutes of appointment and 60 after its end.
    assert not hasattr(room, "name")
    with scenario.clinic.as_system():
        (row,) = Room.objects.all()
    assert row.name.startswith("mv-") and len(row.name) == 35


def test_the_room_closes_with_the_appointment_and_moves_with_it(scenario):
    booked = scenario.book(9)
    scenario.send_links(7)
    with scenario.clinic.as_system():
        link_id = Room.objects.get().link_id
    assert link_id is not None
    scheduling = SchedulingService()
    with scenario.clinic.as_user(scenario.side.reception) as actor:
        moved = scheduling.reschedule(
            actor=actor, appointment_id=booked.sysid, starts_at=scenario.at(11), expected_revision=booked.revision
        )
    scenario.jobs()
    room = scenario.room(booked)
    assert (room.starts_at, room.link_sent_at) == (scenario.at(11), None)  # A new link goes before the new time.
    with scenario.clinic.as_user(scenario.side.reception) as actor:
        moved = scheduling.set_modality(
            actor=actor, appointment_id=booked.sysid, modality="in_person", expected_revision=moved.revision
        )
    scenario.jobs()
    assert (scenario.room(booked).status, scenario.room(booked).closed_reason) == ("closed", "in_person")
    with scenario.clinic.as_user(scenario.side.reception) as actor:
        moved = scheduling.set_modality(
            actor=actor, appointment_id=booked.sysid, modality="telehealth", expected_revision=moved.revision
        )
    scenario.jobs()
    assert scenario.room(booked).status == "open"
    with scenario.clinic.as_user(scenario.side.reception) as actor:
        scheduling.cancel(actor=actor, appointment_id=booked.sysid, reason="patient", expected_revision=moved.revision)
    scenario.jobs()
    assert (scenario.room(booked).status, scenario.room(booked).closed_reason) == ("closed", "cancelled")


def test_the_link_goes_three_hours_before_once_and_the_patient_enters_after_the_term(scenario):
    """Acceptance (#19, #20): the link, the term in each teleconsultation, the consent, the arrival."""
    booked = scenario.book(11)
    scenario.send_links(7)  # Four hours before: not yet.
    assert scenario.sent == []
    scenario.send_links(8, 30)
    scenario.send_links(8, 45)  # Once.
    (notice,) = scenario.sent
    assert notice["patient_id"] == scenario.patient.sysid and notice["purpose"] == "med_patients.contact"
    assert "às 11:00" in notice["text"] and "Maria" in notice["text"] and "Aparecida" not in notice["text"]
    path = scenario.sent_path()
    with scenario.on_monday(9):
        page = visit(path)
        assert page.status_code == 200 and "A sala abre às 10:45" in page.content.decode()
    with scenario.on_monday(10, 50):
        page = visit(path).content.decode()
        assert "não é gravada" in page and "Dra. Ana" in page
        refused = visit(path, {})
        assert refused.status_code == 400 and "marque que concorda" in refused.content.decode()
        entered = visit(path, {"agree": "1"})
    assert entered.status_code == 303 and "no-store" in entered["Cache-Control"]
    assert entered["Location"].startswith("https://video.example.test/mv-") and entered["Location"].endswith(
        "as=patient"
    )
    joined = scenario.video.joined[-1]
    assert joined["participant"].role == PATIENT and joined["participant"].display_name == "Paciente"
    assert joined["settings"] == ProviderSettings("video.example.test", "medvita", "s3cr3t-of-the-video-server")
    assert (joined["not_before"], joined["expires_at"]) == (scenario.at(10, 45), scenario.at(12, 30))
    room = scenario.room(booked)
    assert room.consented_at == scenario.at(10, 50) and room.term_version == TERM_VERSION
    assert room.patient_joined_at == scenario.at(10, 50)
    assert scenario.appointment(booked).status == "arrived"
    with scenario.clinic.as_user(scenario.side.reception) as actor:
        consents = PatientService().consents(actor=actor, patient_id=scenario.patient.sysid)
    assert any(item.purpose == PURPOSE and item.collected_via == "link" for item in consents)


def test_without_contact_nothing_goes_and_the_clinic_hands_a_new_link(scenario):
    with scenario.clinic.as_user(scenario.side.reception) as actor:
        patients = PatientService()
        (consent,) = [
            item
            for item in patients.consents(actor=actor, patient_id=scenario.patient.sysid)
            if item.purpose == "med_patients.contact"
        ]
        patients.revoke_consent(actor=actor, consent_id=consent.sysid, expected_revision=consent.revision)
    booked = scenario.book(11)
    scenario.send_links(9)
    assert scenario.sent == [] and scenario.room(booked).link_sent_at is not None  # Tried, not again.
    with scenario.on_monday(9), scenario.clinic.as_user(scenario.side.reception) as actor:
        first = TelehealthService().patient_link(actor=actor, appointment_id=booked.sysid)
        second = TelehealthService().patient_link(actor=actor, appointment_id=booked.sysid)
    with scenario.on_monday(10, 50):
        assert visit(urlsplit(first.url).path).status_code == 404  # The previous one stopped.
        assert visit(urlsplit(second.url).path).status_code == 200
    with scenario.on_monday(9), scenario.clinic.as_user(scenario.side.finance) as actor:
        with pytest.raises((NotFound, Forbidden)):
            TelehealthService().patient_link(actor=actor, appointment_id=booked.sysid)


def test_only_the_professional_of_the_schedule_enters_and_records_the_call(scenario):
    """Acceptance (#19, #21): the professional moderates; the section goes to their draft."""
    booked = scenario.book(9)
    service = TelehealthService()
    with scenario.on_monday(8, 0), scenario.clinic.as_user(scenario.side.doctor) as doctor:
        assert service.can_enter(actor=doctor, appointment_id=booked.sysid) is False
        with pytest.raises(Conflict) as early:
            service.enter(actor=doctor, appointment_id=booked.sysid)
    assert early.value.code == "not_open_yet"
    with scenario.on_monday(8, 50), scenario.clinic.as_user(scenario.side.reception) as actor:
        assert service.can_enter(actor=actor, appointment_id=booked.sysid) is False
        with pytest.raises(Forbidden):
            service.enter(actor=actor, appointment_id=booked.sysid)
    with scenario.on_monday(8, 50):
        with scenario.clinic.as_user(scenario.side.doctor) as doctor:
            assert service.can_enter(actor=doctor, appointment_id=booked.sysid) is True
            issued = service.enter(actor=doctor, appointment_id=booked.sysid)
        assert issued.expires_at == scenario.at(8, 55)
        entered = visit(urlsplit(issued.url).path)
        assert entered.status_code == 303 and entered["Location"].endswith("as=professional")
        assert scenario.video.joined[-1]["participant"] == Participant(
            PROFESSIONAL, "Dra. Ana", f"professional-{scenario.schedule.sysid}"
        )
    with scenario.on_monday(8, 52), scenario.clinic.as_user(scenario.side.doctor) as doctor:
        room = service.record(actor=doctor, appointment_id=booked.sysid)
        encounter = RecordsService().encounter(actor=doctor, encounter_id=room.encounter_id)
    (section,) = [item for item in encounter.sections if item.section_type == SECTION_TYPE]
    data = json.loads(section.data_json)
    assert data["platform"] == "Vídeo de teste" and data["consent"] is False
    assert data["professional_joined_at"].endswith("08:50") and not data.get("patient_joined_at")
    assert encounter.header.appointment_id == booked.sysid and encounter.header.signed is False


def test_without_the_video_server_the_entry_says_so(scenario, monkeypatch):
    from .. import public

    booked = scenario.book(9)
    monkeypatch.setattr(public, "provider_settings", lambda: ProviderSettings("", "medvita", "s3cr3t"))
    with scenario.on_monday(8, 50):
        with scenario.clinic.as_user(scenario.side.doctor) as doctor:
            issued = TelehealthService().enter(actor=doctor, appointment_id=booked.sysid)
        page = visit(urlsplit(issued.url).path)
    text = page.content.decode()
    assert page.status_code == 503 and "fora do ar" in text and "não é no seu celular" in text
    assert "Tentar de novo" in text and "Falar com a clínica" not in text  # Neither a phone nor an address yet.


def test_each_page_of_the_link_says_what_to_do_and_how_to_talk_to_the_clinic(scenario):
    """#230: early, open and closed; the term stays before the button, and the phone is the clinic's."""
    with scenario.clinic.as_user(scenario.side.admin) as admin:
        scheduling = SchedulingService()
        practice = scheduling.practice(actor=admin)
        scheduling.update_practice(
            actor=admin,
            changes=(("phone", "11 3333-4444"), ("address", "Rua A, 10"), ("city", "São Paulo"), ("state", "SP")),
            expected_revision=practice.revision,
        )
    booked = scenario.book(9)
    scenario.send_links(7)
    path = scenario.sent_path()
    with scenario.on_monday(8, 0):
        early = visit(path).content.decode()
        assert "A sala abre às 08:45" in early and "Volte a este mesmo link" in early and 'name="agree"' not in early
        assert 'href="tel:1133334444"' in early and "Rua A, 10, São Paulo/SP" in early
    with scenario.on_monday(8, 50):
        ready = visit(path).content.decode()
        assert ready.index('name="agree"') < ready.index("Concordar e entrar na sala")
        assert "toque em Permitir" in ready and 'href="tel:' in ready
    with scenario.on_monday(10, 25):
        assert visit(path).status_code == 200
    with scenario.clinic.as_system():
        row = Room.objects.get(appointment_id=booked.sysid)
        row.status, row.closed_reason = Room.Status.CLOSED, "in_person"
        row.save()
    with scenario.on_monday(8, 50):
        closed = visit(path)
    text = closed.content.decode()
    assert closed.status_code == 404 and "a clínica enviou um link novo" in text and 'href="tel:' in text


def test_another_organization_sees_no_room(scenario):
    booked = scenario.book(9)
    with scenario.clinic.as_user(scenario.clinic.b.admin, scenario.clinic.org_b) as other:
        with pytest.raises(NotFound):
            TelehealthService().room(actor=other, appointment_id=booked.sysid)
    with scenario.clinic.as_system(scenario.clinic.org_b):
        assert not Room.objects.exists()


def _decode(part: str) -> dict:
    return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))


def test_the_jitsi_token_is_signed_for_one_person_one_room_and_the_window():
    """ADR 1: HS256 with the server's secret, the room, the window, the moderator; recording off."""
    settings = ProviderSettings("video.example.test", "medvita", "s3cr3t")
    start = datetime(2026, 1, 5, 11, 45, tzinfo=UTC)
    end = start + timedelta(hours=2)
    made = token(
        settings=settings,
        room="mv-abc",
        participant=Participant(PATIENT, "Paciente", "patient-1"),
        not_before=start,
        expires_at=end,
    )
    header, claims, signature = made.split(".")
    expected = hmac.new(b"s3cr3t", f"{header}.{claims}".encode(), hashlib.sha256).digest()
    assert base64.urlsafe_b64decode(signature + "=" * (-len(signature) % 4)) == expected
    found = _decode(claims)
    assert (found["aud"], found["iss"], found["sub"], found["room"]) == (
        "medvita",
        "medvita",
        "video.example.test",
        "mv-abc",
    )
    assert (found["nbf"], found["exp"]) == (int(start.timestamp()), int(end.timestamp()))
    assert found["context"]["user"]["moderator"] is False and found["context"]["features"]["recording"] is False
    url = JitsiBackend().join_url(
        settings=settings,
        room="mv-abc",
        participant=Participant(PROFESSIONAL, "Dra. Ana", "p"),
        not_before=start,
        expires_at=end,
    )
    assert url.startswith("https://video.example.test/mv-abc?jwt=") and "fileRecordingsEnabled=false" in url
    assert "s3cr3t" not in url and repr(settings).count("s3cr3t") == 0


def _certificate(scenario, key):
    records = RecordsService()
    with scenario.clinic.as_user(scenario.side.doctor) as doctor:
        (chart,) = records.charts_for_patient(actor=doctor, patient_id=scenario.patient.sysid)
        draft = records.draft_document(
            actor=doctor, chart_id=chart.sysid, kind="med_records.certificate", idempotency_key=key
        )
        draft = records.update_document(
            actor=doctor,
            document_id=draft.header.sysid,
            title="Atestado médico",
            body="Afastamento de 2 dias.",
            expected_revision=draft.header.revision,
        )
        issued = records.issue_document(
            actor=doctor, document_id=draft.header.sysid, expected_revision=draft.header.revision
        )
        assert records.verify_document(actor=doctor, document_id=issued.header.sysid).valid
    return issued.body


def test_the_document_issued_in_the_teleconsultation_says_so(scenario):
    """CFM 2.314/2022, art. 13 (#216): only the professional's document during the open room carries the line."""
    from ..service_api import DOCUMENT_NOTE

    scenario.book(9)
    with scenario.on_monday(9, 20):
        during = _certificate(scenario, "during")
    with scenario.on_monday(11, 30):
        later = _certificate(scenario, "later")
    assert during == f"Afastamento de 2 dias.\n\n{DOCUMENT_NOTE}"
    assert later == "Afastamento de 2 dias."
    in_person = scenario.book(11, modality="in_person")
    with scenario.clinic.as_system():
        assert not Room.objects.filter(appointment_id=in_person.sysid).exists()
    with scenario.on_monday(11, 10):
        assert _certificate(scenario, "in-person") == "Afastamento de 2 dias."
