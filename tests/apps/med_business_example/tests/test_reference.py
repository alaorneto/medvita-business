"""The reference app registers and reads a patient through Medvita Core's service, inside its organization."""

import pytest

from applications.med_patients.service_api import PatientService
from skeleton.service_api import NotFound

from ..service_api import ReferenceService


@pytest.fixture
def ready(clinic):
    clinic.activate("med_business_example")
    for side in (clinic.a, clinic.b):
        with clinic.as_user(side.admin, side.organization) as admin:
            PatientService().setup(
                actor=admin,
                name="Pacientes",
                writer_group_ids=(side.groups["reception"],),
                idempotency_key="registry",
            )
    return clinic


def test_registers_a_patient_through_the_core_service(ready):
    clinic = ready
    with clinic.as_user(clinic.a.reception) as actor:
        created = ReferenceService().register_patient(actor=actor, full_name="Maria da Silva", idempotency_key="one")
        again = ReferenceService().register_patient(actor=actor, full_name="Maria da Silva", idempotency_key="one")
        read = ReferenceService().patient(actor=actor, patient_id=created.sysid)
        core = PatientService().get(actor=actor, patient_id=created.sysid)
    assert again.sysid == created.sysid
    assert read.full_name == "Maria da Silva" == core.full_name


def test_a_patient_of_another_organization_is_not_found(ready):
    clinic = ready
    with clinic.as_user(clinic.a.reception) as actor:
        created = ReferenceService().register_patient(actor=actor, full_name="Paciente de A", idempotency_key="a")
    with clinic.as_user(clinic.b.reception, clinic.org_b) as actor, pytest.raises(NotFound):
        ReferenceService().patient(actor=actor, patient_id=created.sysid)
