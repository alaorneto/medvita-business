from urllib.parse import urlsplit

import pytest

from applications.med_patients.service_api import PatientService
from applications.med_records.service_api import RecordsService
from skeleton.service_api import Conflict, NotFound
from skeleton.testing.slots import resolve_slot_for

from ..service_api import IntakeService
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
        assert service.pending(actor=actor)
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
    assert "Santos" in client.get(path).content.decode()
    assert patient.display_name in client.get(url(ready.clinic, "pending")).content.decode()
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
