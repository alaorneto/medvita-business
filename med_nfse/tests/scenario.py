"""A practice (CNPJ) that receives a consultation, made through the public services of Medvita Core and of this app.

Organization A gets the patient registry, the practice with its CNPJ, Dra. Ana's schedule, the
cash desk (reception and finance) that issues by the practice, and the NFS-e book shared with the
finance. The issuer is a double (``FakeIssuer``) and the clinic's A1 a key made for the run: the
jobs' two seams to the Assinatura digital app (``_credentials`` and ``_signer``) are swapped, so
these tests never read another app's tables; the real vault is in ``tests/integration``.
"""

from __future__ import annotations

import base64
import datetime as dt
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.asymmetric.utils import Prehashed
from cryptography.x509.oid import NameOID

from applications.med_finance.service_api import ChargeItemInput, FinanceService
from applications.med_patients.service_api import PatientInput, PatientService
from applications.med_scheduling.service_api import AvailabilityRuleInput, SchedulingService
from skeleton.testing.jobs import run_pending_jobs

from .. import backends, dps, jobs
from ..models import Emitter
from ..service_api import NfseService

SP = ZoneInfo("America/Sao_Paulo")
CNPJ = "11222333000181"
OTHER_CNPJ = "11444777000161"
PATIENT_CPF = "11144477735"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _certificate() -> str:
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"CLINICA TESTE LTDA:{CNPJ}")])
    now = dt.datetime.now(dt.UTC)
    built = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(KEY.public_key())
        .serial_number(7)
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=30))
        .sign(KEY, hashes.SHA256())
    )
    return built.public_bytes(serialization.Encoding.PEM).decode()


CERTIFICATE = _certificate()
CERTIFICATE_ID = UUID("7d3f0f4e-6f1c-4a52-9a86-5a0f7c1d2e31")


@dataclass(frozen=True)
class Identity:
    certificate_chain_pem: str
    private_key_pem: str


IDENTITY = Identity(CERTIFICATE, "test-key")


def sign(digest: str) -> str:
    value = KEY.sign(bytes.fromhex(digest), padding.PKCS1v15(), Prehashed(hashes.SHA1()))  # noqa: S303 - RSA-SHA1 of the layout
    return base64.b64encode(value).decode()


def access_key(number: int) -> str:
    return f"355030822{CNPJ}" + f"{number:022d}" + "ABCD" + "7"


def nfse_xml(key: str, number: int) -> str:
    return (
        f'<NFSe xmlns="{dps.NFSE_NS}" versao="1.02"><infNFSe Id="NFS{key}"><xLocEmi>São Paulo</xLocEmi>'
        f"<xLocPrestacao>São Paulo</xLocPrestacao><nNFSe>{number}</nNFSe><dhProc>2026-12-21T10:31:00-03:00</dhProc>"
        f"<emit><CNPJ>{CNPJ}</CNPJ><xNome>CLINICA TESTE</xNome></emit>"
        f"<valores><vBC>250.00</vBC><vLiq>250.00</vLiq></valores></infNFSe></NFSe>"
    )


@dataclass
class FakeIssuer:
    """The national issuer, in memory: it numbers each DPS it accepts and answers as told."""

    answers: list[Any] = field(default_factory=list)
    events: list[Any] = field(default_factory=list)
    sent: list[str] = field(default_factory=list)
    accepted: dict[str, str] = field(default_factory=dict)
    documents: dict[str, str] = field(default_factory=dict)
    cancelled: list[str] = field(default_factory=list)

    def submit(self, *, environment: str, identity: Any, signed_dps: str) -> backends.Submission:
        assert identity is IDENTITY
        self.sent.append(signed_dps)
        answer = self.answers.pop(0) if self.answers else None
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, backends.Submission):
            return answer
        identifier = signed_dps.split('Id="', 1)[1].split('"', 1)[0]
        if identifier in self.accepted:
            return backends.Submission(backends.DUPLICATE, codes=(backends.DUPLICATE_CODE,))
        number = len(self.documents) + 1
        key = access_key(number)
        self.accepted[identifier], self.documents[key] = key, nfse_xml(key, number)
        if answer == "lost":  # Accepted, but the answer never came back.
            from skeleton.service_api import Unavailable

            raise Unavailable()
        return backends.Submission(backends.ISSUED, self.documents[key])

    def find_dps(self, *, environment: str, identity: Any, dps_id: str) -> str:
        return self.accepted.get(dps_id, "")

    def fetch(self, *, environment: str, identity: Any, access_key: str) -> str:
        return self.documents.get(access_key, "")

    def register_event(self, *, environment: str, identity: Any, access_key: str, signed_event: str) -> Any:
        answer = self.events.pop(0) if self.events else backends.EventResult(backends.REGISTERED)
        if answer.status == backends.REGISTERED:
            self.cancelled.append(access_key)
        return answer


