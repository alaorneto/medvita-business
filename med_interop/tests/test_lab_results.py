"""Lab results received from laboratories (#42): the signed call, the matching, the queue and the confirmation."""

from __future__ import annotations

import base64
import time
from datetime import date

import pytest
from cryptography.fernet import Fernet
from django.test import Client
from django.urls import reverse

from applications.med_patients.service_api import PatientInput, PatientService
from applications.med_records.service_api import RecordsService
from skeleton.service_api import Forbidden, InvalidInput, NotFound
from skeleton.testing.jobs import run_pending_jobs

from .. import inbound
from ..models import LabOrderIndex, ReceivedResult
from ..service_api import InteropService
from . import labs
from . import scenario as setup

scenario = setup.scenario
BIRTH = date(1990, 5, 1)


def connect(scenario, settings):
    """The apps' keyring of the run and a laboratory registered by the administration (``scenario.source``)."""
    settings.APP_SECRET_ENCRYPTION_KEYS = [Fernet.generate_key().decode()]
    with scenario.clinic.as_user(scenario.side.admin) as admin:
        scenario.source = InteropService().add_lab_source(
            actor=admin, name="Laboratório Central", idempotency_key="central"
        )
    return scenario


@pytest.fixture
def ready(scenario, settings):
    return connect(scenario, settings)


def hook(scenario, organization=None):
    return f"/hooks/{(organization or scenario.clinic.org_a).pk}/med_interop/{inbound.WEBHOOK_CODE}/"


def post(scenario, found, *, secret=None, at=None, event=None, organization=None, run=True):
    raw = labs.body(found)
    source = scenario.source
    response = Client().post(
        hook(scenario, organization),
        raw,
        content_type="application/json",
        headers=labs.headers(raw, source=source.source.key, secret=secret or source.secret, event=event, at=at),
    )
    if run:
        run_pending_jobs()
    return response


def patient(scenario, *, birth=BIRTH, name="Maria Paciente", cpf=labs.CPF, side=None):
    side = side or scenario.side
    with scenario.clinic.as_user(side.reception, side.organization) as actor:
        return PatientService().create(
            actor=actor, data=PatientInput(full_name=name, cpf=cpf, birth_date=birth, sex="female")
        )


def marker(scenario, archive_id, loinc):
    with scenario.clinic.as_user(scenario.side.doctor) as doctor:
        found = RecordsService().lab_markers(actor=doctor, archive_id=archive_id, query=loinc)
    return next(item for item in found if item.loinc == loinc)


def order(scenario, someone):
    """An issued lab order of glucose for ``someone``, and the chart; the event reaches the index."""
    records = RecordsService()
    with scenario.clinic.as_user(scenario.side.doctor) as doctor:
        chart = records.open_chart(actor=doctor, patient_id=someone.sysid)
    glucose = marker(scenario, chart.archive_id, "1558-6")
    with scenario.clinic.as_user(scenario.side.doctor) as doctor:
        found = records.draft_lab_order(actor=doctor, chart_id=chart.sysid, idempotency_key=f"o-{someone.sysid}")
        found = records.add_lab_order_items(
            actor=doctor,
            order_id=found.header.sysid,
            marker_refs=(glucose.ref,),
            expected_revision=found.header.revision,
        )
        found = records.issue_lab_order(
            actor=doctor, order_id=found.header.sysid, expected_revision=found.header.revision
        )
    run_pending_jobs()
    return chart, found.header


def rows(scenario, side=None):
    side = side or scenario.side
    with scenario.clinic.as_system(side.organization):
        return list(ReceivedResult.objects.order_by("received_at", "sysid"))


def waiting(scenario, user):
    with scenario.clinic.as_user(user) as actor:
        return InteropService().received_results(actor=actor)


# ------------------------------------------------------------------------------------- the call


