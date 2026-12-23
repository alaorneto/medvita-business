"""The Messages app: messages to patients by the channel and the contact consent of Medvita Core."""

from __future__ import annotations

from django.apps import AppConfig


class MedMessagesConfig(AppConfig):
    name = __package__
    label = "med_messages"
    verbose_name = "Mensagens"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self) -> None:
        from pathlib import Path

        from django.utils.translation import gettext_lazy

        from skeleton.system.app_registry import AppManifest, register_app
        from skeleton.system.registry import AttachmentPolicy, TableSpec, register

        from .inbox import MEDIA_MAX_BYTES, MEDIA_TYPES
        from .integration import register_all
        from .models import (
            Campaign,
            Conversation,
            ConversationForward,
            ConversationMessage,
            Inbox,
            Message,
            MessageCenter,
            MessageTemplate,
            QuickReply,
            ReminderRule,
            SurveyResponse,
            SurveyRule,
        )

        register_app(AppManifest.from_json(Path(self.path) / "manifest.json", app_config=self))
        register(
            TableSpec(
                model=MessageCenter,
                description=gettext_lazy("A central das mensagens aos pacientes da organização."),
                label=gettext_lazy("Central de mensagens"),
                read_fields=("name", "owner", "visibility", "whatsapp_phone_number_id", "whatsapp_business_account_id"),
                write_fields=(),
                expose_api=True,
            )
        )
        register(
            TableSpec(
                model=MessageTemplate,
                description=gettext_lazy("Textos das mensagens, só com data, hora, local e profissional."),
                read_fields=("center", "kind", "name", "body", "whatsapp_template"),
                access_parent="center",
            )
        )
        register(
            TableSpec(
                model=ReminderRule,
                description=gettext_lazy("Quando cada agenda lembra as consultas, e com qual modelo."),
                read_fields=("center", "schedule", "hours_before", "template", "is_active"),
                access_parent="center",
            )
        )
        register(
            TableSpec(
                model=Message,
                description=gettext_lazy("Mensagens aos pacientes e a situação de cada uma, sem contato nem texto."),
                read_fields=(
                    "center",
                    "patient",
                    "kind",
                    "purpose",
                    "channel",
                    "status",
                    "reason",
                    "subject_id",
                    "rule",
                    "template",
                    "subject_starts_at",
                    "send_at",
                    "sent_at",
                    "attempts",
                    "answer",
                    "answered_at",
                    "last_error",
                    "campaign",
                ),
                sensitive_fields=("notice_text", "notice_digest"),
                access_parent="center",
            )
        )
        register(
            TableSpec(
                model=SurveyRule,
                description=gettext_lazy("A pesquisa de satisfação de cada agenda, e quando ela sai."),
                read_fields=("center", "schedule", "hours_after", "template", "is_active"),
                access_parent="center",
            )
        )
        register(
            TableSpec(
                model=SurveyResponse,
                description=gettext_lazy("Respostas da pesquisa de satisfação: nota de 0 a 10 e comentário."),
                read_fields=("center", "message", "schedule_id", "professional_name", "score", "comment"),
                personal_fields=("comment",),
                access_parent="center",
            )
        )
        register(
            TableSpec(
                model=Campaign,
                description=gettext_lazy("Campanhas a segmentos prontos, só a quem consentiu com marketing."),
                read_fields=(
                    "center",
                    "name",
                    "segment",
                    "inactive_months",
                    "template",
                    "send_at",
                    "status",
                ),
                access_parent="center",
            )
        )
        register(
            TableSpec(
                model=Inbox,
                description=gettext_lazy("A caixa das conversas dos pacientes com a clínica pelo WhatsApp."),
                label=gettext_lazy("Conversas"),
                read_fields=("name", "owner", "visibility", "booking_assistant", "reopen_template"),
                write_fields=(),
                expose_api=True,
            )
        )
        register(
            TableSpec(
                model=Conversation,
                description=gettext_lazy("A conversa de cada número com a clínica, o paciente e quem responde."),
                read_fields=(
                    "inbox",
                    "phone",
                    "contact_name",
                    "patient_id",
                    "status",
                    "assignee",
                    "last_inbound_at",
                    "last_message_at",
                    "unread",
                    "waiting_since",
                ),
                personal_fields=("phone", "contact_name"),
                access_parent="inbox",
            )
        )
        register(
            TableSpec(
                model=ConversationForward,
                description=gettext_lazy("As conversas encaminhadas a um profissional, cada uma só a quem a recebeu."),
                label=gettext_lazy("Conversas encaminhadas"),
                # The notes are the clinic's own: only the conversation's page shows them.
                read_fields=("owner", "visibility", "forwarded_at", "ended_at"),
                write_fields=(),
                personal_fields=("note", "return_note"),
                expose_api=True,
            )
        )
        register(
            TableSpec(
                model=ConversationMessage,
                description=gettext_lazy("As mensagens de cada conversa, recebidas e enviadas, com a situação."),
                read_fields=(
                    "conversation",
                    "direction",
                    "kind",
                    "text",
                    "media_type",
                    "media_status",
                    "status",
                    "author",
                    "at",
                    "sent_at",
                    "delivered_at",
                    "read_at",
                    "error",
                ),
                personal_fields=("text",),
                access_parent="conversation",
                # The file the patient sent (#211), attached by the media job: read by who reads the inbox.
                attachments=AttachmentPolicy(max_bytes=MEDIA_MAX_BYTES, types=MEDIA_TYPES),
            )
        )
        register(
            TableSpec(
                model=QuickReply,
                description=gettext_lazy("As respostas prontas da caixa de conversas."),
                read_fields=("inbox", "title", "text", "is_active"),
                access_parent="inbox",
            )
        )
        register_all()