def next_monday() -> date:
    day = date.today() + timedelta(days=7)
    return day + timedelta(days=(7 - day.weekday()) % 7)


@dataclass
class Scenario:
    clinic: Any
    kind: Any
    schedule: Any
    issuer: FakeIssuer
    hour: int = 8

    @property
    def side(self) -> Any:
        return self.clinic.a

    def configure(self, *, mode: str = "review", enabled: bool = True, certificate: bool = True, **values: Any) -> Any:
        with self.clinic.as_user(self.side.finance) as actor:
            service = NfseService()
            current = service.emitter(actor=actor)
            arguments = {
                "enabled": enabled,
                "mode": mode,
                "environment": "restricted",
                "cnpj": CNPJ,
                "municipality": "3550308",
                "starts_on": date(2025, 1, 1),
                "expected_revision": current.revision if current else None,
            }
            arguments.update(values)
            found = service.configure_emitter(actor=actor, **arguments)
            if not certificate:
                return found
            # The A1 of the run lives behind the jobs' two seams, so only its reference is on the row.
            row = Emitter.objects.get(pk=found.sysid)
            row.certificate_id = CERTIFICATE_ID
            row.save(update_fields={"certificate_id"})
            return service.emitter(actor=actor)

    def patient(self, *, cpf: str = PATIENT_CPF, name: str = "Maria Paciente") -> Any:
        with self.clinic.as_user(self.side.reception) as actor:
            return PatientService().create(actor=actor, data=PatientInput(full_name=name, cpf=cpf))

    def pay(self, patient: Any, *, payer: tuple[str, str] | None = None) -> Any:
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
                amount=charge.balance,
                expected_revision=charge.revision,
                idempotency_key=f"pay-{charge.sysid}",
            )
        run_pending_jobs()
        return payment

    def reverse(self, payment: Any) -> None:
        with self.clinic.as_user(self.side.finance) as actor:
            current = next(
                item
                for item in FinanceService().payments(actor=actor, charge_id=payment.charge_id)
                if item.sysid == payment.sysid
            )
            FinanceService().reverse_payment(
                actor=actor,
                payment_id=payment.sysid,
                reason="Erro",
                expected_revision=current.revision,
                void_receipt=True,
            )
        run_pending_jobs()

    def review(self, user: Any | None = None) -> Any:
        with self.clinic.as_user(user or self.side.finance) as actor:
            return NfseService().review_payments(actor=actor)

    def invoices(self, user: Any | None = None) -> Any:
        with self.clinic.as_user(user or self.side.finance) as actor:
            return NfseService().invoices(actor=actor)

    def only(self) -> Any:
        (row,) = self.invoices()
        return row

    def retry_later(self) -> None:
        """Run the jobs the core put back after an ``Unavailable``, once their retry is due."""
        from unittest import mock

        from django.utils import timezone

        later = timezone.now() + timedelta(hours=2)
        with mock.patch("django.utils.timezone.now", return_value=later):
            run_pending_jobs()

    def emit(self, invoice: Any) -> Any:
        with self.clinic.as_user(self.side.finance) as actor:
            found = NfseService().emit(actor=actor, invoice_id=invoice.sysid, expected_revision=invoice.revision)
        run_pending_jobs()
        return found

    def issued(self, patient: Any | None = None) -> Any:
        """A payment of ``patient`` (a new one by default) reviewed and sent: its issued invoice."""
        payment = self.pay(patient or self.patient())
        self.review()
        (invoice,) = (row for row in self.invoices() if row.payment_id == payment.sysid)
        self.emit(invoice)
        with self.clinic.as_user(self.side.finance) as actor:
            return NfseService().invoice(actor=actor, invoice_id=invoice.sysid)

    def replace(self, invoice: Any, *, user: Any | None = None, run: bool = True, **values: Any) -> Any:
        """Replace ``invoice`` with the payer corrected (#204) and run the send, outside the actor."""
        arguments = {
            "reason": "99",
            "reason_text": "Tomador informado com o CPF de outra pessoa",
            "payer_document": "39053344705",
            "payer_name": "João Responsável",
            "description": "Consulta médica",
            "idempotency_key": f"replace-{invoice.sysid}-{invoice.revision}",
            "expected_revision": invoice.revision,
        }
        arguments.update(values)
        with self.clinic.as_user(user or self.side.finance) as actor:
            found = NfseService().replace(actor=actor, invoice_id=invoice.sysid, **arguments)
        if run:
            run_pending_jobs()
        return found

    def get(self, invoice_id: Any) -> Any:
        with self.clinic.as_user(self.side.finance) as actor:
            return NfseService().invoice(actor=actor, invoice_id=invoice_id)


