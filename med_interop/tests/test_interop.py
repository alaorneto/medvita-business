"""The dose, its send to the RNDS (a double) and who reaches it: issue #40."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.utils import timezone

from applications.med_patients.service_api import PatientService
from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound, Unavailable
from skeleton.testing.jobs import run_pending_jobs

from .. import backends, codes
from ..fhir import ria
from ..models import VaccineRecord
from ..service_api import InteropService
from . import scenario as setup

scenario = setup.scenario


def _ready(scenario):
    scenario.configure()
    return scenario.patient()


def test_a_dose_is_sent_once_even_when_the_job_runs_twice(scenario):
    patient = _ready(scenario)
    found = scenario.dose(patient)
    assert found.status == "sending"
    run_pending_jobs()
    record = scenario.get(found.sysid)
    assert record.status == "sent"
    assert record.rnds_id == "rnds-1"
    assert record.sent_at is not None
    assert len(scenario.rnds.sent) == 1

    from .. import jobs

    with scenario.clinic.as_system(scenario.side.organization):
        jobs.send_job(record_id=found.sysid)
    assert len(scenario.rnds.sent) == 1

    bundle = scenario.rnds.sent[0]
    assert bundle["identifier"]["value"] == str(found.sysid)
    assert bundle["identifier"]["system"].endswith(f"BRRNDS-{setup.REQUESTER}")
    composition, immunization = (entry["resource"] for entry in bundle["entry"])
    assert composition["subject"]["identifier"]["value"] == setup.PATIENT_CPF
    assert composition["author"][0]["identifier"]["value"] == setup.CNES
    assert immunization["performer"][0]["actor"]["reference"] == f"Practitioner/{setup.ANA_CNS}"
    assert immunization["vaccineCode"]["coding"][0]["code"] == "9"
    assert scenario.rnds.headers[0][1] == setup.ANA_CNS


def test_the_sent_dose_is_sealed(scenario):
    patient = _ready(scenario)
    found = scenario.dose(patient)
    with scenario.clinic.as_system(scenario.side.organization):
        row = VaccineRecord.objects.get(pk=found.sysid)
        assert row.sealed_at is not None
        row.lot = "OUTRO"
        with pytest.raises(Exception):  # noqa: B017 - the core's seal refuses the change
            row.save(update_fields={"lot"})


def test_the_patient_cns_goes_when_there_is_no_cpf(scenario):
    scenario.configure()
    patient = scenario.patient(cpf="", cns=setup.PATIENT_CNS)
    scenario.dose(patient)
    composition = scenario.rnds.sent[0]["entry"][0]["resource"]
    assert composition["subject"]["identifier"]["value"] == setup.PATIENT_CNS


def test_a_refusal_keeps_the_code_and_is_not_retried(scenario):
    patient = _ready(scenario)
    scenario.rnds.answers = [backends.Answer(backends.REFUSED, code="EHR-ERR924")]
    found = scenario.dose(patient)
    record = scenario.get(found.sysid)
    assert record.status == "refused"
    assert record.code == "EHR-ERR924"
    scenario.retry_later()
    assert len(scenario.rnds.sent) == 1


def test_a_network_failure_or_a_5xx_is_retried(scenario):
    """The HTTP client raises ``Unavailable`` for both (``test_rnds.py``); the core runs the job again."""
    patient = _ready(scenario)
    scenario.rnds.answers = [Unavailable()]
    found = scenario.dose(patient)
    assert scenario.get(found.sysid).status == "sending"
    scenario.retry_later()
    record = scenario.get(found.sysid)
    assert record.status == "sent"
    assert len(scenario.rnds.sent) == 2


def test_an_expired_token_is_asked_again_and_the_send_succeeds(scenario):
    patient = _ready(scenario)
    scenario.rnds.answers = [backends.Answer(backends.UNAUTHORIZED, code="EHR-ERR882")]
    found = scenario.dose(patient)
    record = scenario.get(found.sysid)
    assert record.status == "sent"
    assert len(scenario.rnds.tokens) == 2
    assert scenario.rnds.headers[1][0] == scenario.rnds.tokens[1]


def test_a_document_the_rnds_already_has_counts_as_sent(scenario):
    patient = _ready(scenario)
    scenario.rnds.answers = [backends.Answer(backends.DUPLICATE, code=backends.DUPLICATE_CODE)]
    found = scenario.dose(patient)
    record = scenario.get(found.sysid)
    assert record.status == "sent"
    assert record.rnds_id == ""
    assert record.code == "EHR-ERR866"


def test_without_the_professional_cns_the_dose_waits_and_says_why(scenario, clinic):
    scenario.configure()
    from applications.med_scheduling.service_api import SchedulingService

    with clinic.as_user(clinic.a.admin) as admin:
        nurse = SchedulingService().register_professional(
            actor=admin,
            display_name="Enf. Bia",
            council="coren",
            council_number="99",
            council_state="SP",
            idempotency_key="nurse",
        )
    patient = scenario.patient()
    found = scenario.dose(patient, professional_id=nurse.sysid)
    assert found.status == "pending"
    assert found.missing == ("professional_cns",)
    assert scenario.rnds.sent == []


def test_without_the_patient_cpf_or_cns_the_dose_waits_and_is_sent_once_it_has_one(scenario, clinic):
    scenario.configure()
    patient = scenario.patient(cpf="")
    found = scenario.dose(patient)
    assert found.status == "pending"
    assert found.missing == ("patient_document",)
    assert scenario.rnds.sent == []

    with clinic.as_user(clinic.a.reception) as actor:
        current = PatientService().get(actor=actor, patient_id=patient.sysid)
        PatientService().update(
            actor=actor,
            patient_id=patient.sysid,
            changes=(("cpf", setup.PATIENT_CPF),),
            expected_revision=current.revision,
        )
    sent = scenario.send(found)
    assert sent.status == "sending"
    assert scenario.get(found.sysid).status == "sent"


def test_without_settings_the_dose_waits(scenario):
    patient = scenario.patient()
    found = scenario.dose(patient)
    assert found.status == "pending"
    assert found.missing == ("settings", "certificate")


def test_a_correction_replaces_the_sent_dose(scenario):
    patient = _ready(scenario)
    original = scenario.get(scenario.dose(patient).sysid)
    correction = scenario.correct(original)
    assert correction.replaces_id == original.sysid
    bundle = scenario.rnds.sent[1]
    composition = bundle["entry"][0]["resource"]
    assert composition["relatesTo"] == [
        {"code": "replaces", "targetReference": {"reference": f"Composition/{original.rnds_id}"}}
    ]
    assert bundle["identifier"]["value"] == scenario.rnds.sent[0]["identifier"]["value"]
    assert bundle["entry"][1]["resource"]["lotNumber"] == "LOTE456"
    assert scenario.get(correction.sysid).status == "sent"
    replaced = scenario.get(original.sysid)
    assert replaced.status == "replaced"
    assert replaced.replaced_by_id == correction.sysid


def test_a_correction_waits_for_the_one_on_its_way(scenario):
    patient = _ready(scenario)
    original = scenario.get(scenario.dose(patient).sysid)
    scenario.correct(original, run=False)
    with pytest.raises(Conflict) as error:
        scenario.correct(original, run=False)
    assert error.value.code == "correction_pending"


def test_only_a_sent_dose_is_corrected(scenario):
    patient = scenario.patient()
    found = scenario.dose(patient)
    with pytest.raises(Conflict) as error:
        scenario.correct(found, run=False)
    assert error.value.code == "not_sent"


def test_application_in_the_future_and_wrong_codes_are_refused(scenario):
    patient = scenario.patient()
    with pytest.raises(InvalidInput) as error:
        scenario.dose(patient, applied_at=timezone.now() + timedelta(hours=1), route="1", run=False)
    assert set(error.value.errors) == {"applied_at", "route"}


def test_the_bcg_asks_for_the_leprosy_contact(scenario):
    patient = _ready(scenario)
    with scenario.clinic.as_user(scenario.side.doctor) as doctor:
        bcg = InteropService().add_vaccine(
            actor=doctor, name="BCG", immunobiological_code=codes.BCG, manufacturer_code="3", idempotency_key="bcg"
        )
    with pytest.raises(InvalidInput) as error:
        scenario.dose(patient, vaccine_id=bcg.sysid, run=False)
    assert set(error.value.errors) == {"leprosy_contact"}
    scenario.dose(patient, vaccine_id=bcg.sysid, leprosy_contact=True)
    immunization = scenario.rnds.sent[0]["entry"][1]["resource"]
    assert {"url": ria.LEPROSY_EXTENSION, "valueBoolean": True} in immunization["extension"]


def test_the_same_key_registers_one_dose(scenario):
    patient = _ready(scenario)
    first = scenario.dose(patient, idempotency_key="same", run=False)
    second = scenario.dose(patient, idempotency_key="same")
    assert first.sysid == second.sysid
    assert len(scenario.rnds.sent) == 1


def test_the_production_needs_the_uf_that_chooses_its_host(scenario):
    with pytest.raises(InvalidInput) as error:
        scenario.configure(environment="production", uf="", certificate=False)
    assert set(error.value.errors) == {"uf"}
    assert scenario.configure(environment="production", uf="BA", certificate=False).environment == "production"


def test_the_settings_are_for_the_administration(scenario):
    with scenario.clinic.as_user(scenario.side.doctor) as doctor:
        with pytest.raises(Forbidden):
            InteropService().configure(
                actor=doctor, cnes=setup.CNES, requester_id=setup.REQUESTER, environment="homologation"
            )
    with pytest.raises(InvalidInput) as error:
        scenario.configure(cnes="123", certificate=False)
    assert set(error.value.errors) == {"cnes"}


def test_reception_neither_sees_nor_registers(scenario):
    patient = _ready(scenario)
    found = scenario.dose(patient)
    with scenario.clinic.as_user(scenario.side.reception) as reception:
        service = InteropService()
        with pytest.raises(NotFound):
            service.patient_records(actor=reception, patient_id=patient.sysid)
        with pytest.raises(NotFound):
            service.record(actor=reception, record_id=found.sysid)
    with pytest.raises((NotFound, Forbidden)):
        scenario.dose(patient, user=scenario.side.reception, run=False)


def test_another_organization_neither_sees_nor_registers(scenario, clinic):
    patient = _ready(scenario)
    found = scenario.dose(patient)
    setup.prepare(clinic, clinic.b)
    with clinic.as_user(clinic.b.doctor, clinic.b.organization) as doctor:
        service = InteropService()
        with pytest.raises(NotFound):
            service.record(actor=doctor, record_id=found.sysid)
        assert service.patient_records(actor=doctor, patient_id=patient.sysid) == ()
        with pytest.raises(NotFound):
            service.register_dose(
                actor=doctor,
                patient_id=patient.sysid,
                professional_id=scenario.professional.sysid,
                vaccine_id=scenario.vaccine.sysid,
                lot="L1",
                applied_at=timezone.now(),
                dose="1",
                route="10890",
                site="2",
                idempotency_key="b",
            )


def test_each_dose_shown_goes_to_the_chart_trail(scenario):
    from applications.med_records.service_api import RecordsService
    from skeleton.service_api.access import AccessService

    patient = _ready(scenario)
    found = scenario.dose(patient)
    with scenario.clinic.as_user(scenario.side.doctor) as doctor:
        InteropService().patient_records(actor=doctor, patient_id=patient.sysid)
    with scenario.clinic.as_user(scenario.side.admin) as admin:
        # The administrator grants herself the reading of the clinic archive, which opens her its trail.
        for archive in RecordsService().managed_archives(actor=admin):
            AccessService().grant_record_access(
                actor=admin,
                table_key="med_records.archive",
                record_id=archive.sysid,
                action="read",
                membership_user_id=admin.pk,
            )
    with scenario.clinic.as_user(scenario.side.admin) as admin:
        trail = RecordsService().access_log(actor=admin, chart_id=found.chart_id).items
    assert any(entry.target_app == "med_interop" and entry.actor_id == scenario.side.doctor.pk for entry in trail)