def test_a_signed_result_is_kept_once_and_matched_to_the_patient_and_the_order(ready):
    """Integration: valid call, repeated event, the patient by CPF and birth date, the order by its code."""
    maria = patient(ready)
    chart, issued = order(ready, maria)
    found = labs.bundle(order=issued.code)
    first = post(ready, found, event="evt-1")
    assert first.status_code == 200 and first.json() == {"received": True}
    again = post(ready, found, event="evt-1")
    assert again.status_code == 200 and again.json().get("duplicate") is True
    (row,) = rows(ready)
    assert row.status == "ready" and row.reasons == ""
    assert (row.patient_id, row.chart_id, row.order_id) == (maria.sysid, chart.sysid, issued.sysid)
    assert row.collected_on == date(2026, 12, 1) and bytes(row.pdf) == labs.PDF
    with ready.clinic.as_system(ready.side.organization):
        assert LabOrderIndex.objects.filter(code=issued.code, patient_id=maria.sysid).exists()


@pytest.mark.parametrize(
    ("change", "status"),
    [
        ({"secret": "outro-segredo"}, 401),
        ({"at": int(time.time()) - 3600}, 401),
        ({"event": "com espaço"}, 401),
    ],
)
def test_a_call_that_is_not_proven_is_refused_and_nothing_is_kept(ready, change, status):
    """Negative: invalid signature, old timestamp, malformed event id."""
    patient(ready)
    assert post(ready, labs.bundle(), **change).status_code == status
    assert rows(ready) == []


@pytest.mark.parametrize("name", ("x-medvita-signature", "x-medvita-timestamp"))
def test_a_header_outside_ascii_is_refused_as_any_other(ready, name):
    """Negative: neither the comparison of the signature nor the clock breaks with such a value."""
    patient(ready)
    raw = labs.body(labs.bundle())
    headers = labs.headers(raw, source=ready.source.source.key, secret=ready.source.secret) | {name: "\u00b2\u00e9"}
    found = {key.lower(): value for key, value in headers.items()} | {name: "\u00b2\u00e9"}
    assert Client().post(hook(ready), raw, content_type="application/json", headers=found).status_code == 401
    assert rows(ready) == []


def test_a_report_of_some_megabytes_is_received(ready):
    """The usual report with images: above the core's 256 KB, within what this webhook asks (#42)."""
    patient(ready)
    found = labs.bundle()
    report = next(
        entry["resource"] for entry in found["entry"] if entry["resource"]["resourceType"] == "DiagnosticReport"
    )
    large = labs.PDF + b"0" * (3 * 1024 * 1024)
    report["presentedForm"] = [{"contentType": "application/pdf", "data": base64.b64encode(large).decode()}]
    assert post(ready, found).status_code == 200
    (row,) = rows(ready)
    assert bytes(row.pdf) == large


def test_a_turned_off_or_rotated_source_is_refused(ready):
    patient(ready)
    old = ready.source
    with ready.clinic.as_user(ready.side.admin) as admin:
        rotated = InteropService().rotate_lab_secret(
            actor=admin, source_id=old.source.sysid, expected_revision=old.source.revision
        )
    assert rotated.secret and rotated.secret != old.secret
    assert post(ready, labs.bundle(), secret=old.secret).status_code == 401
    ready.source = rotated
    assert post(ready, labs.bundle()).status_code == 200
    with ready.clinic.as_user(ready.side.admin) as admin:
        current = InteropService().lab_sources(actor=admin)[0]
        InteropService().set_lab_source_active(
            actor=admin, source_id=current.sysid, active=False, expected_revision=current.revision
        )
    assert post(ready, labs.bundle()).status_code == 401
    assert len(rows(ready)) == 1


def test_a_bundle_that_cannot_be_read_is_refused_without_echoing_it(ready):
    found = labs.bundle()
    found["entry"] = [entry for entry in found["entry"] if entry["resource"]["resourceType"] != "Patient"]
    response = post(ready, found)
    assert response.status_code == 401
    assert labs.CPF not in response.content.decode() and "Maria" not in response.content.decode()
    assert rows(ready) == []


def test_another_organization_does_not_know_the_source(ready):
    """Negative: the same key and secret in organization B's address is refused there."""
    setup.prepare(ready.clinic, ready.clinic.b)
    ready.clinic.activate("med_interop")
    assert post(ready, labs.bundle(), organization=ready.clinic.org_b).status_code in (401, 404)
    assert rows(ready, ready.clinic.b) == []
    assert rows(ready) == []


# ----------------------------------------------------------------------------------- matching


