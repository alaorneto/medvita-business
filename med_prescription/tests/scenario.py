"""The scenario of the prescription tests: one clinic with the registry, the records and the pad.

A test module takes the fixtures by name (``ready = scenario.ready``): the app's tests are imported
as ``applications.med_prescription.tests``, which a ``conftest.py`` here would not be. Everything
outside the app goes through the Medvita Core's services. Issuing needs the doctor's professional record of the scheduling app,
which this app does not depend on: those scenarios are in ``tests/integration/test_prescriptions.py``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pytest

from applications.med_patients.service_api import PatientInput, PatientService
from applications.med_records.service_api import RecordsService

from ..service_api import PrescriptionService


@dataclass
class Rx:
    clinic: Any
    chart_id: Any
    patient_id: Any

    @property
    def side(self) -> Any:
        return self.clinic.a

    def doctor(self):
        return self.clinic.as_user(self.side.doctor)

    def start(self, key: str = "rx") -> Any:
        with self.doctor() as doctor:
            return PrescriptionService().start_prescription(actor=doctor, chart_id=self.chart_id, idempotency_key=key)

    def fill(self, info: Any, *items: dict[str, str]) -> Any:
        with self.doctor() as doctor:
            return PrescriptionService().update_prescription(
                actor=doctor, prescription_id=info.header.sysid, items=items, expected_revision=info.revision
            )


def prepare(clinic: Any, side: Any, *, registry: bool = True, records: bool = True) -> None:
    """The registry, the shared records and the pad of ``side`` (the first two unless already made)."""
    groups = side.groups
    with clinic.as_user(side.admin, side.organization) as admin:
        if registry:
            PatientService().setup(
                actor=admin,
                name="Pacientes",
                writer_group_ids=(groups["reception"], groups["professionals"]),
                reader_group_ids=(groups["finance"],),
                idempotency_key="patients",
            )
        if records:
            RecordsService().setup(
                actor=admin, mode="shared", member_group_ids=(groups["professionals"],), idempotency_key="records"
            )
        PrescriptionService().setup(
            actor=admin,
            writer_group_ids=(groups["physicians"],),
            reader_group_ids=(groups["professionals"],),
            idempotency_key="pad",
        )


ADDRESS = {
    "postal_code": "01310-100",
    "street": "Avenida Paulista",
    "number": "1000",
    "district": "Bela Vista",
    "city": "São Paulo",
    "state": "SP",
}


def chart(clinic: Any, side: Any, name: str = "Paciente Receita", *, address: bool = True) -> tuple[Any, Any]:
    """A patient of ``side`` (with the full address the special prescription asks for) and their chart."""
    with clinic.as_user(side.reception, side.organization) as reception:
        data = PatientInput(full_name=name, **(ADDRESS if address else {}))
        patient = PatientService().create(actor=reception, data=data)
    with clinic.as_user(side.doctor, side.organization) as doctor:
        opened = RecordsService().open_chart(actor=doctor, patient_id=patient.sysid)
    return opened.sysid, patient.sysid


@pytest.fixture
def ready(clinic):
    """Organization A with the Prescription active and set up, and one patient's chart."""
    clinic.activate("med_prescription")
    prepare(clinic, clinic.a)
    chart_id, patient_id = chart(clinic, clinic.a)
    return Rx(clinic=clinic, chart_id=chart_id, patient_id=patient_id)
