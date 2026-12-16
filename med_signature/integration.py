"""How the Digital signature app plugs in: its jobs, the meter, the expiry notice, the setup step and the account menu."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from django.utils.translation import gettext, gettext_lazy

APP_LABEL = "med_signature"


def setup_done(*, actor: Any) -> bool:
    from .service_api import SignatureService

    return SignatureService().is_set_up(actor=actor)


def reads_vault(*, actor: Any = None, **subject: Any) -> bool:
    """``visible`` of the account menu's "Assinatura digital": who reads the vault (one query, kept for the request)."""
    from skeleton.service_api import NotFound
    from skeleton.service_api.memo import request_memo

    from .service_api import SignatureService

    def read() -> bool:
        try:
            SignatureService().vault(actor=actor)
        except NotFound:
            return False
        return True

    return bool(request_memo("med_signature.reads_vault", "vault", read))


def expiry_link(user: Any, row: Any) -> str | None:
    """Where the expiry notice leads: the professional's page, or the clinic's settings for the A1."""
    from django.urls import reverse

    payload = getattr(row, "payload", None) or {}
    name = "med_signature:settings" if payload.get("kind") == "company" else "med_signature:mine"
    return reverse(name, args=(row.organization_id,))


def expiry_authorized(user: Any, notification: Any) -> bool:
    """Re-checked at fan-out: the person still reads the vault (the recipient was named by the sweep)."""
    from skeleton.service_api import NotFound

    from .service_api import SignatureService

    try:
        SignatureService().vault(actor=user)
    except NotFound:
        return False
    return True


def register_jobs() -> None:
    from skeleton.jobs.periodic import register_periodic
    from skeleton.jobs.registry import JobType, register_job_type
    from skeleton.service_api.billing import register_usage_meter

    from . import jobs
    from .service_api import EXCHANGE_JOB, METER, PREPARE_JOB, SIGN_DOCUMENT_JOB

    register_job_type(
        JobType(
            code=PREPARE_JOB,
            handler=jobs.prepare_job,
            payload_schema={"authorization_id": "uuid"},
            run_as="system",
            owner_app=APP_LABEL,
            max_attempts=3,
            backoff=5.0,
        )
    )
    register_job_type(
        JobType(
            code=EXCHANGE_JOB,
            handler=jobs.exchange_job,
            payload_schema={"authorization_id": "uuid"},
            run_as="system",
            owner_app=APP_LABEL,
            max_attempts=4,
            backoff=5.0,
        )
    )
    register_job_type(
        JobType(
            code=SIGN_DOCUMENT_JOB,
            handler=jobs.sign_document_job,
            payload_schema={"signature_id": "uuid"},
            run_as="actor",
            owner_app=APP_LABEL,
            max_attempts=4,
            backoff=10.0,
        )
    )
    register_job_type(JobType(code=jobs.SWEEP_JOB, handler=jobs.sweep_job, run_as="system", owner_app=APP_LABEL))
    register_periodic(jobs.SWEEP_JOB, jobs.SWEEP_JOB, every=timedelta(hours=1))
    register_usage_meter(METER, label=gettext_lazy("Assinaturas digitais"), unit_label=gettext_lazy("assinatura"))


def register_notifications() -> None:
    from skeleton.notifications.registry import NotificationField, NotificationType, register_notification_type

    from .jobs import EXPIRY_TYPE

    register_notification_type(
        NotificationType(
            code=EXPIRY_TYPE,
            label="Certificado digital perto de vencer",  # A plain string: the core inbox returns it as is.
            payload_fields=("kind", "days"),
            owner_app=APP_LABEL,
            open_url=expiry_link,
            authorize=expiry_authorized,
            description=gettext_lazy("Trinta dias antes de vencer um certificado em uso no cofre."),
            fields=(NotificationField("days", gettext_lazy("Dias para vencer"), kind="number"),),
            title=gettext_lazy("Certificado digital vence em {days} dias"),
            body=gettext_lazy("Renove o certificado no seu provedor para continuar assinando."),
        )
    )


def contributions() -> tuple[Any, ...]:
    from skeleton.system.slots import SlotContribution

    return (
        SlotContribution(
            slot="skeleton.user_menu",
            name="med_signature.mine",
            owner_app=APP_LABEL,
            label=gettext_lazy("Assinatura digital"),
            order=50,
            url_name="med_signature:mine",
            icon="security",
            table_key="med_signature.signaturevault",
            visible=reads_vault,
        ),
    )


def register_all() -> None:
    """Called in ``ready()``."""
    from applications.med_patients.service_api import SetupStep, register_setup_step
    from skeleton.system.slots import contribute

    register_jobs()
    register_notifications()
    register_setup_step(
        SetupStep("med_signature.vault", gettext("Assinatura digital"), "med_signature:setup", setup_done, 70)
    )
    for contribution in contributions():
        contribute(contribution)
