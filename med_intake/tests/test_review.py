from datetime import timedelta
from types import SimpleNamespace
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
from django.urls import reverse

from applications.med_patients.service_api import PatientService
from applications.med_records.service_api import RecordsService
from applications.med_scheduling.service_api import SchedulingService
from skeleton.service_api import Conflict, InvalidInput, NotFound
from skeleton.testing.jobs import run_pending_jobs
from skeleton.testing.slots import resolve_slot_for

from .. import integration
from ..service_api import IntakeService
from . import scenario
from . import test_requests as links
from .test_pages import client_for, url

ready = links.ready
asked = links.asked


def test_import(asked):
    ready = asked.ready
    side = ready.a.side
    service = IntakeService()
    records = RecordsService()
    links.answer_all(asked)
    links.post(asked.path, "submit")
    patient = asked.patient.sysid
    with ready.clinic.as_user(side.admin) as actor:
        records.setup(actor=actor, mode="per_professional", idempotency_key="archive")
    with ready.clinic.as_user(side.doctor) as actor:
        chart = records.open_chart(actor=actor, patient_id=patient)
        draft = records.start_encounter(actor=actor, chart_id=chart.sysid, idempotency_key="draft").header
        (answer,) = service.clinical_answers(actor=actor, patient_id=patient, encounter_id=draft.sysid)
        assert "Você fuma?: Sim" in answer.text
        assert any(
            entry.target_app == "med_intake" and entry.actor_id == side.doctor.pk
            for entry in records.access_log(actor=actor, chart_id=chart.sysid).items
        )
    with ready.clinic.as_user(side.admin) as actor:
        with pytest.raises(NotFound):
            service.import_answer(actor=actor, encounter_id=draft.sysid, request_id=answer.request_id)
    subject = dict(patient_id=patient, chart_id=chart.sysid, encounter_id=draft.sysid)
    for slot, name, params in (
        ("med_records.encounter_draft_actions", "med_intake.import", subject),
        ("med_patients.tabs", "med_intake.answers_tab", {"patient_id": patient}),
    ):
        for user in (side.doctor, side.reception):
            items = resolve_slot_for(slot, actor=user, organization=side.organization, **params)
            assert any(item.contribution.name == name for item in items) == (user == side.doctor)
    path = url(ready.clinic, "import", patient, chart.sysid, draft.sysid)
    assert client_for(side.reception).get(path).status_code == 404
    client = client_for(side.doctor)
    assert "Dipirona" in client.get(path).content.decode()
    for _ in range(2):
        assert client.post(path, {"answer": answer.request_id, "selected": answer.items[0].key}).status_code == 302
    with ready.clinic.as_user(side.doctor) as actor:
        assert len(records.encounter(actor=actor, encounter_id=draft.sysid).sections) == 1
        assert records.allergies(actor=actor, chart_id=chart.sysid)[0].substance == "Dipirona"
        assert service.clinical_answers(actor=actor, patient_id=patient)[0].items[0].duplicate
        current = records.encounter(actor=actor, encounter_id=draft.sysid)
        records.sign_encounter(actor=actor, encounter_id=draft.sysid, expected_revision=current.header.revision)
        with pytest.raises(NotFound):
            service.import_answer(actor=actor, encounter_id=draft.sysid, request_id=answer.request_id)


def answered_chart(asked, *, draft=False):
    """The answer sent and the patient's chart opened by the doctor; with ``draft``, an open encounter of theirs."""
    ready, side = asked.ready, asked.ready.a.side
    links.answer_all(asked)
    links.post(asked.path, "submit")
    records = RecordsService()
    with ready.clinic.as_user(side.admin) as actor:
        records.setup(actor=actor, mode="per_professional", idempotency_key="archive")
    with ready.clinic.as_user(side.doctor) as actor:
        chart = records.open_chart(actor=actor, patient_id=asked.patient.sysid)
        if draft:
            records.start_encounter(actor=actor, chart_id=chart.sysid, idempotency_key="draft")
    return chart


