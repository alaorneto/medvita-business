"""How the Messages app plugs into Medvita Core: the patient's tab, the data subject's report, the menu,
the notice of a forwarded conversation and the slot beside a conversation."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from django.utils.translation import gettext, gettext_lazy

APP_LABEL = "med_messages"


def reads_history(*, actor: Any, patient_id: UUID) -> bool:
    """``visible`` of the "Mensagens" tab: who reads the center and the patient (NotFound hides it)."""
    from .service_api import MessagesService

    MessagesService().patient_messages(actor=actor, patient_id=patient_id)
    return True


def patient_data(*, actor: Any, patient_id: UUID) -> tuple[tuple[str, str], ...]:
    """Section of the data subject's report: how many messages, by situation, and the survey answers."""
    from skeleton.service_api import NotFound

    from .models import Message
    from .service_api import MessagesService

    try:
        rows = MessagesService().patient_messages(actor=actor, patient_id=patient_id)
    except NotFound:
        return ()
    labels = dict(Message.Status.choices)
    counts: dict[str, int] = {}
    for row in rows:
        counts[row.status] = counts.get(row.status, 0) + 1
    lines = [
        (gettext("Mensagens: %(status)s") % {"status": labels[status]}, str(count))
        for status, count in sorted(counts.items())
    ]
    # The patient's own survey answers (#91), with the comment: the personal data they wrote.
    from django.utils import timezone

    from .models import SurveyResponse

    lines.extend(_conversation_lines(actor, patient_id))
    answers = SurveyResponse.objects.filter(message_id__in=[row.sysid for row in rows]).order_by("created_at")
    for answer in answers:
        day = timezone.localtime(answer.created_at).strftime("%d/%m/%Y")
        text = gettext("nota %(score)s") % {"score": answer.score}
        if answer.comment:
            text = f"{text}; {answer.comment}"
        lines.append((gettext("Pesquisa de satisfação de %(day)s") % {"day": day}, text))
    return tuple(lines)


def _conversation_lines(actor: Any, patient_id: UUID) -> list[tuple[str, str]]:
    """The conversations with the clinic (#125) tied to the patient: the number and how many messages."""
    from skeleton.service_api import NotFound

    from .models import ConversationMessage
    from .service_api import InboxService

    try:
        found = InboxService().patient_conversations(actor=actor, patient_id=patient_id)
    except NotFound:
        return []
    lines = []
    for item in found:
        count = ConversationMessage.objects.filter(conversation_id=item.sysid).count()
        lines.append((gettext("Conversa pelo WhatsApp com %(phone)s") % {"phone": item.phone}, str(count)))
    return lines


def appointment_panel(*, actor: Any, appointment_id: UUID, request: Any = None) -> dict[str, Any]:
    """The "Mensagens" panel of the appointment page (#92): each message about it and what the provider said."""
    from .service_api import MessagesService
    from .views import _row

    return {
        "rows": [
            _row(item) for item in MessagesService().appointment_messages(actor=actor, appointment_id=appointment_id)
        ]
    }


def reads_appointment(*, actor: Any, appointment_id: UUID) -> bool:
    """``visible`` of the panel: who reads the center and the appointment, when a message is about it."""
    from skeleton.service_api import NotFound

    from .service_api import MessagesService

    try:
        return bool(MessagesService().appointment_messages(actor=actor, appointment_id=appointment_id))
    except NotFound:
        return False


def contributions() -> tuple[Any, ...]:
    from skeleton.system.slots import SlotContribution

    from . import menu

    return (
        SlotContribution(
            slot="med_patients.home_pending",
            name="med_messages.home_waiting",
            owner_app=APP_LABEL,
            label=gettext("Conversas sem resposta"),
            order=220,
            visible=menu.answers_patients,
            context=menu.waiting_rows,
            template="skeleton/web/components/action-list.html",
        ),
        SlotContribution(
            slot="med_scheduling.appointment_panels",
            name="med_messages.appointment_panel",
            owner_app=APP_LABEL,
            label=gettext("Mensagens"),
            order=60,
            context=appointment_panel,
            visible=reads_appointment,
            template="med_messages/appointment_panel.html",
        ),
        SlotContribution(
            slot="med_patients.tabs",
            name="med_messages.history_tab",
            owner_app=APP_LABEL,
            label=gettext("Mensagens"),
            order=60,
            visible=reads_history,
            url_name="med_messages:patient",
        ),
    )


