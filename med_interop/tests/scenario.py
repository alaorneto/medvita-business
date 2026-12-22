"""A clinic that vaccines, made through the public services of Medvita Core and of this app.

Organization A gets the patient registry, the shared clinical archive (written by the health
professionals), the practice in São Paulo with Dra. Ana and her CNS, the Interoperabilidade book
shared with the physicians and the professionals, and a vaccine of the clinic. The RNDS is a double
(``FakeRnds``) and the clinic's A1 a key made for the run, behind the job's seam to the Assinatura
digital app (``jobs._identity``), so these tests never read another app's tables; the real vault is
in ``tests/integration/test_interop_signature.py``.
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from django.utils import timezone

from applications.med_patients.service_api import PatientInput, PatientService
from applications.med_records.service_api import RecordsService
from applications.med_scheduling.service_api import SchedulingService
from skeleton.service_api import Unavailable
from skeleton.testing.jobs import run_pending_jobs

from .. import backends, jobs
from ..models import RndsSettings
from ..service_api import InteropService

CNES = "1234567"
REQUESTER = "98765"
PATIENT_CPF = "11144477735"
PATIENT_CNS = "700000000000110"
ANA_CNS = "898001160660060"
OTHER_CNS = "709000000012341"
TOKEN = "eyJhbGciOiJSUzI1NiJ9.token-of-the-run.c2lnbmF0dXJl"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
KEY_PEM = KEY.private_bytes(
    serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
).decode()


def _certificate() -> str:
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "CLINICA TESTE LTDA:11222333000181")])
    now = dt.datetime.now(dt.UTC)
    built = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(KEY.public_key())
        .serial_number(9)
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=30))
        .sign(KEY, hashes.SHA256())
    )
    return built.public_bytes(serialization.Encoding.PEM).decode()


CERTIFICATE = _certificate()


@dataclass(frozen=True)
class Identity:
    certificate_chain_pem: str
    private_key_pem: str


IDENTITY = Identity(CERTIFICATE, KEY_PEM)


@dataclass
class FakeRnds:
    """The RNDS, in memory: a token per call and an id per document it accepts, answering as told."""

    answers: list[Any] = field(default_factory=list)
    tokens: list[str] = field(default_factory=list)
    sent: list[dict[str, Any]] = field(default_factory=list)
    headers: list[tuple[str, str]] = field(default_factory=list)
    identities: list[Any] = field(default_factory=list)

    def token(self, *, environment: str, identity: Any) -> str:
        self.identities.append(identity)
        value = f"{TOKEN}-{len(self.tokens) + 1}"
        self.tokens.append(value)
        return value

    def send(self, *, environment: str, uf: str, token: str, professional_cns: str, bundle: dict[str, Any]) -> Any:
        assert token == self.tokens[-1]
        self.sent.append(bundle)
        self.headers.append((token, professional_cns))
        answer = self.answers.pop(0) if self.answers else None
        if isinstance(answer, BaseException):
            raise answer
        if isinstance(answer, backends.Answer):
            return answer
        return backends.Answer(backends.SENT, rnds_id=f"rnds-{len(self.sent)}")


def unavailable() -> Unavailable:
    return Unavailable()


@dataclass
class Scenario:
    clinic: Any
    rnds: FakeRnds
    professional: Any
    vaccine: Any
    keys: int = 0

    @property
    def side(self) -> Any:
        return self.clinic.a

    def patient(self, *, cpf: str = PATIENT_CPF, cns: str = "", name: str = "Maria Paciente", side: Any = None) -> Any:
        side = side or self.side
        with self.clinic.as_user(side.reception, side.organization) as actor:
            return PatientService().create(
                actor=actor, data=PatientInput(full_name=name, cpf=cpf, national_health_card=cns)
            )

    def dose(self, patient: Any, *, user: Any = None, run: bool = True, **values: Any) -> Any:
        """Register a dose of ``patient`` as the doctor (by default) and run the send, outside the actor."""
        self.keys += 1
        arguments = {
            "patient_id": patient.sysid,
            "professional_id": self.professional.sysid,
            "vaccine_id": self.vaccine.sysid,
            "lot": "LOTE123",
            "applied_at": timezone.now() - timedelta(minutes=30),
            "dose": "1",
            "route": "10890",
            "site": "2",
            "idempotency_key": f"dose-{self.keys}",
        }
        arguments.update(values)
        with self.clinic.as_user(user or self.side.doctor) as actor:
            found = InteropService().register_dose(actor=actor, **arguments)
        if run:
            run_pending_jobs()
        return found

    def get(self, record_id: Any, user: Any = None) -> Any:
        with self.clinic.as_user(user or self.side.doctor) as actor:
            return InteropService().record(actor=actor, record_id=record_id)

    def send(self, record: Any, *, run: bool = True) -> Any:
        with self.clinic.as_user(self.side.doctor) as actor:
            found = InteropService().send(actor=actor, record_id=record.sysid, expected_revision=record.revision)
        if run:
            run_pending_jobs()
        return found

    def correct(self, record: Any, *, run: bool = True, **values: Any) -> Any:
        self.keys += 1
        arguments = {
            "professional_id": self.professional.sysid,
            "vaccine_id": self.vaccine.sysid,
            "lot": "LOTE456",
            "applied_at": record.applied_at,
            "dose": record.dose,
            "route": record.route,
            "site": record.site,
            "expected_revision": record.revision,
            "idempotency_key": f"correct-{self.keys}",
        }
        arguments.update(values)
        with self.clinic.as_user(self.side.doctor) as actor:
            found = InteropService().correct(actor=actor, record_id=record.sysid, **arguments)
        if run:
            run_pending_jobs()
        return found

    def retry_later(self) -> None:
        """Run the jobs the core put back after an ``Unavailable``, once their retry is due."""
        from unittest import mock

        later = timezone.now() + timedelta(hours=2)
        with mock.patch("django.utils.timezone.now", return_value=later):
            run_pending_jobs()

    def configure(self, *, certificate: bool = True, **values: Any) -> Any:
        """The RNDS settings as the administrator saves them; the A1 of the run is the vault's reference."""
        with self.clinic.as_user(self.side.admin) as admin:
            service = InteropService()
            current = service.settings(actor=admin)
            arguments = {
                "cnes": CNES,
                "requester_id": REQUESTER,
                "environment": "homologation",
                "uf": "SP",
                "expected_revision": current.revision if current else None,
            }
            arguments.update(values)
            found = service.configure(actor=admin, **arguments)
        if certificate:
            with self.clinic.as_system(self.side.organization):
                row = RndsSettings.objects.get(pk=found.sysid)
                row.certificate_id = uuid.uuid5(uuid.NAMESPACE_URL, "med-interop:test-a1")
                row.save(update_fields={"certificate_id"})
        return found