def test_the_patient_tab_reads_one_answer_and_takes_it_to_the_open_encounter(asked):
    ready, side = asked.ready, asked.ready.a.side
    chart = answered_chart(asked)
    service, patient = IntakeService(), asked.patient.sysid
    page = url(ready.clinic, "clinical", patient)
    client = client_for(side.doctor)
    html = client.get(page).content.decode()
    # Without an open encounter there is nowhere to take the answer: the page says where to start one.
    assert "Você fuma?" in html and "Levar ao atendimento" not in html
    assert reverse("med_records:encounter_new", args=(ready.clinic.org_a.pk, chart.sysid)) in html
    with ready.clinic.as_user(side.doctor) as actor:
        draft = RecordsService().start_encounter(actor=actor, chart_id=chart.sysid, idempotency_key="draft").header
        answers = service.patient_answers(actor=actor, patient_id=patient)
        assert answers.draft_id == draft.sysid and answers.writable and answers.others == ()
        titles = [section.title for section in answers.current.sections]
        assert titles[0] == "Hábitos" and answers.current.sections[0].rows[0] == ("Você fuma?", "Sim")
        assert answers.current.appointment_at == asked.booked.starts_at
    html = client.get(page).content.decode()
    target = url(ready.clinic, "import", patient, chart.sysid, draft.sysid)
    assert "Levar ao atendimento" in html and f'action="{target}"' in html
    assert client.post(target, {"answer": answers.current.request_id})["Location"].endswith(f"{draft.sysid}/edit/")
    assert "já estão no seu atendimento em aberto" in client.get(page).content.decode()
    # Who does not read the chart, and the other organization, get a missing page.
    for user in (side.reception, side.finance, ready.b.side.doctor):
        assert client_for(user).get(page).status_code == 404, user
    for user, organization in ((side.reception, side.organization), (ready.b.side.doctor, ready.b.side.organization)):
        with ready.clinic.as_user(user, organization) as actor, pytest.raises(NotFound):
            service.patient_answers(actor=actor, patient_id=patient)


def test_only_the_answer_on_the_page_is_recorded_as_read(asked):
    ready, side = asked.ready, asked.ready.a.side
    chart = answered_chart(asked)
    service, records = IntakeService(), RecordsService()
    second = ready.request(ready.book(asked.patient), key="second")
    links.answer_all(SimpleNamespace(ready=ready, path=urlsplit(second.url).path))
    links.post(urlsplit(second.url).path, "submit")

    def read(actor):
        items = records.access_log(actor=actor, chart_id=chart.sysid).items
        return [item for item in items if item.target_app == "med_intake"]

    with ready.clinic.as_user(side.doctor) as actor:
        answers = service.patient_answers(actor=actor, patient_id=asked.patient.sysid)
        assert answers.current.request_id == second.request.sysid and answers.latest_shown
        assert [row.request_id for row in answers.others] == [asked.issued.request.sysid]
        assert len(read(actor)) == 1
        earlier = service.patient_answers(
            actor=actor, patient_id=asked.patient.sysid, request_id=asked.issued.request.sysid
        )
        assert earlier.current.request_id == asked.issued.request.sysid and not earlier.latest_shown
        with pytest.raises(NotFound):
            service.patient_answers(actor=actor, patient_id=asked.patient.sysid, request_id=uuid4())
    html = client_for(side.doctor).get(url(ready.clinic, "clinical", asked.patient.sysid)).content.decode()
    assert "Respostas anteriores" in html and f"?answer={asked.issued.request.sysid}" in html


