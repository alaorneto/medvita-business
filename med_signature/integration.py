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
    """Re-checked at fan-out: the person still reads the vault (the recipient was named by the sweep).

    The fan-out runs in system context of the organization, where a service method with the
    person as actor finds no vault (#199): the access policy is checked directly.
    """
    from skeleton.access.policies import authorized_queryset

    from .models import SignatureVault

    return authorized_queryset(SignatureVault, user=user, action="read").exists()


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


# Why the author cannot sign the record yet (#160, #97), as the panel says it; ``RECORD_STATES`` adds what
# depends on the record (its PDF, its replacement).
SIGNING_STATES = {
    "no_account": gettext_lazy("Ligue a sua conta de certificado em nuvem para assinar."),
    "certificate_inactive": gettext_lazy("A sua conta de certificado em nuvem não está ativa. Autorize de novo."),
    "certificate_expired": gettext_lazy("O seu certificado venceu. Renove-o no provedor para assinar."),
    "certificate_not_yet_valid": gettext_lazy("O seu certificado ainda não começou a valer."),
    "authorization_required": gettext_lazy("Autorize uma sessão de assinatura no provedor para assinar."),
}
RECORD_STATES = {
    "report": {
        **SIGNING_STATES,
        "no_pdf": gettext_lazy("Gere o PDF do laudo para assinar."),
        "replaced": gettext_lazy("Este laudo foi substituído por uma retificação e não é mais assinado."),
        "already_signed": gettext_lazy("Você já assinou este laudo."),
    },
    "encounter": {
        **SIGNING_STATES,
        "no_pdf": gettext_lazy("Gere o PDF do atendimento para assinar."),
        "already_signed": gettext_lazy("Você já assinou este atendimento."),
    },
    "document": {
        **SIGNING_STATES,
        "no_pdf": gettext_lazy("Gere o PDF do documento para assinar."),
        "replaced": gettext_lazy("Este documento foi substituído e não é mais assinado."),
        "already_signed": gettext_lazy("Você já assinou este documento."),
    },
}
# What the panel of each record says to its author before the first signature, and where it downloads
# the signed PDF and asks the signature (URL names, with the organization, the record and the PDF).
RECORD_PANELS = {
    "report": {
        "unsigned": gettext_lazy("Este laudo ainda não foi assinado com certificado ICP-Brasil."),
        "download": "med_records:report_pdf_download",
        "sign": "med_signature:report_sign",
    },
    "encounter": {
        "unsigned": gettext_lazy("Este atendimento ainda não foi assinado com certificado ICP-Brasil."),
        "download": "med_records:encounter_pdf_download",
        "sign": "med_signature:encounter_sign",
    },
    "document": {
        "unsigned": gettext_lazy("Este documento ainda não foi assinado com certificado ICP-Brasil."),
        "download": "med_records:document_pdf_download",
        "sign": "med_signature:document_sign",
    },
}
# Why a signature failed, as the panel says it.
SIGNATURE_ERRORS = {
    "authorization_required": gettext_lazy("o provedor recusou a sessão; autorize de novo"),
    "certificate_expired": gettext_lazy("o certificado venceu; renove-o no provedor"),
    "certificate_inactive": gettext_lazy("a conta não está ativa; autorize de novo"),
    "certificate_not_yet_valid": gettext_lazy("o certificado ainda não vale"),
    "document_changed": gettext_lazy("o PDF não confere mais com o selo; gere outro PDF e assine de novo"),
    "document_unavailable": gettext_lazy("o PDF não está disponível; gere outro PDF e assine de novo"),
    "quota_exceeded": gettext_lazy("a cota de assinaturas acabou; fale com quem administra a clínica"),
    "not_pdf": gettext_lazy("o arquivo não é um PDF; gere outro PDF e assine de novo"),
    "timed_out": gettext_lazy("o provedor não respondeu a tempo; assine de novo"),
}
# The states of a document signature in the base's five tones.
SIGNATURE_STATUS = "med_signature.document_signature"


def _panel(actor: Any, situation: Any) -> dict[str, Any] | None:
    """What the panel of a sealed record shows (#160, #97): the author signs it; whoever reads it sees the signatures.

    The record's page already requires reading the clinical archive; the service reads the record again
    through ``RecordsService``. Someone who is not the author sees the panel only when there is a
    signature to show.
    """
    if not situation.author and not situation.signatures:
        return None
    rows = [
        {
            "item": item,
            "mine": item.requested_by == actor.pk,
            "reason": SIGNATURE_ERRORS.get(item.error, item.error) if item.status == "failed" else "",
        }
        for item in situation.signatures
    ]
    return {
        "signing": situation,
        "rows": rows,
        "status_domain": SIGNATURE_STATUS,
        "explanation": RECORD_STATES[situation.kind].get(situation.state, ""),
        "account": situation.state in ("no_account", "certificate_inactive", "authorization_required"),
        **RECORD_PANELS[situation.kind],
    }


def report_panel(*, actor: Any, report_id: Any, request: Any = None) -> dict[str, Any] | None:
    """Panel of the issued exam report (#160)."""
    from .service_api import SignatureService

    return _panel(actor, SignatureService().report_signing(actor=actor, report_id=report_id))


def encounter_panel(*, actor: Any, encounter_id: Any, request: Any = None) -> dict[str, Any] | None:
    """Panel of the signed encounter (#97)."""
    from .service_api import SignatureService

    return _panel(actor, SignatureService().encounter_signing(actor=actor, encounter_id=encounter_id))


def document_panel(*, actor: Any, document_id: Any, request: Any = None) -> dict[str, Any] | None:
    """Panel of the issued clinical document (#97)."""
    from .service_api import SignatureService

    return _panel(actor, SignatureService().document_signing(actor=actor, document_id=document_id))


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
        SlotContribution(
            slot="med_records.report_panels",
            name="med_signature.report",
            owner_app=APP_LABEL,
            label=gettext_lazy("Assinatura digital"),
            order=40,
            context=report_panel,
            template="med_signature/_record_panel.html",
        ),
        SlotContribution(
            slot="med_records.encounter_panels",
            name="med_signature.encounter",
            owner_app=APP_LABEL,
            label=gettext_lazy("Assinatura digital"),
            order=40,
            context=encounter_panel,
            template="med_signature/_record_panel.html",
        ),
        SlotContribution(
            slot="med_records.document_panels",
            name="med_signature.document",
            owner_app=APP_LABEL,
            label=gettext_lazy("Assinatura digital"),
            order=40,
            context=document_panel,
            template="med_signature/_record_panel.html",
        ),
    )


def register_all() -> None:
    """Called in ``ready()``."""
    from applications.med_patients.service_api import SetupStep, register_setup_step
    from skeleton.system.slots import contribute

    register_jobs()
    register_notifications()
    from skeleton.service_api.public_links import register_public_link

    from . import verification

    register_public_link(verification.QUALIFIED_SCOPE, verification.page)
    from skeleton.web.vocabulary import register_status

    register_status(
        SIGNATURE_STATUS,
        {
            "pending": (gettext_lazy("Assinando"), "brand"),
            "signed": (gettext_lazy("Assinado"), "success"),
            "failed": (gettext_lazy("Não assinado"), "danger"),
        },
    )
    register_setup_step(
        SetupStep(
            "med_signature.vault",
            gettext("Assinatura digital"),
            "med_signature:setup",
            setup_done,
            70,
            description=gettext_lazy(
                "O certificado que assina os documentos do prontuário e a nota fiscal da clínica."
            ),
        )
    )
    for contribution in contributions():
        contribute(contribution)
