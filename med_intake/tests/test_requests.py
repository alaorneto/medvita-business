"""The request and the patient's answer (#173): the link, the birth date, the steps, the seal and the schedule's events.

The patient goes through the core's public link with a plain ``Client`` (no session); the members
go through the services and the "Enviar pré-consulta" page.
"""

from __future__ import annotations

import re
from datetime import timedelta
from types import SimpleNamespace
from unittest import mock
from urllib.parse import urlsplit

import pytest
from django.test import Client
from django.urls import reverse

from applications.med_scheduling.service_api import SchedulingService
from skeleton.service_api import Conflict, NotFound
from skeleton.testing.jobs import run_pending_jobs
from skeleton.testing.slots import resolve_slot_for

from .. import integration
from ..models import IntakeAnswer, IntakeRequest
from ..service_api import IntakeService
from . import scenario
from .scenario import BIRTH, NAME, TYPED

ready = scenario.ready

LINK = re.compile(r"^/l/[0-9a-f-]{36}/[A-Za-z0-9_-]+/$")


@pytest.fixture
def asked(ready):
    """A request of "Curta" for an appointment of A: (scenario, appointment, patient, issued, path)."""
    patient = ready.patient()
    booked = ready.book(patient)
    issued = ready.request(booked)
    return SimpleNamespace(ready=ready, booked=booked, patient=patient, issued=issued, path=urlsplit(issued.url).path)


def row_of(ready, request_id):
    with ready.clinic.as_system(ready.a.side.organization):
        return IntakeRequest.objects.get(pk=request_id)


def answer_of(ready, request_id):
    with ready.clinic.as_system(ready.a.side.organization):
        return IntakeAnswer.objects.filter(request_id=request_id).first()


def post(path, step="", **values):
    data = {"birth_date": TYPED, **values}
    if step:
        data["step"] = step
    return Client().post(path, data)


def answer_all(asked, *, count="12"):
    """Through every step to the review: "Sim" with ``count`` cigarettes, one allergy."""
    keys = asked.ready.a.keys
    page = post(asked.path)
    assert page.status_code == 200 and "Hábitos" in page.content.decode()
    page = post(asked.path, "section", section=keys["habits"], **{keys["smokes"]: "yes", keys["count"]: count})
    assert page.status_code == 200, page.content.decode()
    allergy = keys["allergies"]
    page = post(
        asked.path,
        "section",
        section=keys["allergies_section"],
        **{f"{allergy}__1__substance": "Dipirona", f"{allergy}__1__reaction": "Urticária"},
    )
    assert page.status_code == 200 and "Confira antes de enviar" in page.content.decode()
    return page


# ------------------------------------------------------------------------------------- the link


def test_the_link_carries_no_personal_data_and_the_date_is_kept_only_as_a_digest(asked):
    ready = asked.ready
    assert LINK.match(asked.path)
    for secret in (str(asked.patient.sysid), str(asked.booked.sysid), BIRTH.isoformat(), TYPED):
        assert secret not in asked.issued.url
    row = row_of(ready, asked.issued.request.sysid)
    token = asked.path.rstrip("/").rsplit("/", 1)[-1]
    stored = " ".join(str(getattr(row, item.attname)) for item in IntakeRequest._meta.concrete_fields)
    assert token not in stored and BIRTH.isoformat() not in stored and TYPED not in stored
    assert len(row.birth_check) == 64 and row.link_id is not None
    assert asked.issued.request.status == "pending" and asked.issued.request.deadline == asked.booked.starts_at
    assert asked.issued.url not in repr(asked.issued)


def test_the_first_page_asks_the_birth_date_and_shows_only_the_clinic(asked):
    page = Client().get(asked.path)
    html = page.content.decode()
    assert page.status_code == 200 and "Sua data de nascimento" in html and "Consultório Central" in html
    assert NAME not in html and "Maria" not in html and "Dra. Ana" not in html and "Hábitos" not in html
    # Nor the appointment, which comes only after the birth date (#229).
    assert f"{asked.booked.starts_at.astimezone(scenario.SP):%d/%m/%Y}" not in html
    assert "continuar depois por este mesmo link" in html and "Só números, com dia, mês e ano" in html
    assert "Falar com a clínica" not in html  # The clinic has no phone yet.