@pytest.mark.parametrize("birth", [date(1991, 1, 1), None])
def test_a_patient_not_certain_waits_for_review(ready, birth):
    """Acceptance: the CPF with another birth date (or nobody) is not a match: nobody is chosen."""
    if birth is not None:
        patient(ready, birth=birth)
    post(ready, labs.bundle())
    (row,) = rows(ready)
    assert row.status == "review" and row.patient_id is None and row.reasons == "patient_unknown"
    assert [item.sysid for item in waiting(ready, ready.side.doctor)] == [row.pk]


def test_an_order_of_another_patient_waits_for_review_and_is_not_used(ready):
    maria = patient(ready)
    joana = patient(ready, birth=date(1985, 1, 2), name="Joana", cpf="52998224725")
    _chart, issued = order(ready, joana)
    post(ready, labs.bundle(order=issued.code))
    (row,) = rows(ready)
    assert row.status == "review" and row.reasons == "order_other_patient"
    assert row.patient_id == maria.sysid and row.order_id is None and row.chart_id is None


def test_an_unknown_order_waits_for_review(ready):
    patient(ready)
    post(ready, labs.bundle(order="X99999999"))
    (row,) = rows(ready)
    assert row.status == "review" and row.reasons == "order_unknown"


def test_an_unknown_marker_or_another_unit_is_not_chosen_for_the_person(ready):
    maria = patient(ready)
    chart, issued = order(ready, maria)
    found = labs.bundle(
        order=issued.code,
        observations=(
            labs.observation(),
            labs.observation(loinc="99999-9", value=3),
            labs.observation(loinc="718-7", value=135, unit="g/L"),
        ),
    )
    post(ready, found)
    (row,) = rows(ready)
    with ready.clinic.as_user(ready.side.doctor) as doctor:
        review = InteropService().received_result(actor=doctor, result_id=row.pk)
    glucose = marker(ready, chart.archive_id, "1558-6")
    assert [(line.marker_ref, line.problem) for line in review.lines] == [
        (glucose.ref, ""),
        ("", "unknown_marker"),
        ("", "unit_differs"),
    ]
    hemoglobin = marker(ready, chart.archive_id, "718-7")
    with ready.clinic.as_user(ready.side.doctor) as doctor, pytest.raises(InvalidInput) as error:
        InteropService().confirm_received_result(
            actor=doctor,
            result_id=row.pk,
            markers=((0, glucose.ref), (1, ""), (2, hemoglobin.ref)),
            expected_revision=row.revision,
        )
    assert "marker_2" in error.value.errors


# -------------------------------------------------------------------------------- confirmation


def test_the_doctor_confirms_and_the_core_publishes_the_results(ready):
    """Integration: as the doctor, the PDF goes to the chart and the set is confirmed; repeating changes nothing."""
    maria = patient(ready)
    chart, issued = order(ready, maria)
    post(ready, labs.bundle(order=issued.code, observations=(labs.observation(value=104),)))
    (row,) = rows(ready)
    glucose = marker(ready, chart.archive_id, "1558-6")
    service = InteropService()
    with ready.clinic.as_user(ready.side.doctor) as doctor:
        done = service.confirm_received_result(
            actor=doctor, result_id=row.pk, markers=((0, glucose.ref),), expected_revision=row.revision
        )
        assert done.status == "confirmed" and done.result_set_id is not None
        found = RecordsService().lab_result_set(actor=doctor, result_set_id=done.result_set_id)
        assert found.header.status == "confirmed" and found.header.order_id == issued.sysid
        assert found.attachment_id is not None and found.lab_name == "Laboratório Central"
        assert [(item.marker_ref, item.value, item.flag) for item in found.results] == [(glucose.ref, "104", "high")]
        with pytest.raises(Exception) as again:
            service.confirm_received_result(
                actor=doctor, result_id=row.pk, markers=((0, glucose.ref),), expected_revision=done.revision
            )
        assert getattr(again.value, "code", "") == "not_waiting"
        assert len(RecordsService().lab_results(actor=doctor, chart_id=chart.sysid)) == 1
    (row,) = rows(ready)
    assert row.cpf == "" and row.patient_name == "" and row.results == [] and bytes(row.pdf) == b""