def register_reminders() -> None:
    """The reminders (#88): the schedule's events plan them, a job sends each one, the meters count them."""
    from skeleton.events.registry import register_consumer
    from skeleton.jobs.registry import JobType, register_job_type
    from skeleton.service_api.billing import register_usage_meter

    from . import reminders

    for event in ("med_scheduling.appointment_booked", "med_scheduling.appointment_rescheduled"):
        register_consumer(
            event,
            f"med_messages.plan_on_{event.split('_', 2)[-1]}",
            reminders.on_appointment_changed,
            owner_app=APP_LABEL,
        )
    register_consumer(
        "med_scheduling.appointment_cancelled",
        "med_messages.cancel_on_cancelled",
        reminders.on_appointment_cancelled,
        owner_app=APP_LABEL,
    )
    register_job_type(
        JobType(
            code=reminders.SEND_JOB,
            handler=reminders.send_job,
            payload_schema={"message_id": "uuid"},
            run_as="system",
            owner_app=APP_LABEL,
            queue="default",
        )
    )
    meters = (
        ("whatsapp_utility", gettext_lazy("WhatsApp: mensagens de utilidade")),
        ("whatsapp_marketing", gettext_lazy("WhatsApp: mensagens de marketing")),
        ("email", gettext_lazy("E-mails aos pacientes")),
        ("sms", gettext_lazy("SMS aos pacientes")),
    )
    for code, label in meters:
        register_usage_meter(f"med_messages.{code}", label=label, unit_label=gettext_lazy("mensagem"))


def register_answers() -> None:
    """The messages' links: a reminder's (#89) calls ``answers.answer``, a waitlist offer's (#90) ``answers.offer``."""
    from skeleton.service_api.public_links import register_public_link

    from . import answers, reminders

    register_public_link(f"{APP_LABEL}.{reminders.ANSWER_SCOPE}", answers.answer)
    register_public_link(f"{APP_LABEL}.{reminders.OFFER_SCOPE}", answers.offer)
    register_public_link(f"{APP_LABEL}.{reminders.SURVEY_SCOPE}", answers.survey)
    register_public_link(f"{APP_LABEL}.{reminders.UNSUBSCRIBE_SCOPE}", answers.unsubscribe)


def register_surveys() -> None:
    """The satisfaction survey (#91): the completion of an appointment queues it."""
    from skeleton.events.registry import register_consumer

    from . import surveys

    register_consumer(
        "med_scheduling.appointment_completed",
        "med_messages.survey_on_completed",
        surveys.on_appointment_completed,
        owner_app=APP_LABEL,
    )


def register_waitlist() -> None:
    """The freed time offered to the waitlist (#90): the cancellation offers it, a job passes it on."""
    from skeleton.events.registry import register_consumer
    from skeleton.jobs.registry import JobType, register_job_type

    from . import waitlist

    register_consumer(
        "med_scheduling.appointment_cancelled",
        "med_messages.offer_on_cancelled",
        waitlist.on_appointment_cancelled,
        owner_app=APP_LABEL,
    )
    register_job_type(
        JobType(
            code=waitlist.OFFER_JOB,
            handler=waitlist.offer_next_job,
            payload_schema={"message_id": "uuid"},
            run_as="system",
            owner_app=APP_LABEL,
            queue="default",
        )
    )


def register_returns() -> None:
    """The return notice (#128): a return asked for by the physician is told to the patient on its day."""
    from skeleton.events.registry import register_consumer

    from . import returns

    register_consumer(
        "med_scheduling.return_requested",
        "med_messages.notice_on_return",
        returns.on_return_requested,
        owner_app=APP_LABEL,
    )