def test_the_clinic_phone_is_at_the_foot_of_every_page_of_the_link(asked):
    ready = asked.ready
    with ready.clinic.as_user(ready.a.side.admin) as admin:
        practice = SchedulingService().practice(actor=admin)
        SchedulingService().update_practice(
            actor=admin, changes=(("phone", "1133334444"),), expected_revision=practice.revision
        )
    pages = [Client().get(asked.path), post(asked.path)]
    with mock.patch("django.utils.timezone.now", return_value=asked.booked.starts_at + timedelta(minutes=1)):
        pages.append(Client().get(asked.path))
    for page in pages:
        html = page.content.decode()
        assert "Falar com a clínica" in html and "tel:1133334444" in html


def test_after_the_birth_date_the_page_says_the_day_and_the_part(asked):
    """Typed with a numeric keyboard, without the slashes; the way on is the first button, for Enter."""
    page = Client().post(asked.path, {"birth_date": "31121980"})
    html = page.content.decode()
    when = asked.booked.starts_at.astimezone(scenario.SP)
    assert page.status_code == 200 and f"Consulta de {when:%d/%m/%Y} às {when:%H:%M}" in html
    assert 'class="flow-steps"' in html and "Revisão" in html and "Pode parar aqui e continuar depois" in html
    keys = asked.ready.a.keys
    page = post(asked.path, "section", section=keys["habits"], **{keys["smokes"]: "no"}).content.decode()
    assert page.index(">Continuar</button>") < page.index('value="back"')


def test_a_request_is_made_once_per_appointment_and_form(asked):
    ready = asked.ready
    with pytest.raises(Conflict) as again:
        ready.request(asked.booked, key="first")
    assert again.value.code == "request_exists"
    with pytest.raises(Conflict) as other:
        ready.request(asked.booked, key="second")
    assert other.value.code == "request_exists"


def test_a_patient_without_birth_date_is_not_asked(ready):
    booked = ready.book(ready.patient(birth_date=None))
    with pytest.raises(Conflict) as refused:
        ready.request(booked)
    assert refused.value.code == "no_birth_date"


def test_a_cancelled_or_started_appointment_is_not_asked(ready):
    patient = ready.patient()
    booked = ready.book(patient)
    with mock.patch("django.utils.timezone.now", return_value=booked.starts_at + timedelta(minutes=1)):
        with pytest.raises(Conflict) as started:
            ready.request(booked)
    assert started.value.code == "appointment_closed"
    with ready.clinic.as_user(ready.a.side.reception) as actor:
        SchedulingService().cancel(
            actor=actor, appointment_id=booked.sysid, reason="patient", expected_revision=booked.revision
        )
    with pytest.raises(Conflict) as cancelled:
        ready.request(booked, key="after")
    assert cancelled.value.code == "appointment_closed"


# ------------------------------------------------------------------------------- the birth date


def test_a_wrong_date_is_counted(asked):
    """The core rolls back a 4xx page: a wrong date answers 200 so that it is counted."""
    ready = asked.ready
    page = Client().post(asked.path, {"birth_date": "01/01/1980"})
    html = page.content.decode()
    assert page.status_code == 200 and "Restam 4 tentativas" in html and 'aria-invalid="true"' in html
    assert 'value="01/01/1980"' in html  # what was typed stays
    assert "Hábitos" not in html
    assert "Restam 3 tentativas" in Client().post(asked.path, {"birth_date": "não sei"}).content.decode()
    assert row_of(ready, asked.issued.request.sysid).failed_attempts == 2
    assert post(asked.path).status_code == 200


def test_five_wrong_dates_block_the_request_and_a_new_link_opens_it_again(asked):
    ready = asked.ready
    for _ in range(4):
        assert "Restam" in Client().post(asked.path, {"birth_date": "02/02/1990"}).content.decode()
    blocked = Client().post(asked.path, {"birth_date": "02/02/1990"})
    assert blocked.status_code == 200 and "bloqueado" in blocked.content.decode()
    row = row_of(ready, asked.issued.request.sysid)
    assert (row.status, row.failed_attempts, row.link_id) == ("blocked", 5, None)
    run_pending_jobs()  # The revocation runs after the visit.
    assert Client().get(asked.path).status_code == 404
    assert post(asked.path).status_code == 404
    with ready.clinic.as_user(ready.a.side.reception) as actor:
        again = IntakeService().resend(actor=actor, request_id=row.pk, expected_revision=row.revision)
    new_path = urlsplit(again.url).path
    assert new_path != asked.path and again.request.status == "pending" and again.request.failed_attempts == 0
    assert again.request.links_issued == 2
    assert Client().get(asked.path).status_code == 404
    assert post(new_path).status_code == 200


