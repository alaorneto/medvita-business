"""A clinic that bills health plans, made through the public services of Medvita Core and of this app.

Organization A gets the practice with Dra. Ana's schedule and three kinds of visit (a consultation
and an exam paid by a health plan, a private consultation), the finance with its default desk, a
patient with the card of a health plan, and the book of the Convênios, written by the finance and
read by the reception. The TUSS table comes from the small file of ``fixtures/``. The visits are
completed at the reception and reach this app by the schedule's event.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest import mock
from zoneinfo import ZoneInfo

import pytest
from django.core.management import call_command

from applications.med_finance.service_api import FinanceService
from applications.med_patients.service_api import CoverageInput, PatientInput, PatientService
from applications.med_scheduling.service_api import AvailabilityRuleInput, SchedulingService
from skeleton.testing.jobs import run_pending_jobs

from ..service_api import InsuranceService, OperatorInput, ProviderInput

SP = ZoneInfo("America/Sao_Paulo")
TUSS_FILE = Path(__file__).resolve().parent / "fixtures" / "tuss_mini.csv"
ANS = "123456"
CNPJ = "11222333000181"
CNPJ_CLINIC = "11444777000161"


def next_monday() -> date:
    day = date.today() + timedelta(days=7)
    return day + timedelta(days=(7 - day.weekday()) % 7)


@dataclass
class Scenario:
    clinic: Any
    kinds: dict[str, Any]
    schedule: Any
    patient: Any
    coverage: Any
    professional: Any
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

    def operator(self, **values: Any) -> Any:
        data = {"ans_code": ANS, "name": "Saúde Boa", "cnpj": CNPJ} | values
        with self.as_finance() as actor:
            return InsuranceService().add_operator(
                actor=actor, data=OperatorInput(**data), idempotency_key=self.key("operator")
            )

    def table(self, operator: Any, plan_name: str = "", **prices: int) -> Any:
        """A table of ``operator`` with ``prices`` by TUSS code (``p10101012=15000``)."""
        service = InsuranceService()
        with self.as_finance() as actor:
            made = service.add_price_table(
                actor=actor,
                operator_id=operator.sysid,
                name=f"Tabela {plan_name or 'geral'}",
                plan_name=plan_name,
                idempotency_key=self.key("table"),
            )
            for code, amount in prices.items():
                service.add_price(
                    actor=actor,
                    table_id=made.sysid,
                    code=code.lstrip("p"),
                    amount=amount,
                    idempotency_key=self.key("p"),
                )
        return made

    def priced(self) -> Any:
        """The operator of the patient's card, with the consultation and the exam priced."""
        operator = self.operator()
        self.table(operator, p10101012=15_000, p40301630=2_500)
        return operator

    def visit(self, kind: str = "cons", *, coverage: Any = "card", day: date | None = None, before: Any = None) -> Any:
        """A visit of ``kind`` booked (by the patient's card unless private or ``coverage=None``), checked
        in and completed; ``before()`` runs between the booking and the arrival."""
        scheduling = SchedulingService()
        day = day or next_monday()
        starts = datetime(day.year, day.month, day.day, self.hour, 0, tzinfo=SP)
        self.hour += 1
        card = self.coverage.sysid if coverage == "card" else coverage
        with self.clinic.as_user(self.side.reception) as actor:
            booked = scheduling.book(
                actor=actor,
                schedule_id=self.schedule.sysid,
                patient_id=self.patient.sysid,
                appointment_type_id=self.kinds[kind].sysid,
                starts_at=starts,
                coverage_id=card if self.kinds[kind].payment_kind == "insurance" else None,
                idempotency_key=f"book-{starts.isoformat()}",
            )
        if before is not None:
            before()
        with self.clinic.as_user(self.side.reception) as actor:
            with mock.patch("django.utils.timezone.now", return_value=starts - timedelta(minutes=5)):
                arrived = scheduling.check_in(
                    actor=actor, appointment_id=booked.sysid, expected_revision=booked.revision
                )
            with mock.patch("django.utils.timezone.now", return_value=starts + timedelta(minutes=30)):
                done = scheduling.complete(actor=actor, appointment_id=booked.sysid, expected_revision=arrived.revision)
        with mock.patch("django.utils.timezone.now", return_value=starts + timedelta(hours=1)):
            run_pending_jobs()
        return done

    def book(self, kind: str = "cons", *, coverage: Any = "card") -> Any:
        """A visit of ``kind`` booked for the next Monday (by the patient's card), not yet seen."""
        day = next_monday()
        starts = datetime(day.year, day.month, day.day, self.hour, 0, tzinfo=SP)
        self.hour += 1
        card = self.coverage.sysid if coverage == "card" else coverage
        with self.clinic.as_user(self.side.reception) as actor:
            return SchedulingService().book(
                actor=actor,
                schedule_id=self.schedule.sysid,
                patient_id=self.patient.sysid,
                appointment_type_id=self.kinds[kind].sysid,
                starts_at=starts,
                coverage_id=card if self.kinds[kind].payment_kind == "insurance" else None,
                idempotency_key=f"book-{starts.isoformat()}",
            )

    def webservice(self, operator: Any, **values: Any) -> Any:
        """The operator's TISS webservice, as the finance sets it (#111)."""
        data = {
            "eligibility_url": "https://tiss.saudeboa.example/ws/elegibilidade",
            "login": "clinica",
            "password": "s3gredo-da-clinica",
            "is_active": True,
        } | values
        service = InsuranceService()
        with self.as_finance() as actor:
            current = service.webservice(actor=actor, operator_id=operator.sysid)
            return service.configure_webservice(
                actor=actor,
                operator_id=operator.sysid,
                expected_revision=current.revision if current else None,
                **data,
            )

    def ask_eligibility(self, appointment: Any, user: Any = None, key: str = "") -> None:
        with self.clinic.as_user(user or self.side.reception) as actor:
            InsuranceService().request_eligibility(
                actor=actor, appointment_id=appointment.sysid, idempotency_key=key or self.key("eligibility")
            )

    def eligibility(self, appointment: Any, user: Any = None) -> Any:
        with self.clinic.as_user(user or self.side.reception) as actor:
            return InsuranceService().appointment_eligibility(actor=actor, appointment_id=appointment.sysid)

    def issue(self, user: Any = None, limit: int = 50) -> Any:
        with self.clinic.as_user(user or self.side.finance) as actor:
            return InsuranceService().issue_guides(actor=actor, limit=limit)

    def card(self, **values: Any) -> Any:
        """Change the patient's card (the reception's edit), keeping the rest."""
        data = {
            "insurer_name": "Saúde Boa",
            "card_number": "0001234567890",
            "insurer_code": ANS,
            "plan_name": "Ouro",
            "holder_name": "Maria Paciente",
            "is_primary": True,
        } | values
        with self.clinic.as_user(self.side.reception) as actor:
            self.coverage = PatientService().update_coverage(
                actor=actor,
                coverage_id=self.coverage.sysid,
                data=CoverageInput(**data),
                expected_revision=self.coverage.revision,
            )
        return self.coverage

    def other_patient(self, **values: Any) -> tuple[Any, Any]:
        """Another patient of organization A, with a card of the same health plan."""
        data = {
            "insurer_name": "Saúde Boa",
            "card_number": "0009999999999",
            "insurer_code": ANS,
            "plan_name": "Ouro",
            "holder_name": "João Outro",
            "is_primary": True,
        } | values
        patients = PatientService()
        with self.clinic.as_user(self.side.reception) as actor:
            patient = patients.create(actor=actor, data=PatientInput(full_name="João Outro", cpf="52998224725"))
            card = patients.add_coverage(actor=actor, patient_id=patient.sysid, data=CoverageInput(**data))
        return patient, card

    def add_card(self, **values: Any) -> Any:
        """One more card of the patient (the reception's), not primary."""
        data = {
            "insurer_name": "Saúde Boa",
            "card_number": "0005555555555",
            "insurer_code": ANS,
            "plan_name": "Ouro",
            "holder_name": "Maria Paciente",
            "is_primary": False,
        } | values
        with self.clinic.as_user(self.side.reception) as actor:
            return PatientService().add_coverage(actor=actor, patient_id=self.patient.sysid, data=CoverageInput(**data))

    def choose(self, guide: Any, card: Any, user: Any = None) -> Any:
        with self.clinic.as_user(user or self.side.finance) as actor:
            return InsuranceService().choose_card(
                actor=actor, guide_id=guide.sysid, coverage_id=card.sysid, expected_revision=guide.revision
            )

    def guides(self, status: str = "") -> tuple[Any, ...]:
        with self.as_finance() as actor:
            return InsuranceService().guides(actor=actor, status=status)

    def billing(self, *, cbos: str = "225125") -> None:
        """The clinic's CNPJ, name and CNES and the CBO-S of Dra. Ana: what the batch needs (#108)."""
        service = InsuranceService()
        with self.as_finance() as actor:
            book = service.book(actor=actor)
            service.update_provider(
                actor=actor,
                data=ProviderInput(cnpj=CNPJ_CLINIC, name="Clínica Boa Saúde", cnes="1234567"),
                expected_revision=book.revision,
            )
            if cbos:
                service.set_cbos(actor=actor, professional_id=self.professional.sysid, cbos=cbos)

    def batch(self, operator: Any, kind: str = "consultation", day: date | None = None, **values: Any) -> Any:
        """The batch of ``operator`` and ``kind`` over the month around ``day`` (the next Monday)."""
        day = day or next_monday()
        data = {
            "operator_id": operator.sysid,
            "kind": kind,
            "period_start": day - timedelta(days=15),
            "period_end": day + timedelta(days=15),
            "consultation_type": "1" if kind == "consultation" else "",
            "service_type": "13" if kind == "sadt" else "",
            "idempotency_key": self.key("batch"),
        } | values
        with self.as_finance() as actor:
            return InsuranceService().build_batch(actor=actor, **data)

    def import_statement(self, operator: Any, content: bytes, user: Any = None) -> Any:
        with self.clinic.as_user(user or self.side.finance) as actor:
            return InsuranceService().import_statement(actor=actor, operator_id=operator.sysid, content=content)

    def open_desk(self) -> Any:
        with self.as_finance() as actor:
            return FinanceService().open_session(actor=actor, idempotency_key=self.key("session"))

    def receive(self, statement_id: Any, amounts: Any = None, user: Any = None, **values: Any) -> Any:
        """Confirm the deposit of a statement: ``amounts`` by guide, or the amounts the page proposes."""
        service = InsuranceService()
        with self.clinic.as_user(user or self.side.finance) as actor:
            if amounts is None:
                lines = service.receipt_lines(actor=actor, statement_id=statement_id)
                amounts = tuple((line.guide.sysid, line.proposed) for line in lines)
            return service.receive_statement(
                actor=actor,
                statement_id=statement_id,
                amounts=tuple(amounts),
                idempotency_key=values.pop("idempotency_key", self.key("receive")),
                **values,
            )

    def charges(self) -> list[Any]:
        with self.as_finance() as actor:
            rows = FinanceService().charges(actor=actor, page_size=100).items
        return [item for item in rows if item.origin_app == "med_insurance"]


