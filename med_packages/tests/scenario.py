"""A clinic that sells packages, plans and quotes, made through the public services of Medvita Core and of this app.

Organization A gets the practice with Dra. Ana's schedule and two kinds of visit, the finance with
its default desk and price list, a patient, and the book of the packages of the reception and the
finance. The visits are completed at the reception and reach this app by the schedule's event.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any
from unittest import mock
from zoneinfo import ZoneInfo

import pytest

from applications.med_finance.service_api import FinanceService
from applications.med_patients.service_api import PatientInput, PatientService
from applications.med_scheduling.service_api import AvailabilityRuleInput, SchedulingService
from skeleton.testing.jobs import run_pending_jobs

from ..service_api import PackagesService, ProductInput

SP = ZoneInfo("America/Sao_Paulo")


def next_monday() -> date:
    day = date.today() + timedelta(days=7)
    return day + timedelta(days=(7 - day.weekday()) % 7)


@dataclass
class Scenario:
    clinic: Any
    kinds: dict[str, Any]
    schedule: Any
    patient: Any
    hour: int = 8
    keys: int = 0

    @property
    def side(self) -> Any:
        return self.clinic.a

    def key(self, prefix: str) -> str:
        self.keys += 1
        return f"{prefix}-{self.keys}"

    def as_reception(self) -> Any:
        return self.clinic.as_user(self.side.reception)

    def product(self, **values: Any) -> Any:
        data = {"kind": "package", "name": "Fisioterapia 10 sessões", "amount": 120_000, "sessions": 10} | values
        with self.as_reception() as actor:
            return PackagesService().add_product(
                actor=actor, data=ProductInput(**data), idempotency_key=self.key("product")
            )

    def sell(self, product: Any) -> Any:
        with self.as_reception() as actor:
            return PackagesService().sell_package(
                actor=actor, patient_id=self.patient.sysid, product_id=product.sysid, idempotency_key=self.key("sell")
            )

    def packages(self) -> Any:
        with self.as_reception() as actor:
            return PackagesService().packages(actor=actor, patient_id=self.patient.sysid)

    def visit(self, kind: str = "physio", *, day: date | None = None) -> Any:
        """A visit of ``kind`` booked, checked in and completed; the schedule's event is delivered."""
        scheduling = SchedulingService()
        day = day or next_monday()
        starts = datetime(day.year, day.month, day.day, self.hour, 0, tzinfo=SP)
        self.hour += 1
        with self.as_reception() as actor:
            booked = scheduling.book(
                actor=actor,
                schedule_id=self.schedule.sysid,
                patient_id=self.patient.sysid,
                appointment_type_id=self.kinds[kind].sysid,
                starts_at=starts,
                idempotency_key=f"book-{starts.isoformat()}",
            )
            with mock.patch("django.utils.timezone.now", return_value=starts - timedelta(minutes=5)):
                arrived = scheduling.check_in(
                    actor=actor, appointment_id=booked.sysid, expected_revision=booked.revision
                )
            with mock.patch("django.utils.timezone.now", return_value=starts + timedelta(minutes=30)):
                done = scheduling.complete(actor=actor, appointment_id=booked.sysid, expected_revision=arrived.revision)
        with mock.patch("django.utils.timezone.now", return_value=starts + timedelta(hours=1)):
            run_pending_jobs()
        return done

    def charges(self, origin_key_prefix: str = "") -> list[Any]:
        with self.clinic.as_user(self.side.finance) as actor:
            rows = FinanceService().charges(actor=actor, page_size=100).items
        return [
            item for item in rows if item.origin_app == "med_packages" and item.origin_key.startswith(origin_key_prefix)
        ]

    def today(self) -> date:
        return datetime.now(SP).date()


def build(clinic: Any) -> Scenario:
    """Organization A ready to sell, with the app active and its book."""
    side = clinic.a
    groups = side.groups
    clinic.activate("med_packages")
    scheduling = SchedulingService()
    finance = FinanceService()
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
        finance.setup(
            actor=admin,
            writer_group_ids=(groups["reception"], groups["finance"]),
            price_manager_group_ids=(groups["finance"],),
            idempotency_key="finance",
        )
        professional = scheduling.register_professional(
            actor=admin,
            display_name="Dra. Ana",
            council_number="123456",
            council_state="SP",
            membership_user_id=side.doctor.pk,
            idempotency_key="doctor",
        )
        kinds = {
            code: scheduling.add_appointment_type(
                actor=admin, code=code, name=name, billing_code=code.upper(), idempotency_key=f"kind-{code}"
            )
            for code, name in (("physio", "Fisioterapia"), ("cons", "Consulta"))
        }
        schedule = scheduling.create_schedule(
            actor=admin,
            name="Agenda da Dra. Ana",
            professional_id=professional.sysid,
            writer_group_ids=(groups["reception"],),
            reader_group_ids=(groups["physicians"], groups["professionals"]),
            idempotency_key="schedule",
        )
        PackagesService().setup(
            actor=admin,
            writer_group_ids=(groups["reception"], groups["finance"]),
            idempotency_key="book",
        )
    with clinic.as_user(side.reception) as actor:
        scheduling.set_availability(
            actor=actor,
            schedule_id=schedule.sysid,
            rules=(AvailabilityRuleInput(0, 8 * 60, 18 * 60, date(2026, 1, 1)),),
            expected_revision=schedule.revision,
        )
        patient = PatientService().create(actor=actor, data=PatientInput(full_name="Maria Paciente", cpf="11144477735"))
    with clinic.as_user(side.finance) as actor:
        for code, description, amount in (
            ("10101012", "Consulta", 30_000),
            ("20103018", "Sessão de fisioterapia", 15_000),
        ):
            finance.add_price_item(
                actor=actor, code=code, description=description, amount=amount, idempotency_key=f"price-{code}"
            )
    return Scenario(clinic, kinds, schedule, patient)


@pytest.fixture
def scenario(clinic):
    return build(clinic)