def test_a_resend_revokes_the_old_link_and_keeps_the_draft(asked):
    ready = asked.ready
    keys = ready.a.keys
    post(asked.path, "section", section=keys["habits"], **{keys["smokes"]: "no"})
    row = row_of(ready, asked.issued.request.sysid)
    with ready.clinic.as_user(ready.a.side.reception) as actor:
        again = IntakeService().resend(actor=actor, request_id=row.pk, expected_revision=row.revision)
        with pytest.raises(Conflict):
            IntakeService().resend(actor=actor, request_id=row.pk, expected_revision=row.revision)
    assert post(asked.path).status_code == 404
    assert row_of(ready, row.pk).draft == {keys["smokes"]: "no"}
    page = post(urlsplit(again.url).path)
    assert 'value="no" checked' in page.content.decode()


# --------------------------------------------------------------------------------- the steps


def test_the_patient_answers_step_by_step_and_the_answer_is_sealed(asked):
    ready = asked.ready
    keys = ready.a.keys
    review = answer_all(asked).content.decode()
    assert "Cigarros por dia" in review and "12" in review and "Dipirona — Urticária" in review
    done = post(asked.path, "submit")
    html = done.content.decode()
    when = asked.booked.starts_at.astimezone(scenario.SP)
    assert done.status_code == 200 and "Respostas enviadas. Obrigado." in html and "Pode fechar esta página" in html
    assert f"em {when:%d/%m/%Y} às {when:%H:%M}" in html
    row = row_of(ready, asked.issued.request.sysid)
    assert (row.status, row.draft, row.link_id) == ("answered", {}, None)
    assert row.answered_at is not None
    run_pending_jobs()
    sealed = answer_of(ready, row.pk)
    assert sealed.is_sealed and sealed.sealed_by == asked.patient.sysid
    assert sealed.answers == {
        keys["smokes"]: "yes",
        keys["count"]: "12",
        keys["allergies"]: [{"substance": "Dipirona", "reaction": "Urticária"}],
    }
    assert Client().get(asked.path).status_code == 404
    assert post(asked.path, "submit").status_code == 404


def test_a_sealed_answer_never_changes(asked):
    answer_all(asked)
    post(asked.path, "submit")
    ready = asked.ready
    with ready.clinic.as_system(ready.a.side.organization):
        sealed = IntakeAnswer.objects.get(request_id=asked.issued.request.sysid)
        sealed.answers = {"q1": "no"}
        with pytest.raises(Exception, match="(?i)seal"):
            sealed.save()


def test_a_hidden_question_is_not_kept_and_a_blank_required_one_is_asked(asked):
    keys = asked.ready.a.keys
    missing = post(asked.path, "section", section=keys["habits"], **{keys["smokes"]: "yes"})
    assert missing.status_code == 400 and "Responda esta pergunta." in missing.content.decode()
    out_of_range = post(asked.path, "section", section=keys["habits"], **{keys["smokes"]: "yes", keys["count"]: "500"})
    assert out_of_range.status_code == 400
    page = post(asked.path, "section", section=keys["habits"], **{keys["smokes"]: "no", keys["count"]: "12"})
    assert page.status_code == 200
    post(asked.path, "section", section=keys["allergies_section"])
    assert post(asked.path, "submit").status_code == 200
    assert answer_of(asked.ready, asked.issued.request.sysid).answers == {keys["smokes"]: "no"}


def test_submitting_before_the_required_answers_goes_back_to_them(asked):
    page = post(asked.path, "submit")
    assert page.status_code == 400 and "Faltam respostas obrigatórias" in page.content.decode()
    assert answer_of(asked.ready, asked.issued.request.sysid) is None


def test_going_back_keeps_what_was_typed(asked):
    keys = asked.ready.a.keys
    post(asked.path, "section", section=keys["habits"], **{keys["smokes"]: "no"})
    allergy = keys["allergies"]
    back = post(
        asked.path, "section", section=keys["allergies_section"], go="back", **{f"{allergy}__1__substance": "Látex"}
    )
    assert back.status_code == 200 and "Hábitos" in back.content.decode()
    assert row_of(asked.ready, asked.issued.request.sysid).draft[allergy] == [{"substance": "Látex", "reaction": ""}]