def register_campaigns() -> None:
    """The campaigns (#129): the app's own marketing consent purpose and the job that runs each campaign."""
    from applications.med_patients.service_api import ConsentPurpose, register_consent_purpose
    from skeleton.jobs.registry import JobType, register_job_type

    from . import campaigns, services

    register_consent_purpose(
        ConsentPurpose(
            code=services.MARKETING_PURPOSE,
            label=gettext_lazy("Campanhas da clínica"),
            description=gettext_lazy(
                "Mensagens de divulgação, como aniversário e convite para voltar, pelo WhatsApp ou e-mail. "
                "Cada mensagem traz o link para não receber mais."
            ),
        )
    )
    register_job_type(
        JobType(
            code=campaigns.RUN_JOB,
            handler=campaigns.run_job,
            payload_schema={"campaign_id": "uuid"},
            run_as="system",
            owner_app=APP_LABEL,
            queue="default",
        )
    )


FORWARD_NOTICE = "med_messages.conversation_forwarded"
CONVERSATION_PANELS = "med_messages.conversation_panels"


def _live_forward(user: Any, value: object) -> Any:
    """The forward of a notice, while the person still has it and may still answer it."""
    from skeleton.access.policies import authorized_queryset

    from .models import ConversationForward

    try:
        pk = UUID(str(value))
    except ValueError:
        return None
    rows = authorized_queryset(ConversationForward, user=user, action="read")
    return rows.filter(pk=pk, owner_id=user.pk, ended_at__isnull=True).first()


def forward_link(user: Any, row: Any) -> str | None:
    """Where the notice leads: the conversation, or nowhere once it went back or to someone else."""
    from django.core.exceptions import PermissionDenied
    from django.urls import reverse

    try:
        forward = _live_forward(user, row.payload.get("forward"))
    except PermissionDenied:
        return None
    if forward is None:
        return None
    return reverse("med_messages:conversation", args=(row.organization_id, forward.conversation_id))


def forward_authorized(user: Any, notification: Any) -> bool:
    """Re-checked at fan-out: the conversation is still with who the notice is for."""
    from django.core.exceptions import PermissionDenied

    try:
        return _live_forward(user, notification.payload.get("forward")) is not None
    except PermissionDenied:
        return False


def notify_forward(*, actor: Any, row: Any) -> None:
    """Tell the professional of a conversation forwarded to them (#228): never the patient, the number or the note."""
    from skeleton.service_api.notifications import NotificationService, Recipients

    NotificationService().notify(
        actor=actor,
        type_code=FORWARD_NOTICE,
        recipients=Recipients(users=(row.owner,)),
        payload=(("forward", str(row.pk)),),
        dedupe_key=f"{FORWARD_NOTICE}:{row.pk}",
    )


def register_forwards() -> None:
    """The notice of a forwarded conversation and the slot beside a conversation (#228)."""
    from skeleton.notifications.registry import NotificationType, register_notification_type
    from skeleton.system.slots import Slot, declare_slot

    register_notification_type(
        NotificationType(
            code=FORWARD_NOTICE,
            label="Conversa encaminhada para você",  # A plain string: the core inbox returns it as is.
            payload_fields=("forward",),
            owner_app=APP_LABEL,
            open_url=forward_link,
            authorize=forward_authorized,
            description=gettext_lazy("Quando alguém da clínica encaminha a você a conversa de um paciente."),
            title=gettext_lazy("Conversa encaminhada para você"),
            body=gettext_lazy("Um paciente espera sua resposta em Mensagens."),
        )
    )
    declare_slot(
        Slot(
            name=CONVERSATION_PANELS,
            owner_app=APP_LABEL,
            kind="panel",
            subject=("patient_id",),
            label=gettext_lazy("Painéis da conversa"),
            description=gettext_lazy(
                "Painéis de outras apps ao lado da conversa com um paciente, como o plano alimentar vigente. Cada um "
                "autoriza a leitura do paciente pelo próprio serviço."
            ),
            audience="member",
            limit=4,
        )
    )


