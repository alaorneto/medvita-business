"""A clinic with two professionals, the finance and the indicators, made through the public services.

Organization A gets the practice with Dra. Ana's and Dr. Bruno's schedules (Bruno's is not read by
the finance group), the finance with a desk and the indicators: the administration keeps them,
the finance group only reads them. The appointments are booked, done, missed or cancelled at the
reception and reach this app by the schedule's events.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any
from unittest import mock
from zoneinfo import ZoneInfo

import pytest

from applications.med_finance.service_api import ChargeItemInput, FinanceService
from applications.med_patients.service_api import PatientInput, PatientService
from applications.med_scheduling.service_api import AvailabilityRuleInput, SchedulingService
from skeleton.testing.jobs import run_pending_jobs

from ..service_api import InsightsService

SP = ZoneInfo("America/Sao_Paulo")


def today() -> date:
    """The clinic's day, whatever the zone of the machine."""
    return datetime.now(SP).date()


def next_monday() -> date:
    day = date.today() + timedelta(days=7)
    return day + timedelta(days=(7 - day.weekday()) % 7)


@dataclass
class Scenario:
    clinic: Any
    kind: Any
    schedules: dict[str, Any]
    professionals: dict[str, Any]
    patient: Any
    hour: int = 8

    @property
    def side(self) -> Any:
        return self.clinic.a

    def setup(self) -> Any:
        groups = self.side.groups
        with self.clinic.as_user(self.side.admin) as admin:
            found = InsightsService().setup(
                actor=admin,
                writer_group_ids=(groups["clinic_admins"],),
                reader_group_ids=(groups["finance"],),
                idempotency_key="board",
            )
        run_pending_jobs()
        return found

    def book(self, who: str, *, day: date | None = None) -> Any:
        day = day or next_monday()
        starts = datetime(day.year, day.month, day.day, self.hour, 0, tzinfo=SP)
        self.hour += 1
        with self.clinic.as_user(self.side.reception) as actor:
            booked = SchedulingService().book(
                actor=actor,
                schedule_id=self.schedules[who].sysid,
                patient_id=self.patient.sysid,
                appointment_type_id=self.kind.sysid,
                starts_at=starts,
                idempotency_key=f"book-{who}-{starts.isoformat()}",
            )
        run_pending_jobs()
        return booked

    def done(self, booked: Any) -> Any:
        """Arrived, started and done, with the clock at the appointment."""
        scheduling = SchedulingService()
        with self.clinic.as_user(self.side.reception) as actor:
            with mock.patch("django.utils.timezone.now", return_value=booked.starts_at - timedelta(minutes=5)):
                row = scheduling.check_in(actor=actor, appointment_id=booked.sysid, expected_revision=booked.revision)
            with mock.patch("django.utils.timezone.now", return_value=booked.starts_at + timedelta(minutes=1)):
                row = scheduling.start(actor=actor, appointment_id=row.sysid, expected_revision=row.revision)
                row = scheduling.complete(actor=actor, appointment_id=row.sysid, expected_revision=row.revision)
        self.later(booked)
        return row

    def later(self, booked: Any) -> None:
        """Run the jobs with the clock after the appointment: its events were published then."""
        with mock.patch("django.utils.timezone.now", return_value=booked.starts_at + timedelta(hours=2)):
            run_pending_jobs()

    def missed(self, booked: Any) -> Any:
        with self.clinic.as_user(self.side.reception) as actor:
            with mock.patch("django.utils.timezone.now", return_value=booked.starts_at + timedelta(minutes=40)):
                row = SchedulingService().mark_no_show(
                    actor=actor, appointment_id=booked.sysid, expected_revision=booked.revision
                )
        self.later(booked)
        return row

    def cancel(self, booked: Any, reason: str = "patient") -> Any:
        with self.clinic.as_user(self.side.reception) as actor:
            row = SchedulingService().cancel(
                actor=actor, appointment_id=booked.sysid, reason=reason, expected_revision=booked.revision
            )
        run_pending_jobs()
        return row

    def pay(self, booked: Any, amount: int, *, method: str = "pix") -> Any:
        finance = FinanceService()
        with self.clinic.as_user(self.side.reception) as actor:
            charge = finance.create_charge(
                actor=actor,
                patient_id=self.patient.sysid,
                items=(ChargeItemInput(code="C1", description="Consulta", unit_amount=amount),),
                appointment_id=booked.sysid,
                idempotency_key=f"charge-{booked.sysid}",
            ).charge
            if finance.current_session(actor=actor) is None:
                finance.open_session(actor=actor, idempotency_key="session")
            payment = finance.register_payment(
                actor=actor,
                charge_id=charge.sysid,
                method=method,
                amount=charge.balance,
                expected_revision=charge.revision,
                idempotency_key=f"pay-{charge.sysid}",
                issue_receipt=False,
            )
        run_pending_jobs()
        return payment

    def owed(self, amount: int, due_date: date) -> Any:
        """A charge confirmed with no payment, due on ``due_date``."""
        with self.clinic.as_user(self.side.reception) as actor:
            return (
                FinanceService()
                .create_charge(
                    actor=actor,
                    patient_id=self.patient.sysid,
                    items=(ChargeItemInput(code="C1", description="Consulta", unit_amount=amount),),
                    due_date=due_date,
                    idempotency_key=f"owed-{amount}-{due_date.isoformat()}",
                )
                .charge
            )


def build(clinic: Any) -> Scenario:
    side = clinic.a
    groups = side.groups
    clinic.activate("med_insights")
    bruno = clinic.add_member(side, "bruno@a.example.test", "professionals", "physicians")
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
        professionals, schedules = {}, {}
        readers = {
            "ana": (groups["physicians"], groups["finance"], groups["clinic_admins"]),
            "bruno": (groups["physicians"], groups["clinic_admins"]),
        }
        for who, user, number in (("ana", side.doctor, "123456"), ("bruno", bruno, "654321")):
            professionals[who] = scheduling.register_professional(
                actor=admin,
                display_name=f"Dr. {who.title()}",
                council_number=number,
                council_state="SP",
                membership_user_id=user.pk,
                idempotency_key=f"professional-{who}",
            )
            schedules[who] = scheduling.create_schedule(
                actor=admin,
                name=f"Agenda {who}",
                professional_id=professionals[who].sysid,
                writer_group_ids=(groups["reception"],),
                reader_group_ids=readers[who],
                idempotency_key=f"schedule-{who}",
            )
        kind = scheduling.add_appointment_type(
            actor=admin, code="cons", name="Consulta", billing_code="C1", idempotency_key="kind"
        )
    with clinic.as_user(side.reception) as actor:
        for schedule in schedules.values():
            scheduling.set_availability(
                actor=actor,
                schedule_id=schedule.sysid,
                rules=(AvailabilityRuleInput(0, 8 * 60, 18 * 60, date(2026, 1, 1)),),
                expected_revision=schedule.revision,
            )
        patient = PatientService().create(actor=actor, data=PatientInput(full_name="Maria Paciente", cpf="11144477735"))
    return Scenario(clinic, kind, schedules, professionals, patient)


@pytest.fixture
def insights(clinic):
    """Organization A with the indicators set up."""
    found = build(clinic)
    found.setup()
    return found