def load_tuss() -> None:
    call_command("load_insurance_tuss", str(TUSS_FILE), "--version", "202611", "--confirm")


def build(clinic: Any) -> Scenario:
    """Organization A ready to bill, with the app active, its book and the TUSS table loaded."""
    side = clinic.a
    groups = side.groups
    clinic.activate("med_insurance")
    load_tuss()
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
            membership_user_id=side.doctor.pk,
            idempotency_key="doctor",
        )
        kinds = {
            code: scheduling.add_appointment_type(
                actor=admin,
                code=code,
                name=name,
                billing_code=billing,
                payment_kind=payment,
                idempotency_key=f"kind-{code}",
            )
            for code, name, billing, payment in (
                ("cons", "Consulta de convênio", "10101012", "insurance"),
                ("exam", "Hemograma de convênio", "40301630", "insurance"),
                ("odd", "Avaliação de convênio", "AVAL", "insurance"),
                ("priv", "Consulta particular", "10101012", "private"),
            )
        }
        schedule = scheduling.create_schedule(
            actor=admin,
            name="Agenda da Dra. Ana",
            professional_id=professional.sysid,
            writer_group_ids=(groups["reception"],),
            reader_group_ids=(groups["physicians"], groups["professionals"], groups["finance"]),
            idempotency_key="schedule",
        )
        InsuranceService().setup(
            actor=admin,
            writer_group_ids=(groups["finance"],),
            reader_group_ids=(groups["reception"],),
            idempotency_key="book",
        )
    with clinic.as_user(side.reception) as actor:
        scheduling.set_availability(
            actor=actor,
            schedule_id=schedule.sysid,
            rules=(AvailabilityRuleInput(0, 8 * 60, 18 * 60, date(2026, 1, 1)),),
            expected_revision=schedule.revision,
        )
        patients = PatientService()
        patient = patients.create(actor=actor, data=PatientInput(full_name="Maria Paciente", cpf="11144477735"))
        coverage = patients.add_coverage(
            actor=actor,
            patient_id=patient.sysid,
            data=CoverageInput(
                insurer_name="Saúde Boa",
                card_number="0001234567890",
                insurer_code=ANS,
                plan_name="Ouro",
                holder_name="Maria Paciente",
                is_primary=True,
            ),
        )
    return Scenario(clinic, kinds, schedule, patient, coverage, professional)


@pytest.fixture
def scenario(clinic):
    return build(clinic)