def test_a_changed_foreign_or_expired_link_gets_the_core_neutral_page(asked):
    """The core's page, not the app's: it does not even say which app the link was for."""
    ready = asked.ready
    _, prefix, organization, token, _ = asked.path.split("/")
    changed = f"/{prefix}/{organization}/{token[:-2]}{'AA' if token[-2:] != 'AA' else 'BB'}/"
    foreign = f"/{prefix}/{ready.b.side.pk}/{token}/"
    for path in (changed, foreign):
        page = Client().get(path)
        assert page.status_code == 404 and "Pré-consulta" not in page.content.decode()
        assert post(path).status_code == 404
    expired = asked.issued.link_expires_at + timedelta(minutes=1)
    with mock.patch("django.utils.timezone.now", return_value=expired):
        page = Client().get(asked.path)
    assert page.status_code == 404 and "Pré-consulta" not in page.content.decode()


def test_the_page_closes_when_the_appointment_starts(asked):
    """Past the start the link still opens, but the page says why it closed (the clinic only)."""
    with mock.patch("django.utils.timezone.now", return_value=asked.booked.starts_at + timedelta(minutes=1)):
        page = post(asked.path)
    html = page.content.decode()
    assert page.status_code == 410 and "O prazo para responder terminou" in html and NAME not in html
    assert "Consultório Central" in html and "diga durante o atendimento" in html
    assert answer_of(asked.ready, asked.issued.request.sysid) is None


def test_the_answered_event_carries_only_ids(asked):
    from skeleton.testing.events import capture_events

    answer_all(asked)
    with capture_events() as events:
        post(asked.path, "submit")
    (event,) = [item for item in events if item.event_type == integration.ANSWERED_EVENT]
    assert event.record_sysid == asked.issued.request.sysid
    assert event.data == {"appointment": str(asked.booked.sysid), "patient": str(asked.patient.sysid)}


# ------------------------------------------------------------------------------ the schedule


def test_a_cancelled_appointment_cancels_the_request_and_its_link(asked):
    ready = asked.ready
    keys = ready.a.keys
    post(asked.path, "section", section=keys["habits"], **{keys["smokes"]: "no"})
    with ready.clinic.as_user(ready.a.side.reception) as actor:
        SchedulingService().cancel(
            actor=actor, appointment_id=asked.booked.sysid, reason="patient", expected_revision=asked.booked.revision
        )
    run_pending_jobs()
    row = row_of(ready, asked.issued.request.sysid)
    assert (row.status, row.draft, row.link_id) == ("cancelled", {}, None) and row.cancelled_at is not None
    assert Client().get(asked.path).status_code == 404


def test_a_rescheduled_appointment_moves_the_deadline(asked):
    ready = asked.ready
    later = asked.booked.starts_at + timedelta(days=7)
    with ready.clinic.as_user(ready.a.side.reception) as actor:
        moved = SchedulingService().reschedule(
            actor=actor,
            appointment_id=asked.booked.sysid,
            starts_at=later,
            expected_revision=asked.booked.revision,
            idempotency_key="later",
        )
    run_pending_jobs()
    row = row_of(ready, asked.issued.request.sysid)
    assert row.deadline == moved.starts_at and row.status == "pending"
    assert post(asked.path).status_code == 200


# ---------------------------------------------------------------------------- access and isolation


def test_another_organization_and_who_does_not_read_the_center_see_nothing(asked):
    ready = asked.ready
    with ready.clinic.as_user(ready.b.side.reception, ready.b.side.organization) as actor:
        with pytest.raises(NotFound):
            IntakeService().appointment_requests(actor=actor, appointment_id=asked.booked.sysid)
        with pytest.raises(NotFound):
            IntakeService().request_form(
                actor=actor, appointment_id=asked.booked.sysid, form_id=ready.a.form.sysid, idempotency_key="b"
            )
    with ready.clinic.as_user(ready.a.side.finance) as actor:
        with pytest.raises(NotFound):
            IntakeService().patient_requests(actor=actor, patient_id=asked.patient.sysid)
    with ready.clinic.as_user(ready.a.side.reception) as actor:
        (only,) = IntakeService().patient_requests(actor=actor, patient_id=asked.patient.sysid)
    assert only.sysid == asked.issued.request.sysid