def register_deliveries() -> None:
    """The delivery of each message (#92): Meta's webhook, its verifier and the job that applies each call.

    And the check of the clinic's WhatsApp (#228): once a day, and when the settings ask for it.
    """
    from datetime import timedelta

    from skeleton.jobs.periodic import register_periodic
    from skeleton.jobs.registry import JobType, register_job_type
    from skeleton.service_api.inbound_webhooks import register_inbound_webhook

    from . import deliveries
    from .backends.whatsapp import WebhookVerifier

    register_job_type(
        JobType(
            code=deliveries.STATUS_JOB,
            handler=deliveries.status_job,
            payload_schema={"delivery_id": "uuid"},
            run_as="system",
            owner_app=APP_LABEL,
            queue="default",
        )
    )
    register_job_type(
        JobType(
            code=deliveries.CHECK_JOB,
            handler=deliveries.check_job,
            run_as="system",
            owner_app=APP_LABEL,
            queue="default",
        )
    )
    register_periodic(deliveries.CHECK_JOB, deliveries.CHECK_JOB, every=timedelta(days=1))
    register_inbound_webhook(f"{APP_LABEL}.{deliveries.WEBHOOK_CODE}", WebhookVerifier(), deliveries.STATUS_JOB)


def register_inbox() -> None:
    """The patients' conversations (#120): the send of the answers, the media, the retention and the vocabulary."""
    from datetime import timedelta

    from skeleton.jobs.periodic import register_periodic
    from skeleton.jobs.registry import JobType, register_job_type
    from skeleton.web.vocabulary import register_status

    from . import inbox

    register_job_type(
        JobType(
            code=inbox.SEND_JOB,
            handler=inbox.send_job,
            payload_schema={"message_id": "uuid"},
            run_as="system",
            owner_app=APP_LABEL,
            queue="default",
        )
    )
    register_job_type(
        JobType(
            code=inbox.MEDIA_JOB,
            handler=inbox.media_job,
            payload_schema={"message_id": "uuid"},
            run_as="system",
            owner_app=APP_LABEL,
            queue="default",
        )
    )
    register_job_type(
        JobType(code=inbox.RETENTION_JOB, handler=inbox.retention_job, run_as="system", owner_app=APP_LABEL)
    )
    register_periodic(inbox.RETENTION_JOB, inbox.RETENTION_JOB, every=timedelta(days=1))
    register_status(
        CONVERSATION_DOMAIN,
        {"open": (gettext_lazy("Aberta"), "brand"), "resolved": (gettext_lazy("Resolvida"), "neutral")},
    )
    register_status(
        ANSWER_DOMAIN,
        {
            "queued": (gettext_lazy("Na fila"), "neutral"),
            "sent": (gettext_lazy("Enviada"), "brand"),
            "delivered": (gettext_lazy("Entregue"), "success"),
            "read": (gettext_lazy("Lida"), "success"),
            "failed": (gettext_lazy("Falhou"), "danger"),
        },
    )
    register_status(
        MEDIA_DOMAIN,
        {
            "pending": (gettext_lazy("Chegando"), "neutral"),
            "stored": (gettext_lazy("Guardado"), "success"),
            "too_large": (gettext_lazy("Grande demais"), "warning"),
            "unsupported": (gettext_lazy("Tipo não guardado"), "warning"),
            "quota_exceeded": (gettext_lazy("Sem espaço"), "danger"),
            "failed": (gettext_lazy("Não baixado"), "danger"),
            "removed": (gettext_lazy("Apagado"), "neutral"),
        },
    )


CONVERSATION_DOMAIN = "med_messages.conversation"
ANSWER_DOMAIN = "med_messages.conversation_answer"
MEDIA_DOMAIN = "med_messages.conversation_media"


def register_all() -> None:
    """Called in ``ready()``: the reminders, the notices of other apps (#184), the data subject's section, the
    patient's tab, the menu and the forwards. The clinic setup assistant has no step of this app (#228): the
    messages are optional and turned on in Configurações › Mensagens e portal."""
    from applications.med_patients.service_api import register_patient_data_provider
    from skeleton.system.slots import contribute

    from . import marks, menu, notices

    register_reminders()
    register_answers()
    register_waitlist()
    register_surveys()
    register_deliveries()
    register_returns()
    register_campaigns()
    register_inbox()
    register_forwards()
    menu.register_menu()
    notices.register()
    marks.register()
    register_patient_data_provider("med_messages.messages", patient_data)
    for contribution in contributions():
        contribute(contribution)
