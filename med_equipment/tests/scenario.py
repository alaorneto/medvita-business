"""A clinic with its equipment, made through the public services of Medvita Core and of this app.

Organization A gets the practice with Dra. Ana's schedule, a resource of kind "equipment" for the
ultrasound, the finance with a supplier, and the equipment book: the reception registers and
changes, the professionals only read. The schedule's resource is followed by this app's job.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from applications.med_finance.service_api import FinanceService
from applications.med_patients.service_api import PatientInput, PatientService
from applications.med_scheduling.service_api import AvailabilityRuleInput, SchedulingService
from skeleton.testing.jobs import run_pending_jobs

from ..service_api import EquipmentInput, EquipmentService, PlanInput

SP = ZoneInfo("America/Sao_Paulo")


def today() -> date:
    """The clinic's day: the server's, in UTC, is already the next one in the clinic's evening."""
    return datetime.now(SP).date()


def next_monday() -> date:
    day = today() + timedelta(days=7)
    return day + timedelta(days=(7 - day.weekday()) % 7)


@dataclass
class Scenario:
    clinic: Any
    kind: Any
    schedule: Any
    room: Any
    supplier: Any
    professional: Any
    hour: int = 8

    @property
    def side(self) -> Any:
        return self.clinic.a

    def register(self, user: Any | None = None, key: str = "eq", **values: Any) -> Any:
        data = {"name": "Ultrassom", "kind": "Ultrassom"} | values
        with self.clinic.as_user(user or self.side.reception) as actor:
            return EquipmentService().register(actor=actor, data=EquipmentInput(**data), idempotency_key=key)

    def plan(self, equipment: Any, **values: Any) -> Any:
        data = {"kind": "preventive", "interval": 6, "unit": "months", "starts_on": date(2026, 1, 10)} | values
        with self.clinic.as_user(self.side.reception) as actor:
            return EquipmentService().add_plan(
                actor=actor, equipment_id=equipment.sysid, data=PlanInput(**data), idempotency_key=f"plan-{data}"
            )

    def detail(self, equipment: Any, user: Any | None = None) -> Any:
        with self.clinic.as_user(user or self.side.reception) as actor:
            return EquipmentService().detail(actor=actor, equipment_id=equipment.sysid)

    def open(self, equipment: Any, key: str = "order", **values: Any) -> Any:
        arguments = {"kind": "corrective", "problem": "Não liga"} | values
        with self.clinic.as_user(self.side.reception) as actor:
            found = EquipmentService().open_order(
                actor=actor, equipment_id=equipment.sysid, idempotency_key=key, **arguments
            )
        run_pending_jobs()
        return found

    def close(self, order: Any, **values: Any) -> Any:
        arguments = {"performed_on": today(), "result": "approved"} | values
        with self.clinic.as_user(self.side.reception) as actor:
            current = EquipmentService().order(actor=actor, order_id=order.sysid)
            found = EquipmentService().close_order(
                actor=actor, order_id=order.sysid, expected_revision=current.revision, **arguments
            )
        run_pending_jobs()
        return found

    def attach(self, target: str, record_id: Any) -> Any:
        import io

        with self.clinic.as_user(self.side.reception) as actor:
            return EquipmentService().attach(
                actor=actor,
                target=target,
                record_id=record_id,
                extension="pdf",
                stream=io.BytesIO(b"%PDF-1.4\n%%EOF\n"),
            )

    def patient(self) -> Any:
        with self.clinic.as_user(self.side.reception) as actor:
            return PatientService().create(
                actor=actor, data=PatientInput(full_name="Maria Paciente", cpf="11144477735")
            )

    def book(self, patient: Any) -> Any:
        """A consultation next Monday with the ultrasound's resource."""
        day = next_monday()
        starts = datetime(day.year, day.month, day.day, self.hour, 0, tzinfo=SP)
        self.hour += 1
        with self.clinic.as_user(self.side.reception) as actor:
            return SchedulingService().book(
                actor=actor,
                schedule_id=self.schedule.sysid,
                patient_id=patient.sysid,
                appointment_type_id=self.kind.sysid,
                starts_at=starts,
                room_id=self.room.sysid,
                idempotency_key=f"book-{starts.isoformat()}",
            )

    def bills(self) -> Any:
        with self.clinic.as_user(self.side.finance) as actor:
            return FinanceService().bills(actor=actor)


def build(clinic: Any) -> Scenario:
    """Organization A ready to register its equipment, with the app active and its book."""
    side = clinic.a
    groups = side.groups
    clinic.activate("med_equipment")
    scheduling = SchedulingService()
    with clinic.as_user(side.admin) as admin:
        PatientService().setup(
            actor=admin,
            name="Pacientes",
            writer_group_ids=(groups["reception"], groups["professionals"]),
            reader_group_ids=(groups["finance"],),
            idempotency_key="patients",
        )
        scheduling.setup(
            actor=admin,
            practice_name="Consultório Central",
            reader_group_ids=tuple(groups.values()),
            manager_group_ids=(groups["reception"],),
            idempotency_key="practice",
        )
        FinanceService().setup(
            actor=admin,
            writer_group_ids=(groups["reception"], groups["finance"]),
            price_manager_group_ids=(groups["finance"],),
            idempotency_key="finance",
        )
        FinanceService().setup_payables(
            actor=admin,
            writer_group_ids=(groups["reception"], groups["finance"]),
            idempotency_key="payables",
        )
        professional = scheduling.register_professional(
            actor=admin,
            display_name="Dra. Ana",
            council_number="123456",
            council_state="SP",
            membership_user_id=side.doctor.pk,
            idempotency_key="doctor",
        )
        kind = scheduling.add_appointment_type(
            actor=admin, code="usg", name="Ultrassonografia", billing_code="U1", idempotency_key="kind"
        )
        schedule = scheduling.create_schedule(
            actor=admin,
            name="Agenda da Dra. Ana",
            professional_id=professional.sysid,
            writer_group_ids=(groups["reception"],),
            reader_group_ids=(groups["physicians"], groups["professionals"]),
            writer_user_ids=(side.doctor.pk,),
            idempotency_key="schedule",
        )
        EquipmentService().setup(
            actor=admin,
            writer_group_ids=(groups["reception"],),
            reader_group_ids=(groups["professionals"], groups["physicians"]),
            idempotency_key="book",
        )
    with clinic.as_user(side.reception) as actor:
        room = scheduling.add_room(actor=actor, name="Ultrassom 1", kind="equipment", idempotency_key="room")
        scheduling.set_availability(
            actor=actor,
            schedule_id=schedule.sysid,
            rules=(AvailabilityRuleInput(0, 8 * 60, 12 * 60, date(2026, 1, 1)),),
            expected_revision=schedule.revision,
        )
        supplier = FinanceService().add_supplier(
            actor=actor, name="Manutenção Técnica Ltda", document="11222333000181", idempotency_key="supplier"
        )
    return Scenario(clinic, kind, schedule, room, supplier, professional)


@pytest.fixture
def scenario(clinic):
    return build(clinic)