def test_an_item_enters_the_list_of_the_chart_once(asked):
    ready, side = asked.ready, asked.ready.a.side
    chart = answered_chart(asked)
    service, records, patient = IntakeService(), RecordsService(), asked.patient.sysid
    with ready.clinic.as_user(side.doctor) as actor:
        (item,) = service.patient_answers(actor=actor, patient_id=patient).current.items
        assert item.kind == "allergy" and not item.duplicate
    values = {"answer": asked.issued.request.sysid, "item": item.key}
    path = url(ready.clinic, "include", patient)
    for user in (side.reception, ready.b.side.doctor):
        assert client_for(user).post(path, values).status_code == 404
    client = client_for(side.doctor)
    for _ in range(2):
        assert client.post(path, values).status_code == 302
    with ready.clinic.as_user(side.doctor) as actor:
        (allergy,) = records.allergies(actor=actor, chart_id=chart.sysid)
        assert allergy.substance == "Dipirona"
        with pytest.raises(InvalidInput):
            service.include_item(actor=actor, patient_id=patient, request_id=values["answer"], key="q99-0")
        with pytest.raises(NotFound):
            service.include_item(actor=actor, patient_id=uuid4(), request_id=values["answer"], key=item.key)
    html = client.get(url(ready.clinic, "clinical", patient)).content.decode()
    assert "Já consta" in html and ">Incluir<" not in html


def test_the_turn_says_the_answers_came_only_to_who_reads_the_chart(asked):
    ready, side = asked.ready, asked.ready.a.side
    subject = {"appointment_id": asked.booked.sysid, "patient_id": asked.patient.sysid}

    def shown(user, organization):
        found = resolve_slot_for("med_scheduling.turn_highlights", actor=user, organization=organization, **subject)
        return [item for item in found if item.contribution.owner_app == "med_intake"]

    assert shown(side.doctor, side.organization) == []
    answered_chart(asked)
    (item,) = shown(side.doctor, side.organization)
    with ready.clinic.as_user(side.doctor) as actor:
        highlight = integration.turn_answered(request=None, actor=actor, **subject)
    assert highlight.value.startswith("respondida em ") and highlight.href_name == "med_intake:clinical"
    assert "Dipirona" not in str(highlight) and item.contribution.order == 30
    assert shown(side.reception, side.organization) == []
    assert shown(ready.b.side.doctor, ready.b.side.organization) == []


def test_registration(ready):
    service = IntakeService()
    side = ready.a.side
    with ready.clinic.as_user(side.admin) as actor:
        form = service.create_form(actor=actor, name="Cadastro", idempotency_key="reg")
        for block in ("contact", "coverage"):
            form = service.add_block(actor=actor, form_id=form.sysid, block=block, expected_revision=form.revision)
        service.publish_form(actor=actor, form_id=form.sysid, expected_revision=form.revision)
        detail = service.form(actor=actor, form_id=form.sysid)
    patient = ready.patient()
    booked = ready.book(patient)
    with ready.clinic.as_user(side.reception) as actor:
        issued = service.request_form(
            actor=actor, appointment_id=booked.sysid, form_id=form.sysid, idempotency_key="reg"
        )
    path = urlsplit(issued.url).path
    values = {
        "patient.phone": "11991234567",
        "patient.city": "Santos",
        "coverage.insurer_name": "Plano A",
        "coverage.card_number": "123",
    }
    for section in detail.sections:
        assert (
            links.post(
                path,
                "section",
                section=section.key,
                **{q.key: values.get(q.destination, "") for q in section.questions},
            ).status_code
            == 200
        )
    assert "Respostas enviadas" in links.post(path, "submit").content.decode()
    pk = issued.request.sysid
    with ready.clinic.as_user(ready.b.side.reception, ready.b.side.organization) as actor, pytest.raises(NotFound):
        service.registration(actor=actor, request_id=pk)
    with ready.clinic.as_user(side.reception) as actor:
        (waiting,) = service.pending(actor=actor)
        assert (waiting.patient_code, waiting.appointment_at) == (patient.code, booked.starts_at)
        review = service.registration(actor=actor, request_id=pk)
        with pytest.raises(Conflict):
            service.review_registration(
                actor=actor, request_id=pk, expected_revision=review.revision + 1, coverage_token="", selected=()
            )

    with ready.clinic.as_user(side.admin) as actor:
        patients = PatientService()
        restricted = patients.restrict_processing(
            actor=actor, patient_id=patient.sysid, restricted=True, expected_revision=review.revision
        )
        with pytest.raises(Conflict) as err:
            service.registration(actor=actor, request_id=pk)
        assert err.value.code == "processing_restricted"
        patients.restrict_processing(
            actor=actor, patient_id=patient.sysid, restricted=False, expected_revision=restricted.revision
        )
        with pytest.raises(Conflict) as err:
            service.review_registration(
                actor=actor,
                request_id=pk,
                expected_revision=review.revision,
                coverage_token="",
                selected=("patient.phone",),
            )
        assert err.value.code == "stale_revision"
        review = service.registration(actor=actor, request_id=pk)

    def notice():
        return any(
            item.contribution.name == "med_intake.review"
            for item in resolve_slot_for(
                "med_patients.notices", actor=side.reception, organization=side.organization, patient_id=patient.sysid
            )
        )

    assert notice()
    client = client_for(side.reception)
    path = url(ready.clinic, "registration", pk)
    html = client.get(path).content.decode()
    assert "Santos" in html and html.count(" checked") == 4 and patient.code in html  # Only what changed, checked.
    html = client.get(url(ready.clinic, "pending")).content.decode()
    assert patient.display_name in html and patient.code in html and "1 cadastro a revisar." in html
    assert client_for(side.finance).get(url(ready.clinic, "pending")).status_code == 404
    stale = client.post(path, {"expected_revision": review.revision + 1, "op": "dismiss"}, follow=True)
    assert "O cadastro mudou desde que a página abriu" in stale.content.decode() and notice()
    assert (
        client.post(
            path,
            {
                "expected_revision": review.revision,
                "op": "apply",
                "selected": ["patient.phone", "coverage.insurer_name", "coverage.card_number"],
            },
        ).status_code
        == 302
    )
    assert not notice()
    with ready.clinic.as_user(side.reception) as actor:
        assert not service.pending(actor=actor)
        patient = PatientService().get(actor=actor, patient_id=patient.sysid)
        assert patient.phone and not patient.city
        assert PatientService().coverages(actor=actor, patient_id=patient.sysid)[0].card_number == "123"


