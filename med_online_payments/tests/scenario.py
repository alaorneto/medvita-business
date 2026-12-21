"""A clinic that charges a consultation and sends the patient a payment link, made through the public services.

Organization A gets the patient registry, the cash desk (reception and finance), one open charge of
R$ 250,00 and the account of the Pagamento online shared with the reception and the finance. The
Mercado Pago is always the core's ``outbound_double``: the CI never calls the provider.

A test module takes the fixtures by name (``ready = scenario.ready``): the app's tests are imported
as ``applications.med_online_payments.tests``, which a ``conftest.py`` here would not be.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import pytest

from applications.med_finance.service_api import ChargeItemInput, FinanceService
from applications.med_patients.service_api import PatientInput, PatientService
from skeleton.testing.jobs import run_pending_jobs
from skeleton.testing.outbound import outbound_double

from ..service_api import OnlinePaymentsService

TOKEN = "APP_USR-token-de-teste"  # noqa: S105 - a test value
SECRET = "assinatura-secreta-de-teste"  # noqa: S105 - a test value
PREFERENCES = "https://api.mercadopago.com/checkout/preferences"
PAGE = "https://www.mercadopago.com.br/checkout/v1/redirect?pref_id=123-abc"


def payment_url(payment_id: str) -> str:
    return f"https://api.mercadopago.com/v1/payments/{payment_id}"


def mp_payment(link: Any, payment_id: str = "1234567890", **values: Any) -> dict[str, Any]:
    """Mercado Pago's answer for a payment of the link; ``values`` override the approved Pix."""
    body = {
        "id": int(payment_id),
        "status": "approved",
        "external_reference": str(link.sysid),
        "transaction_amount": link.amount / 100,
        "payment_type_id": "bank_transfer",
        "payment_method_id": "pix",
        "installments": 1,
        "date_approved": "2026-12-18T10:15:00.000-03:00",
        "fee_details": [{"type": "mercadopago_fee", "fee_payer": "collector", "amount": 2.48}],
        "payer": {"email": "paciente@example.test"},
    }
    body.update(values)
    return body


@dataclass
class Ready:
    clinic: Any
    patient: Any
    charge: Any

    @property
    def side(self) -> Any:
        return self.clinic.a

    def connect(self, settings: Any) -> None:
        """The clinic's access token and webhook secret, written as the app's secrets."""
        from cryptography.fernet import Fernet

        settings.APP_SECRET_ENCRYPTION_KEYS = [Fernet.generate_key().decode()]
        self.clinic.write_app_secret("med_online_payments", "mercadopago_access_token", TOKEN)
        self.clinic.write_app_secret("med_online_payments", "mercadopago_webhook_secret", SECRET)

    def link(self, *, methods: str = "all", key: str = "link", answer: dict | None = None, status: int = 201) -> Any:
        """The reception asks a link; the job runs against the double and the link comes back as read."""
        with self.clinic.as_user(self.side.reception) as actor:
            created = OnlinePaymentsService().create_link(
                actor=actor, charge_id=self.charge.sysid, methods=methods, idempotency_key=key
            )
        with outbound_double() as outbound:
            outbound.respond(
                "POST",
                PREFERENCES,
                status=status,
                json=answer if answer is not None else {"id": "123-abc", "init_point": PAGE},
            )
            run_pending_jobs()
        self.sent = outbound.requests
        return self.read_link(created.sysid)

    def read_link(self, link_id: Any) -> Any:
        with self.clinic.as_user(self.side.reception) as actor:
            links = OnlinePaymentsService().links_for_charge(actor=actor, charge_id=self.charge.sysid)
        return next(link for link in links if link.sysid == link_id)

    def read_charge(self) -> tuple[Any, tuple[Any, ...]]:
        """The charge and its payments, as the reception reads them."""
        with self.clinic.as_user(self.side.reception) as actor:
            charge = FinanceService().charge(actor=actor, charge_id=self.charge.sysid).charge
            return charge, FinanceService().payments(actor=actor, charge_id=self.charge.sysid)

    def hook(self, organization: Any = None) -> str:
        return f"/hooks/{(organization or self.clinic.org_a).pk}/med_online_payments/mercadopago/"

    def notify(
        self,
        payment_id: str,
        *,
        notice_id: int = 99,
        secret: str = SECRET,
        organization: Any = None,
        signed: bool = True,
        answers: tuple[tuple[int, Any], ...] = (),
    ) -> Any:
        """Mercado Pago's signed notice of a payment, and its job run against the double's answers."""
        from django.test import Client

        body = {"id": notice_id, "type": "payment", "action": "payment.updated", "data": {"id": payment_id}}
        ts, request_id = str(int(datetime.now(UTC).timestamp() * 1000)), f"req-{notice_id}"
        text = f"id:{payment_id};request-id:{request_id};ts:{ts};"
        headers = {"x-request-id": request_id}
        if signed:
            digest = hmac.new(secret.encode(), text.encode(), hashlib.sha256).hexdigest()
            headers["x-signature"] = f"ts={ts},v1={digest}"
        response = Client().post(
            f"{self.hook(organization)}?data.id={payment_id}&type=payment",
            json.dumps(body).encode(),
            content_type="application/json",
            headers=headers,
        )
        with outbound_double() as outbound:
            for status, answer in answers:
                outbound.respond("GET", payment_url(payment_id), status=status, json=answer)
            run_pending_jobs()
        self.fetched = outbound.requests
        return response


def build(clinic: Any, provider: str = "mercadopago") -> Ready:
    side = clinic.a
    groups = side.groups
    clinic.activate("med_online_payments", clinic.org_a)
    with clinic.as_user(side.admin) as admin:
        PatientService().setup(
            actor=admin,
            name="Pacientes",
            writer_group_ids=(groups["reception"],),
            reader_group_ids=(groups["finance"],),
            idempotency_key="patients",
        )
        FinanceService().setup(
            actor=admin,
            writer_group_ids=(groups["reception"], groups["finance"]),
            price_manager_group_ids=(groups["finance"],),
            idempotency_key="finance",
        )
    with clinic.as_user(side.reception) as actor:
        patient = PatientService().create(actor=actor, data=PatientInput(full_name="Maria Aparecida da Silva"))
        charge = (
            FinanceService()
            .create_charge(
                actor=actor,
                patient_id=patient.sysid,
                items=(ChargeItemInput(description="Consulta", unit_amount=25000),),
                idempotency_key="charge",
            )
            .charge
        )
    with clinic.as_user(side.admin) as admin:
        OnlinePaymentsService().setup(
            actor=admin,
            writer_group_ids=(groups["reception"], groups["finance"]),
            idempotency_key="account",
            provider=provider,
        )
    return Ready(clinic, patient, charge)


@pytest.fixture
def ready(clinic):
    return build(clinic)
