"""A clinic with two professionals, the finance and the payout book, made through the public services.

Organization A gets the practice with Dra. Ana's and Dr. Bruno's schedules, the finance with a
desk and the accounts payable, a supplier for each professional, and the payout book of the
finance and the administration. The payments are made at the reception and reach this app by
the finance's events; the period is closed by the finance person.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any
from unittest import mock
from zoneinfo import ZoneInfo

import pytest

from applications.med_finance.service_api import ChargeItemInput, FinanceService
from applications.med_patients.service_api import PatientInput, PatientService, clinic_today
from applications.med_scheduling.service_api import AvailabilityRuleInput, SchedulingService
from skeleton.testing.jobs import run_pending_jobs

from .. import service_api
from ..service_api import PayoutService, ShareInput

SP = ZoneInfo("America/Sao_Paulo")
SERVICES = "med_finance.expense_services"
RENT = "med_finance.expense_rent"


def next_monday() -> date:
    day = date.today() + timedelta(days=7)
    return day + timedelta(days=(7 - day.weekday()) % 7)


@dataclass
class Scenario:
    clinic: Any
    kind: Any
    schedules: dict[str, Any]
    professionals: dict[str, Any]
    suppliers: dict[str, Any]
    users: dict[str, Any]
    patient: Any
    members: dict[str, Any] = field(default_factory=dict)
    hour: int = 8
    keys: int = 0

    @property
    def side(self) -> Any:
        return self.clinic.a

    def key(self, prefix: str) -> str:
        self.keys += 1
        return f"{prefix}-{self.keys}"

    def as_finance(self) -> Any:
        return self.clinic.as_user(self.side.finance)

    def join(self, who: str) -> Any:
        with self.as_finance() as actor:
            found = PayoutService().add_member(
                actor=actor,
                professional_id=self.professionals[who].sysid,
                supplier_id=self.suppliers[who].sysid,
                idempotency_key=f"member-{who}",
            )
        self.members[who] = found
        return found

    def revenue_rule(self, who: str, *shares: tuple[str, str, int], **values: Any) -> Any:
        arguments = {"starts_on": date(2026, 1, 1)} | values
        with self.as_finance() as actor:
            return PayoutService().add_revenue_rule(
                actor=actor,
                professional_id=self.professionals[who].sysid,
                shares=tuple(ShareInput(self.members[name].sysid, kind, value) for name, kind, value in shares),
                idempotency_key=self.key("revenue"),
                **arguments,
            )

    def group(self, *names: str) -> Any:
        with self.as_finance() as actor:
            return PayoutService().save_group(
                actor=actor,
                name="Sócios",
                member_ids=tuple(self.members[name].sysid for name in names),
                idempotency_key=self.key("group"),
            )

    def expense_rule(self, group: Any, category: str, method: str, **values: Any) -> Any:
        arguments = {"starts_on": date(2026, 1, 1)} | values
        with self.as_finance() as actor:
            return PayoutService().add_expense_rule(
                actor=actor,
                group_id=group.sysid,
                category=category,
                method=method,
                idempotency_key=self.key("expense"),
                **arguments,
            )

    def appointment(self, who: str) -> Any:
        """A consultation of ``who`` next Monday, checked in."""
        scheduling = SchedulingService()
        day = next_monday()
        starts = datetime(day.year, day.month, day.day, self.hour, 0, tzinfo=SP)
        self.hour += 1
        with self.clinic.as_user(self.side.reception) as actor:
            booked = scheduling.book(
                actor=actor,
                schedule_id=self.schedules[who].sysid,
                patient_id=self.patient.sysid,
                appointment_type_id=self.kind.sysid,
                starts_at=starts,
                idempotency_key=f"book-{who}-{starts.isoformat()}",
            )
            with mock.patch("django.utils.timezone.now", return_value=starts - timedelta(minutes=5)):
                scheduling.check_in(actor=actor, appointment_id=booked.sysid, expected_revision=booked.revision)
        return booked

    def pay(self, who: str, *items: tuple[str, int], appointment: Any = None) -> Any:
        """A charge of ``who``'s appointment with ``items`` (code, amount), paid in full by Pix."""
        finance = FinanceService()
        booked = appointment or self.appointment(who)
        with self.clinic.as_user(self.side.reception) as actor:
            detail = finance.create_charge(
                actor=actor,
                patient_id=self.patient.sysid,
                items=tuple(
                    ChargeItemInput(code=code, description=f"Item {code}", unit_amount=amount) for code, amount in items
                ),
                appointment_id=booked.sysid,
                idempotency_key=f"charge-{booked.sysid}",
            )
            charge = detail.charge
            if finance.current_session(actor=actor) is None:
                finance.open_session(actor=actor, idempotency_key="session")
            payment = finance.register_payment(
                actor=actor,
                charge_id=charge.sysid,
                method="pix",
                amount=charge.balance,
                expected_revision=charge.revision,
                idempotency_key=f"pay-{charge.sysid}",
                issue_receipt=False,
            )
        run_pending_jobs()
        return payment

    def reverse(self, payment: Any) -> None:
        finance = FinanceService()
        with self.clinic.as_user(self.side.reception) as actor:
            current = next(
                item
                for item in finance.payments(actor=actor, charge_id=payment.charge_id)
                if item.sysid == payment.sysid
            )
            finance.reverse_payment(
                actor=actor, payment_id=payment.sysid, reason="Erro", expected_revision=current.revision
            )
        run_pending_jobs()

    def expense(self, category: str, amount: int, *, origin_app: str = "", origin_key: str = "") -> Any:
        """A bill of the landlord paid today."""
        finance = FinanceService()
        with self.as_finance() as actor:
            bill = finance.create_bill(
                actor=actor,
                supplier_id=self.suppliers["landlord"].sysid,
                description="Despesa",
                category=category,
                amount=amount,
                due_date=date.today(),
                origin_app=origin_app,
                origin_key=origin_key,
                idempotency_key=self.key("bill"),
            )[0]
            finance.pay_bill(
                actor=actor,
                bill_id=bill.sysid,
                method="pix",
                amount=amount,
                expected_revision=bill.revision,
                idempotency_key=self.key("bill-pay"),
            )
        run_pending_jobs()
        return bill

    def supplier_active(self, who: str, active: bool) -> None:
        finance = FinanceService()
        with self.as_finance() as actor:
            current = finance.supplier(actor=actor, supplier_id=self.suppliers[who].sysid)
            finance.update_supplier(
                actor=actor,
                supplier_id=current.sysid,
                changes=(("is_active", active),),
                expected_revision=current.revision,
            )

    def close(self, start: date | None = None, end: date | None = None, key: str | None = None) -> Any:
        """Close up to today: the service is told today is tomorrow, so today's facts can be closed."""
        today = self.today()
        with mock.patch.object(service_api, "_today", return_value=today + timedelta(days=1)):
            with self.as_finance() as actor:
                return PayoutService().close_period(
                    actor=actor,
                    start=start or today.replace(day=1),
                    end=end or today,
                    due_date=today + timedelta(days=5),
                    idempotency_key=key or self.key("close"),
                )

    def today(self) -> date:
        with self.as_finance() as actor:
            return clinic_today(actor=actor)

    def settlement(self, closing: Any, who: str) -> Any:
        return next(item for item in closing.settlements if item.member_id == self.members[who].sysid)

    def bills(self, origin_app: str = "med_payout") -> list[Any]:
        with self.as_finance() as actor:
            return [
                item
                for item in FinanceService().bills(actor=actor, page_size=100).items
                if item.origin_app == origin_app
            ]