def build(clinic: Any, issuer: FakeIssuer) -> Scenario:
    """Organization A ready to receive by the practice's CNPJ, with the NFS-e app active and its book."""
    side = clinic.a
    groups = side.groups
    clinic.activate("med_signature")
    clinic.activate("med_nfse")
    scheduling = SchedulingService()
    with clinic.as_user(side.admin) as admin:
        PatientService().setup(
            actor=admin,
            name="Pacientes",
            writer_group_ids=(groups["reception"], groups["professionals"]),
            reader_group_ids=(groups["finance"],),
            idempotency_key="patients",
        )
        practice = scheduling.setup(
            actor=admin,
            practice_name="Consultório Central",
            reader_group_ids=tuple(groups.values()),
            manager_group_ids=(groups["reception"],),
            idempotency_key="practice",
        )
        scheduling.update_practice(
            actor=admin,
            changes=(("legal_name", "Clínica Teste Ltda"), ("tax_id", CNPJ)),
            expected_revision=scheduling.practice(actor=admin).revision,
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
            tax_id="52998224725",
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
            reader_group_ids=tuple(
                groups[name] for name in ("physicians", "professionals", "finance", "clinic_admins")
            ),
            writer_user_ids=(side.doctor.pk,),
            idempotency_key="schedule",
        )
        NfseService().setup(actor=admin, writer_group_ids=(groups["finance"],), idempotency_key="book")
    del practice
    with clinic.as_user(side.reception) as actor:
        scheduling.set_availability(
            actor=actor,
            schedule_id=schedule.sysid,
            rules=(AvailabilityRuleInput(0, 8 * 60, 12 * 60, date(2026, 1, 1)),),
            expected_revision=schedule.revision,
        )
    with clinic.as_user(side.finance) as actor:
        desk = FinanceService().desks(actor=actor)[0]
        if desk.fiscal_issuer != "practice":
            FinanceService().set_fiscal_issuer(
                actor=actor, desk_id=desk.sysid, fiscal_issuer="practice", expected_revision=desk.revision
            )
        FinanceService().add_price_item(
            actor=actor, code="C1", description="Consulta", amount=25000, idempotency_key="price"
        )
    return Scenario(clinic, kind, schedule, issuer)


@pytest.fixture
def scenario(clinic, monkeypatch):
    """The practice ready, with the issuer double and the A1 of the run behind the jobs' two seams."""
    monkeypatch.setattr(jobs, "_credentials", lambda emitter: (IDENTITY, CERTIFICATE))
    monkeypatch.setattr(jobs, "_signer", lambda certificate_id, key, purpose: sign)
    issuer = FakeIssuer()
    with backends.override(issuer):
        yield build(clinic, issuer)