def test_an_interrupted_confirmation_finishes_the_same_set(ready, monkeypatch):
    """Idempotency: a failure after the draft rolls back; the second try makes one confirmed set."""
    maria = patient(ready)
    chart, issued = order(ready, maria)
    post(ready, labs.bundle(order=issued.code))
    (row,) = rows(ready)
    glucose = marker(ready, chart.archive_id, "1558-6")
    calls = {"n": 0}
    original = RecordsService.confirm_lab_results

    def broken(self, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("interrupted")
        return original(self, **kwargs)

    monkeypatch.setattr(RecordsService, "confirm_lab_results", broken)
    service = InteropService()
    with ready.clinic.as_user(ready.side.doctor) as doctor:
        with pytest.raises(RuntimeError):
            service.confirm_received_result(
                actor=doctor, result_id=row.pk, markers=((0, glucose.ref),), expected_revision=row.revision
            )
    with ready.clinic.as_user(ready.side.doctor) as doctor:
        current = service.received_result(actor=doctor, result_id=row.pk).result
        done = service.confirm_received_result(
            actor=doctor, result_id=row.pk, markers=((0, glucose.ref),), expected_revision=current.revision
        )
        sets = RecordsService().lab_results(actor=doctor, chart_id=chart.sysid)
    assert done.status == "confirmed" and [item.status for item in sets] == ["confirmed"]


def test_the_reception_neither_sees_nor_confirms(ready):
    """Negative: who does not write the chart (nor the book) gets NotFound."""
    maria = patient(ready)
    _chart, issued = order(ready, maria)
    post(ready, labs.bundle(order=issued.code))
    (row,) = rows(ready)
    service = InteropService()
    with ready.clinic.as_user(ready.side.reception) as reception:
        with pytest.raises(NotFound):
            service.received_results(actor=reception)
        with pytest.raises(NotFound):
            service.confirm_received_result(actor=reception, result_id=row.pk, markers=(), expected_revision=1)
    with ready.clinic.as_user(ready.side.admin) as admin:
        assert service.received_results(actor=admin) == ()  # The book's owner reads no chart of the patient.


def test_an_unrecognized_patient_is_linked_by_a_book_writer_then_confirmed(ready):
    maria = patient(ready, birth=date(1991, 1, 1))
    post(ready, labs.bundle())
    (row,) = rows(ready)
    assert row.patient_id is None
    service = InteropService()
    with ready.clinic.as_user(ready.side.doctor) as doctor:
        linked = service.link_received_result(
            actor=doctor, result_id=row.pk, patient_id=maria.sysid, expected_revision=row.revision
        )
        assert linked.status == "ready" and linked.patient_id == maria.sysid
        review = service.received_result(actor=doctor, result_id=row.pk)
        # No chart yet: it is opened in the doctor's archive on confirm.
        assert review.chart_id is None and review.writable and review.lines[0].marker_ref
        done = service.confirm_received_result(
            actor=doctor,
            result_id=row.pk,
            markers=((0, review.lines[0].marker_ref),),
            expected_revision=linked.revision,
        )
    assert done.status == "confirmed" and done.chart_id is not None


def test_dismissing_erases_what_was_received(ready):
    patient(ready, birth=date(1991, 1, 1))
    post(ready, labs.bundle())
    (row,) = rows(ready)
    with ready.clinic.as_user(ready.side.doctor) as doctor:
        done = InteropService().dismiss_received_result(actor=doctor, result_id=row.pk, expected_revision=row.revision)
    assert done.status == "dismissed"
    (row,) = rows(ready)
    assert (row.cpf, row.patient_name, row.birth_date, row.results, bytes(row.pdf)) == ("", "", None, [], b"")
    assert row.deleted_at is None


def test_a_result_nobody_claims_expires_and_is_erased(ready):
    from datetime import timedelta
    from unittest import mock

    from django.utils import timezone

    post(ready, labs.bundle())
    later = timezone.now() + inbound.RETENTION + timedelta(days=1)
    with ready.clinic.as_system(ready.side.organization), mock.patch("django.utils.timezone.now", return_value=later):
        inbound.expire_job()
    (row,) = rows(ready)
    assert row.status == "expired" and row.cpf == "" and row.results == [] and row.deleted_at is None


# ------------------------------------------------------------------------------------- the pages


def test_the_pages_list_check_and_confirm_for_the_doctor_only(ready):
    maria = patient(ready)
    chart, issued = order(ready, maria)
    post(ready, labs.bundle(order=issued.code))
    (row,) = rows(ready)
    organization = ready.clinic.org_a.pk
    doctor = Client()
    doctor.force_login(ready.side.doctor)
    listing = doctor.get(reverse("med_interop:results", args=(organization,)))
    assert listing.status_code == 200 and "Laboratório Central" in listing.content.decode()
    page = doctor.get(reverse("med_interop:result", args=(organization, row.pk)))
    assert page.status_code == 200 and "Lançar no prontuário" in page.content.decode()
    pdf = doctor.get(reverse("med_interop:result_pdf", args=(organization, row.pk)))
    assert pdf.status_code == 200 and pdf.content == labs.PDF and "no-store" in pdf["Cache-Control"]
    reception = Client()
    reception.force_login(ready.side.reception)
    assert reception.get(reverse("med_interop:result", args=(organization, row.pk))).status_code == 404
    assert reception.get(reverse("med_interop:result_pdf", args=(organization, row.pk))).status_code == 404
    glucose = marker(ready, chart.archive_id, "1558-6")
    done = doctor.post(
        reverse("med_interop:result", args=(organization, row.pk)),
        {"expected_revision": row.revision, "marker_0": glucose.ref},
    )
    assert done.status_code == 302
    (row,) = rows(ready)
    assert row.status == "confirmed"


def test_the_labs_page_shows_the_secret_once_for_the_administration(ready):
    organization = ready.clinic.org_a.pk
    admin = Client()
    admin.force_login(ready.side.admin)
    url = reverse("med_interop:labs", args=(organization,))
    page = admin.get(url)
    assert page.status_code == 200 and ready.source.source.key in page.content.decode()
    assert ready.source.secret not in page.content.decode()
    # Two tabs of Configurações › Medvita › Prontuário, in this order, with the current one marked (#262).
    assert "Medvita · Prontuário" in page.content.decode()
    tabs = page.context["settings_current"]["tabs"]
    assert [str(tab["label"]) for tab in tabs][-2:] == ["Interoperabilidade", "Laboratórios"]
    assert [str(tab["label"]) for tab in tabs if tab["current"]] == ["Laboratórios"]
    other = admin.get(reverse("med_interop:settings", args=(organization,)))
    assert f'<a href="{url}">' in other.content.decode() and "Medvita · Prontuário" in other.content.decode()
    made = admin.post(url, {"name": "Laboratório Norte", "token": "6f1c1c1e-6a8e-4e57-9d55-8c1f1d1e1a10"})
    assert made.status_code == 200 and "não aparece de novo" in made.content.decode()
    assert "no-store" in made["Cache-Control"]
    doctor = Client()
    doctor.force_login(ready.side.doctor)
    assert doctor.get(url).status_code in (403, 404)
    with ready.clinic.as_user(ready.side.doctor) as actor, pytest.raises((Forbidden, NotFound)):
        InteropService().lab_sources(actor=actor)


def test_a_refusal_logs_only_its_code(ready):
    """Never the body, a header or the secret in the log (``-p no:logging``: a handler of our own)."""
    import logging

    records = []

    class Keep(logging.Handler):
        def emit(self, record):
            records.append(record.getMessage() + repr(record.__dict__))

    handler = Keep()
    logger = logging.getLogger()
    logger.addHandler(handler)
    previous = logger.level
    logger.setLevel(logging.DEBUG)
    try:
        post(ready, labs.bundle(cpf="111.444.777-35"), secret="outro-segredo")
        post(ready, labs.bundle(birth_date="x"))
    finally:
        logger.removeHandler(handler)
        logger.setLevel(previous)
    text = "\n".join(records)
    assert "invalid_signature" in text and "bundle_no_birth_date" in text
    for secret in (labs.CPF, "111.444.777-35", "Maria Paciente", ready.source.secret, "outro-segredo", "JVBERi"):
        assert secret not in text