def test_the_queue_starts_with_the_nearest_appointment(ready):
    """The queue reads the names in one batch, and an answered request follows its rescheduled appointment."""
    service, side = IntakeService(), ready.a.side
    with ready.clinic.as_user(side.admin) as actor:
        form = service.create_form(actor=actor, name="Contato", idempotency_key="contact")
        form = service.add_block(actor=actor, form_id=form.sysid, block="contact", expected_revision=form.revision)
        service.publish_form(actor=actor, form_id=form.sysid, expected_revision=form.revision)
        section = service.form(actor=actor, form_id=form.sysid).sections[0]
    monday = scenario.next_monday()
    booked = [
        ready.book(ready.patient(full_name=name), day=monday + timedelta(days=days))
        for name, days in (("Paciente Depois", 7), ("Paciente Antes", 0))
    ]
    for number, appointment in enumerate(booked):
        with ready.clinic.as_user(side.reception) as actor:
            issued = service.request_form(
                actor=actor, appointment_id=appointment.sysid, form_id=form.sysid, idempotency_key=f"q{number}"
            )
        path = urlsplit(issued.url).path
        values = {question.key: "" for question in section.questions}
        phone = next(question.key for question in section.questions if question.destination == "patient.phone")
        assert links.post(path, "section", section=section.key, **{**values, phone: "11991234567"}).status_code == 200
        assert links.post(path, "submit").status_code == 200

    def order():
        with ready.clinic.as_user(side.reception) as actor:
            return [row.patient_name for row in service.pending(actor=actor)]

    assert order() == ["Paciente Antes", "Paciente Depois"]
    with ready.clinic.as_user(side.reception) as actor:
        SchedulingService().reschedule(
            actor=actor,
            appointment_id=booked[1].sysid,
            starts_at=booked[1].starts_at + timedelta(days=14),
            expected_revision=booked[1].revision,
            idempotency_key="later",
        )
    run_pending_jobs()
    assert order() == ["Paciente Depois", "Paciente Antes"]
    with ready.clinic.as_user(ready.b.side.reception, ready.b.side.organization) as actor:
        assert service.pending(actor=actor) == ()