def test_the_timeline_and_the_report_show_no_answer(asked):
    ready = asked.ready
    answer_all(asked)
    post(asked.path, "submit")
    with ready.clinic.as_user(ready.a.side.reception) as actor:
        (entry,) = integration.timeline_provider(actor=actor, patient_id=asked.patient.sysid, before=None, limit=10)
        lines = integration.patient_data(actor=actor, patient_id=asked.patient.sysid)
    assert entry.title == "Pré-consulta respondida"
    (line,) = lines
    assert line[1] == "Curta: Respondido" and "Dipirona" not in str(lines)
    with ready.clinic.as_user(ready.a.side.finance) as actor:
        assert integration.timeline_provider(actor=actor, patient_id=asked.patient.sysid, before=None, limit=10) == ()


# ------------------------------------------------------------------------------- the send page


def send_url(ready, appointment, place=None):
    place = place or ready.a
    return reverse("med_intake:send", args=(place.side.pk, appointment.sysid))


def client_for(user):
    client = Client()
    client.force_login(user)
    return client


def test_the_reception_asks_for_a_form_and_sees_the_link_once(ready):
    patient = ready.patient()
    booked = ready.book(patient)
    client = client_for(ready.a.side.reception)
    page = client.get(send_url(ready, booked))
    html = page.content.decode()
    assert page.status_code == 200 and "Curta" in html and "Anamnese geral" in html and "Gerar link" in html
    token = re.search(r'name="token" value="([0-9a-f-]{36})"', html).group(1)
    sent = client.post(send_url(ready, booked), {"op": "request", "form": str(ready.a.form.sysid), "token": token})
    html = sent.content.decode()
    assert sent.status_code == 200 and 'id="intake-link"' in html and "/l/" in html and "Gerar novo link" in html
    path = urlsplit(re.search(r'id="intake-link" value="([^"]+)"', html).group(1)).path
    assert Client().get(path).status_code == 200
    shown = client.get(send_url(ready, booked)).content.decode()
    assert path not in shown and 'id="intake-link"' not in shown  # the link is shown only once


def test_the_send_page_is_a_missing_page_for_another_organization_and_finance(ready):
    booked = ready.book(ready.patient())
    assert client_for(ready.b.side.reception).get(send_url(ready, booked)).status_code == 404
    assert client_for(ready.a.side.finance).get(send_url(ready, booked)).status_code == 404


@pytest.fixture
def both(ready):
    """A person of reception in A and in B, for the slot contract."""
    return ready.clinic.shared_person("intake-slots", "reception")


def subject(ready, organization, *, asked: bool):
    place = ready.a if organization.pk == ready.a.side.pk else ready.b
    booked = ready.book(ready.patient(place), place)
    if asked:
        ready.request(booked, place, key=f"contract-{booked.sysid}")
    return {"appointment_id": booked.sysid}


def names(slot, actor, organization, appointment_id):
    found = resolve_slot_for(slot, actor=actor, organization=organization, appointment_id=appointment_id)
    return {item.contribution.name for item in found if item.contribution.owner_app == "med_intake"}


@pytest.mark.parametrize(
    ("slot", "name", "asked"),
    [
        ("med_scheduling.appointment_actions", "med_intake.send", False),
        ("med_scheduling.appointment_panels", "med_intake.requests", True),
    ],
)
def test_the_contributions_keep_the_slot_contract(ready, both, slot, name, asked):
    """The core's kit (``assert_slot_contract``), steps 1 to 3 and 5, written out (step 0 is the system check).

    The kit's step 4 switches the slot's owner (Agenda) off with the whole Medvita Core suite,
    which the core refuses while Pré-consulta, outside the suite, depends on it; so its steps run
    here one by one, and step 4 stays with the core, which has no app of its own depending on it.
    """
    clinic = ready.clinic
    in_a = subject(ready, clinic.org_a, asked=asked)["appointment_id"]
    in_b = subject(ready, clinic.org_b, asked=asked)["appointment_id"]
    assert names(slot, both, clinic.org_a, in_a) == {name}
    assert names(slot, ready.a.side.finance, clinic.org_a, in_a) == set()
    assert names(slot, both, clinic.org_b, in_b) == {name}
    assert names(slot, both, clinic.org_b, in_a) == set()  # A's appointment seen from B
    clinic.deactivate("med_intake", clinic.org_a)
    assert names(slot, both, clinic.org_a, in_a) == set()
    assert names(slot, both, clinic.org_b, in_b) == {name}