def build(clinic: Any) -> Scenario:
    """Organization A with two professionals ready to share, the app active and its book."""
    side = clinic.a
    groups = side.groups
    clinic.activate("med_payout")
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
        finance.setup_payables(actor=admin, writer_group_ids=(groups["finance"],), idempotency_key="payables")
        professionals = {}
        schedules = {}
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
                reader_group_ids=(groups["physicians"], groups["professionals"], groups["finance"]),
                idempotency_key=f"schedule-{who}",
            )
        kind = scheduling.add_appointment_type(
            actor=admin, code="cons", name="Consulta", billing_code="C1", idempotency_key="kind"
        )
        PayoutService().setup(
            actor=admin,
            writer_group_ids=(groups["finance"], groups["clinic_admins"]),
            idempotency_key="book",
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
    with clinic.as_user(side.finance) as actor:
        suppliers = {
            who: finance.add_supplier(actor=actor, name=name, document=document, idempotency_key=f"supplier-{who}")
            for who, name, document in (
                ("ana", "Ana Serviços Médicos", "11222333000181"),
                ("bruno", "Bruno Serviços Médicos", "11444777000161"),
                ("landlord", "Imobiliária Central", "04252011000110"),
            )
        }
    users = {"ana": side.doctor, "bruno": bruno}
    return Scenario(clinic, kind, schedules, professionals, suppliers, users, patient)


@pytest.fixture
def scenario(clinic):
    return build(clinic)