def prepare(clinic: Any, side: Any, *, cns: str = ANA_CNS) -> tuple[Any, Any]:
    """The registry, the archive, the practice with Dra. Ana, the book and a vaccine of ``side``."""
    groups = side.groups
    scheduling = SchedulingService()
    with clinic.as_user(side.admin, side.organization) as admin:
        PatientService().setup(
            actor=admin,
            name="Pacientes",
            writer_group_ids=(groups["reception"], groups["professionals"]),
            reader_group_ids=(groups["finance"],),
            idempotency_key="patients",
        )
        RecordsService().setup(
            actor=admin, mode="shared", member_group_ids=(groups["professionals"],), idempotency_key="records"
        )
        practice = scheduling.setup(
            actor=admin,
            practice_name="Consultório Central",
            reader_group_ids=tuple(groups.values()),
            manager_group_ids=(groups["reception"],),
            idempotency_key="practice",
        )
        scheduling.update_practice(
            actor=admin, changes=(("city", "São Paulo"), ("state", "SP")), expected_revision=practice.revision
        )
        professional = scheduling.register_professional(
            actor=admin,
            display_name="Dra. Ana",
            council_number="123456",
            council_state="SP",
            membership_user_id=side.doctor.pk,
            cns=cns,
            idempotency_key="doctor",
        )
        InteropService().setup(
            actor=admin,
            writer_group_ids=(groups["physicians"], groups["professionals"]),
            idempotency_key="book",
        )
    with clinic.as_user(side.doctor, side.organization) as doctor:
        vaccine = InteropService().add_vaccine(
            actor=doctor,
            name="Hepatite B",
            immunobiological_code="9",
            manufacturer_code="152",
            idempotency_key="hb",
        )
    return professional, vaccine


def build(clinic: Any, rnds: FakeRnds) -> Scenario:
    clinic.activate("med_signature")
    clinic.activate("med_interop")
    professional, vaccine = prepare(clinic, clinic.a)
    return Scenario(clinic, rnds, professional, vaccine)


@pytest.fixture
def scenario(clinic, monkeypatch):
    """The clinic ready, with the RNDS double and the A1 of the run behind the job's seam."""
    monkeypatch.setattr(jobs, "_identity", lambda config: IDENTITY)
    rnds = FakeRnds()
    with backends.override(rnds):
        yield build(clinic, rnds)
