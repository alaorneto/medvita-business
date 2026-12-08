"""A clinic that receives a consultation, made through the public services of Medvita Core and of this app.

Organization A gets the patient registry, the practice with Dra. Ana (the doctor of the clinic
fixture, CPF 529.982.247-25), her schedule, the cash desk (reception and finance) with the price C1,
and the book of the Receita Saúde shared with the finance, the physicians and the professionals.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from applications.med_finance.service_api import ChargeItemInput, FinanceService
from applications.med_patients.service_api import PatientInput, PatientService
from applications.med_scheduling.service_api import AvailabilityRuleInput, SchedulingService
from skeleton.testing.jobs import run_pending_jobs

from ..service_api import HealthReceiptService

SP = ZoneInfo("America/Sao_Paulo")
DOCTOR_CPF = "52998224725"
PATIENT_CPF = "11144477735"
PAYER_CPF = "39053344705"
SECOND_DOCTOR_CPF = "12345678909"


def next_monday() -> date:
    day = date.today() + timedelta(days=7)
    return day + timedelta(days=(7 - day.weekday()) % 7)


@dataclass
class Scenario:
    clinic: Any
    professional: Any
    kind: Any
    schedule: Any
    hour: int = 8

    @property
    def side(self) -> Any:
        return self.clinic.a

    def configure(self, *, enabled: bool = True, mode: str = "automatic", starts_on: date | None = None) -> Any:
        with self.clinic.as_user(self.side.doctor) as doctor:
            return HealthReceiptService().configure(
                actor=doctor,
                professional_id=self.professional.sysid,
                enabled=enabled,
                mode=mode,
                starts_on=starts_on or date(2025, 1, 1),
            )

    def patient(self, *, cpf: str = PATIENT_CPF, name: str = "Maria Paciente") -> Any:
        with self.clinic.as_user(self.side.reception) as actor:
            return PatientService().create(actor=actor, data=PatientInput(full_name=name, cpf=cpf))

    def pay(self, patient: Any, *, amount: int | None = None, payer: tuple[str, str] | None = None) -> Any:
        """Book, arrive and pay a consultation of ``patient`` by Pix; returns the payment. Events delivered."""
        from unittest import mock

        scheduling, finance = SchedulingService(), FinanceService()
        day = next_monday()
        starts = datetime(day.year, day.month, day.day, self.hour, 0, tzinfo=SP)
        self.hour += 1
        with self.clinic.as_user(self.side.reception) as actor:
            booked = scheduling.book(
                actor=actor,
                schedule_id=self.schedule.sysid,
                patient_id=patient.sysid,
                appointment_type_id=self.kind.sysid,
                starts_at=starts,
                idempotency_key=f"book-{starts.isoformat()}",
            )
            with mock.patch("django.utils.timezone.now", return_value=starts - timedelta(minutes=5)):
                scheduling.check_in(actor=actor, appointment_id=booked.sysid, expected_revision=booked.revision)
            if payer is None:
                detail = finance.charge_for_appointment(
                    actor=actor, appointment_id=booked.sysid, idempotency_key=f"charge-{booked.sysid}"
                )
            else:
                detail = finance.create_charge(
                    actor=actor,
                    patient_id=patient.sysid,
                    items=(ChargeItemInput(description="Consulta", unit_amount=25000),),
                    appointment_id=booked.sysid,
                    payer_name=payer[0],
                    payer_document=payer[1],
                    idempotency_key=f"charge-{booked.sysid}",
                )
            charge = detail.charge
            if finance.current_session(actor=actor) is None:
                finance.open_session(actor=actor, idempotency_key="session")
            payment = finance.register_payment(
                actor=actor,
                charge_id=charge.sysid,
                method="pix",
                amount=amount or charge.balance,
                expected_revision=charge.revision,
                idempotency_key=f"pay-{charge.sysid}",
            )
        run_pending_jobs()
        return payment

    def second_professional(self) -> tuple[Any, Any]:
        """Dr. Bruno: a member of the professionals and physicians groups with his own professional record.

        Returns the user and the professional. He reads the book, as Dra. Ana does, and no cash desk.
        """
        from allauth.account.models import EmailAddress

        from skeleton.access.models import AccessGroup, Role
        from skeleton.access.services import add_group_member, provision_membership
        from skeleton.accounts.services import create_identity
        from skeleton.tenancy.context import system_context
        from skeleton.tenancy.models import Membership

        email = "bruno-a@clinic.example.test"
        with system_context(reason="test:second-professional"):
            user = create_identity(email=email, password=self.clinic.password)
            EmailAddress.objects.create(user=user, email=email, verified=True, primary=True)
        organization = self.clinic.org_a
        with system_context(reason="test:second-professional", organization_id=organization.pk):
            provision_membership(organization=organization, user=user, role=Role.objects.get(code="member"))
        with self.clinic.as_user(self.side.admin) as admin:
            membership = Membership.objects.get(user=user, is_active=True)
            for key in ("professionals", "physicians"):
                group = AccessGroup.objects.get(pk=self.side.groups[key])
                add_group_member(user=admin, data={"group": group, "membership": membership})
            professional = SchedulingService().register_professional(
                actor=admin,
                display_name="Dr. Bruno",
                council_number="654321",
                council_state="SP",
                tax_id=SECOND_DOCTOR_CPF,
                membership_user_id=user.pk,
                idempotency_key="second-doctor",
            )
        return user, professional

    def review(self, user: Any | None = None) -> Any:
        with self.clinic.as_user(user or self.side.finance) as actor:
            return HealthReceiptService().review_payments(actor=actor)


def build(clinic: Any) -> Scenario:
    """Organization A ready to receive, with the Receita Saúde app active and its book created."""
    side = clinic.a
    groups = side.groups
    clinic.activate("med_health_receipt", clinic.org_a)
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
        professional = scheduling.register_professional(
            actor=admin,
            display_name="Dra. Ana",
            council_number="123456",
            council_state="SP",
            tax_id=DOCTOR_CPF,
            membership_user_id=side.doctor.pk,
            idempotency_key="doctor",
        )
        kind = scheduling.add_appointment_type(
            actor=admin, code="consulta", name="Consulta", billing_code="C1", idempotency_key="kind"
        )
        schedule = scheduling.create_schedule(
            actor=admin,
            name="Agenda da Dra. Ana",
            professional_id=professional.sysid,
            writer_group_ids=(groups["reception"],),
            # The form "Nova agenda" comes with these readers: the finance reads who saw the patient.
            reader_group_ids=tuple(
                groups[name] for name in ("physicians", "professionals", "finance", "clinic_admins")
            ),
            writer_user_ids=(side.doctor.pk,),
            idempotency_key="schedule",
        )
        HealthReceiptService().setup(
            actor=admin,
            writer_group_ids=(groups["finance"], groups["physicians"], groups["professionals"]),
            idempotency_key="book",
        )
    with clinic.as_user(side.reception) as actor:
        scheduling.set_availability(
            actor=actor,
            schedule_id=schedule.sysid,
            rules=(AvailabilityRuleInput(0, 8 * 60, 12 * 60, date(2026, 1, 1)),),
            expected_revision=schedule.revision,
        )
    with clinic.as_user(side.finance) as actor:
        # The professional who receives directly issues the fiscal document of the desk's payments.
        desk = FinanceService().desks(actor=actor)[0]
        FinanceService().set_fiscal_issuer(
            actor=actor, desk_id=desk.sysid, fiscal_issuer="professional", expected_revision=desk.revision
        )
        FinanceService().add_price_item(
            actor=actor, code="C1", description="Consulta", amount=25000, idempotency_key="price"
        )
    return Scenario(clinic, professional, kind, schedule)
