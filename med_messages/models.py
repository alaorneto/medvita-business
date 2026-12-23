"""Tables of the Messages app: the message center (container) and the messages to patients.

The center is the app's only container; a message derives from it (``access_parent``). A message
keeps who it is for (the patient, by a ``PROTECT`` foreign key read only through ``PatientService``),
what it is (``kind``) and its situation, never the phone, the e-mail or the filled-in text: the contact
is read from Medvita Core when the message is decided and again when it is sent (``docs/spec.md``).
The templates and the reminder rules of each schedule (#88) derive from the center too, and so do the
campaigns (#129), whose messages are decided by the app's own marketing consent.

A clinic's notice (#184) is the one message that keeps its text: another app's words, which may hold
an access link. It stays ciphered (``AppSecretField``) only until the send, and is wiped after it.
"""

from __future__ import annotations

from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy

from skeleton.common.models import OrganizationRecord, SecuredRecord
from skeleton.service_api.app_secrets import AppSecretField


class MessageCenter(SecuredRecord):
    """The messages of the organization: one center per organization, made by the setup."""

    name = models.CharField(max_length=120)
    # The clinic's WhatsApp number at Meta (#88): identifiers, not secrets; the token is an app secret.
    whatsapp_phone_number_id = models.CharField(max_length=40, blank=True)
    whatsapp_business_account_id = models.CharField(max_length=40, blank=True)
    # Whether the token is stored, as the check job last found (#228): "" not looked yet, "stored" or
    # "missing". A page never reads a secret, so it shows this, never the token.
    whatsapp_token_state = models.CharField(max_length=12, blank=True)

    class Meta(SecuredRecord.Meta):
        ordering = ("created_at", "sysid")


class MessageTemplate(OrganizationRecord):
    """The text of a kind of message (#88): only the placeholders of ``services.PLACEHOLDERS``.

    The e-mail goes with the text filled in; the WhatsApp goes as the approved Meta template
    ``whatsapp_template``, with the placeholders as its variables, in the order they appear.
    """

    center = models.ForeignKey(MessageCenter, on_delete=models.PROTECT, related_name="+")
    kind = models.CharField(max_length=60)
    name = models.CharField(max_length=120)
    body = models.TextField(max_length=1000)
    whatsapp_template = models.CharField(max_length=120)
    immutable_fields = ("center_id", "kind")

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization", "kind", "name"),
                condition=Q(deleted_at__isnull=True),
                name="med_messages_one_template_name_per_kind",
            ),
        ]
        ordering = ("kind", "name", "sysid")


class ReminderRule(OrganizationRecord):
    """When a schedule reminds its appointments (#88): ``hours_before`` the start, with a template."""

    center = models.ForeignKey(MessageCenter, on_delete=models.PROTECT, related_name="+")
    schedule = models.ForeignKey("med_scheduling.Schedule", on_delete=models.PROTECT, related_name="+")
    hours_before = models.PositiveIntegerField()
    template = models.ForeignKey(MessageTemplate, on_delete=models.PROTECT, related_name="+")
    is_active = models.BooleanField(default=True)
    immutable_fields = ("center_id", "schedule_id", "hours_before")

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization", "schedule", "hours_before"),
                condition=Q(deleted_at__isnull=True),
                name="med_messages_one_rule_per_schedule_and_time",
            ),
            models.CheckConstraint(
                condition=Q(hours_before__gte=1, hours_before__lte=168), name="med_messages_rule_hours_range"
            ),
        ]
        ordering = ("schedule", "-hours_before", "sysid")


class SurveyRule(OrganizationRecord):
    """A schedule's satisfaction survey (#91): sent ``hours_after`` an appointment is completed, with a template."""

    center = models.ForeignKey(MessageCenter, on_delete=models.PROTECT, related_name="+")
    schedule = models.ForeignKey("med_scheduling.Schedule", on_delete=models.PROTECT, related_name="+")
    hours_after = models.PositiveIntegerField()
    template = models.ForeignKey(MessageTemplate, on_delete=models.PROTECT, related_name="+")
    is_active = models.BooleanField(default=True)
    immutable_fields = ("center_id", "schedule_id")

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization", "schedule"),
                condition=Q(deleted_at__isnull=True),
                name="med_messages_one_survey_per_schedule",
            ),
            models.CheckConstraint(
                condition=Q(hours_after__gte=1, hours_after__lte=72), name="med_messages_survey_hours_range"
            ),
        ]
        ordering = ("schedule", "sysid")


class Campaign(OrganizationRecord):
    """A campaign (#129): one template to a ready-made segment, at a time, to who consented to marketing.

    The segment is a code of ``services.SEGMENTS`` (registry and schedule data only, never the
    record), read when the campaign runs; ``inactive_months`` is the N of "inativos há N meses".
    The run goes a page of Medvita Core's list at a time (``cursor``); each patient gets one message.
    """

    class Status(models.TextChoices):
        SCHEDULED = "scheduled", gettext_lazy("Agendada")
        RUNNING = "running", gettext_lazy("Enviando")
        DONE = "done", gettext_lazy("Concluída")
        CANCELLED = "cancelled", gettext_lazy("Cancelada")

    center = models.ForeignKey(MessageCenter, on_delete=models.PROTECT, related_name="+")
    name = models.CharField(max_length=120)
    segment = models.CharField(max_length=20)
    inactive_months = models.PositiveSmallIntegerField(null=True, blank=True)
    template = models.ForeignKey(MessageTemplate, on_delete=models.PROTECT, related_name="+")
    send_at = models.DateTimeField()
    # The clinic's time zone when it was scheduled: the day of the segment is the send's day there.
    timezone = models.CharField(max_length=60)
    # The clinic's name, for the e-mail's subject: the campaign has no appointment to read it from.
    clinic_name = models.CharField(max_length=200, blank=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.SCHEDULED)
    # Where the run stopped in Medvita Core's list, and how many pages it read.
    cursor = models.CharField(max_length=500, blank=True)
    pages = models.PositiveIntegerField(default=0)
    immutable_fields = ("center_id", "segment", "inactive_months", "template_id", "send_at", "timezone")

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.CheckConstraint(
                condition=Q(segment__in=("birthday_day", "birthday_month", "inactive")),
                name="med_messages_campaign_segment",
            ),
            models.CheckConstraint(
                condition=(Q(segment="inactive") & Q(inactive_months__gte=1) & Q(inactive_months__lte=36))
                | (~Q(segment="inactive") & Q(inactive_months__isnull=True)),
                name="med_messages_campaign_months",
            ),
        ]
        ordering = ("-send_at", "sysid")


class Message(OrganizationRecord):
    """One message to a patient, decided by the channel and the contact consent of Medvita Core (#87)."""

    class Status(models.TextChoices):
        QUEUED = "queued", gettext_lazy("Na fila")
        BLOCKED = "blocked", gettext_lazy("Não enviada")
        SENT = "sent", gettext_lazy("Enviada")
        DELIVERED = "delivered", gettext_lazy("Entregue")
        READ = "read", gettext_lazy("Lida")
        FAILED = "failed", gettext_lazy("Falhou")
        CANCELLED = "cancelled", gettext_lazy("Cancelada")

    center = models.ForeignKey(MessageCenter, on_delete=models.PROTECT, related_name="+")
    patient = models.ForeignKey("med_patients.Patient", on_delete=models.PROTECT, related_name="+")
    # What the message is, as a code of the app's kinds (``med_messages.reminder``...).
    kind = models.CharField(max_length=60)
    # The consent purpose of Medvita Core the decision read (``med_patients.contact``).
    purpose = models.CharField(max_length=80)
    # The channel the patient prefers, when the message may go (``whatsapp``, ``email``, ``phone``).
    channel = models.CharField(max_length=20, blank=True)
    status = models.CharField(max_length=16, choices=Status.choices)
    # Why it does not go, as a code of ``CONTACT_REASONS`` of Medvita Core: never a name or a contact.
    reason = models.CharField(max_length=40, blank=True)
    # The record of another app the message is about (an appointment), by ``sysid`` only.
    subject_id = models.UUIDField(null=True, blank=True)
    idempotency_key = models.CharField(max_length=200)
    # The reminder (#88): the rule and template that made it, the start it announces and when it goes.
    rule = models.ForeignKey(ReminderRule, on_delete=models.PROTECT, related_name="+", null=True, blank=True)
    template = models.ForeignKey(MessageTemplate, on_delete=models.PROTECT, related_name="+", null=True, blank=True)
    subject_starts_at = models.DateTimeField(null=True, blank=True)
    send_at = models.DateTimeField(null=True, blank=True)
    # The send: when, the provider's id of the message and the attempts; the error is a code.
    sent_at = models.DateTimeField(null=True, blank=True)
    provider_id = models.CharField(max_length=120, blank=True)
    # What the provider said after the send (#92): delivered to the phone, read by the patient.
    delivered_at = models.DateTimeField(null=True, blank=True)
    read_at = models.DateTimeField(null=True, blank=True)
    attempts = models.PositiveIntegerField(default=0)
    last_error = models.CharField(max_length=40, blank=True)
    # The public link of the message (#89): only the core's link id, never the token.
    link_id = models.UUIDField(null=True, blank=True)
    answer = models.CharField(max_length=16, blank=True)
    answered_at = models.DateTimeField(null=True, blank=True)
    # The schedule's survey a satisfaction survey goes by (#91).
    survey_rule = models.ForeignKey(SurveyRule, on_delete=models.PROTECT, related_name="+", null=True, blank=True)
    # The waitlist entry a freed time is offered to (#90), in Medvita Core's scheduling.
    waitlist_entry_id = models.UUIDField(null=True, blank=True)
    # The campaign a marketing message belongs to (#129).
    campaign = models.ForeignKey(Campaign, on_delete=models.PROTECT, related_name="+", null=True, blank=True)
    # A clinic's notice (#184): the text another app asked for, ciphered and wiped after the send, and
    # its SHA-256, which tells a repeated request from another text under the same key.
    notice_text = AppSecretField(blank=True, default="")
    notice_digest = models.CharField(max_length=64, blank=True)
    immutable_fields = (
        "center_id",
        "patient_id",
        "kind",
        "purpose",
        "subject_id",
        "idempotency_key",
        "rule_id",
        "waitlist_entry_id",
        "survey_rule_id",
        "campaign_id",
        "template_id",
        "subject_starts_at",
    )

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization", "idempotency_key"),
                condition=Q(deleted_at__isnull=True),
                name="med_messages_one_message_per_key",
            ),
        ]
        indexes = [
            models.Index(fields=("organization", "patient", "created_at"), name="med_msg_patient"),
            models.Index(fields=("organization", "status"), name="med_msg_status"),
            models.Index(fields=("organization", "subject_id"), name="med_msg_subject"),
            models.Index(fields=("organization", "provider_id"), name="med_msg_provider"),
            models.Index(fields=("organization", "sent_at"), name="med_msg_sent"),
        ]
        ordering = ("-created_at", "sysid")


class SurveyResponse(OrganizationRecord):
    """The answer to a satisfaction survey (#91): a score from 0 to 10 and an optional comment, once per message.

    The comment is free text the patient wrote and may hold health data: it is a personal field.
    The schedule and the professional's name are kept as they were, for the report by professional.
    """

    center = models.ForeignKey(MessageCenter, on_delete=models.PROTECT, related_name="+")
    message = models.ForeignKey(Message, on_delete=models.PROTECT, related_name="+")
    schedule_id = models.UUIDField()
    professional_name = models.CharField(max_length=200)
    score = models.PositiveSmallIntegerField()
    comment = models.TextField(max_length=1000, blank=True)
    immutable_fields = ("center_id", "message_id", "schedule_id", "professional_name", "score", "comment")

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization", "message"),
                condition=Q(deleted_at__isnull=True),
                name="med_messages_one_answer_per_survey",
            ),
            models.CheckConstraint(condition=Q(score__lte=10), name="med_messages_survey_score_range"),
        ]
        indexes = [models.Index(fields=("organization", "created_at"), name="med_msg_survey_when")]
        ordering = ("-created_at", "sysid")


class Inbox(SecuredRecord):
    """The patients' conversations with the clinic (#120): one inbox per organization, made by its setup.

    A container of its own, apart from the center: the reception and the administration answer
    the conversations; the professionals who read the center's history do not read them.
    """

    name = models.CharField(max_length=120)
    # The booking assistant (#127): it offers the published times in the conversation. Off by default.
    booking_assistant = models.BooleanField(default=False)
    # The approved WhatsApp template (utility, no variables) that reopens a conversation after the
    # 24-hour window (#126): outside it, Meta takes only a template.
    reopen_template = models.CharField(max_length=120, blank=True)

    class Meta(SecuredRecord.Meta):
        ordering = ("created_at", "sysid")


class Conversation(OrganizationRecord):
    """The conversation of one WhatsApp number with the clinic (#125), with whom it is and who answers it.

    The number is the patient's personal data; the patient is the one Medvita Core recognizes by
    it (``recognize_phone``), or none. The assistant's step and offer (#127) are the last options
    sent, so a choice that comes back is checked against them.
    """

    class Status(models.TextChoices):
        OPEN = "open", gettext_lazy("Aberta")
        RESOLVED = "resolved", gettext_lazy("Resolvida")

    inbox = models.ForeignKey(Inbox, on_delete=models.PROTECT, related_name="+")
    # The number as WhatsApp sends it (digits with the country code); "" once past the retention.
    phone = models.CharField(max_length=20, blank=True)
    # The profile name the patient set in WhatsApp, as sent.
    contact_name = models.CharField(max_length=120, blank=True)
    patient_id = models.UUIDField(null=True, blank=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.OPEN)
    assignee = models.ForeignKey("sk_accounts.User", on_delete=models.PROTECT, related_name="+", null=True, blank=True)
    # The last message of the patient: the 24-hour window of free replies runs from it.
    last_inbound_at = models.DateTimeField(null=True, blank=True)
    last_message_at = models.DateTimeField()
    unread = models.PositiveIntegerField(default=0)
    # Since when the patient waits for a person of the clinic (#228): their first message without an
    # answer; empty once the clinic or the assistant answered, or the conversation was resolved.
    waiting_since = models.DateTimeField(null=True, blank=True)
    assistant_step = models.CharField(max_length=20, blank=True)
    assistant_offer = models.JSONField(default=list, blank=True)
    immutable_fields = ("inbox_id",)

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization", "phone"),
                condition=Q(deleted_at__isnull=True) & ~Q(phone=""),
                name="med_messages_one_conversation_per_phone",
            ),
            models.CheckConstraint(
                condition=Q(status__in=("open", "resolved")), name="med_messages_conversation_status"
            ),
        ]
        indexes = [
            models.Index(fields=("organization", "status", "last_message_at"), name="med_msg_conv_status"),
            models.Index(fields=("organization", "patient_id"), name="med_msg_conv_patient"),
        ]
        ordering = ("-last_message_at", "sysid")


class ConversationForward(SecuredRecord):
    """A conversation handed to one professional (#228), owned by who receives it.

    A private record of its own: the inbox's readers stay the same, and the recipient reads this
    conversation, and no other, while ``ended_at`` is empty. The forward ends when the conversation
    goes to someone else or back to the reception, never by being deleted. The notes are internal (the
    patient does not see them) and are wiped with the texts past the retention: ``note`` for who
    receives it, ``return_note`` for the reception when it comes back.
    """

    conversation = models.ForeignKey(Conversation, on_delete=models.PROTECT, related_name="+")
    forwarded_by = models.ForeignKey("sk_accounts.User", on_delete=models.PROTECT, related_name="+")
    forwarded_at = models.DateTimeField()
    note = models.CharField(max_length=500, blank=True)
    ended_at = models.DateTimeField(null=True, blank=True)
    # Given back to the reception, and not only passed on or taken over.
    returned = models.BooleanField(default=False)
    return_note = models.CharField(max_length=500, blank=True)
    immutable_fields = ("conversation_id", "forwarded_by_id", "forwarded_at")

    class Meta(SecuredRecord.Meta):
        constraints = SecuredRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization", "conversation"),
                condition=Q(deleted_at__isnull=True, ended_at__isnull=True),
                name="med_messages_one_live_forward",
            ),
        ]
        indexes = [models.Index(fields=("organization", "conversation", "forwarded_at"), name="med_msg_forward_conv")]
        ordering = ("-forwarded_at", "sysid")


class ConversationMessage(OrganizationRecord):
    """One message of a conversation (#125, #126): the patient's, an answer of the clinic or of the assistant.

    The text is what the patient or the clinic wrote and may hold health data: a personal field,
    wiped past the retention (``redacted_at``). A media is recorded by its kind; the file the
    patient sent (#211) is downloaded by a job and kept as the core's attachment of the message,
    removed with the text past the retention. The provider's id makes the receipt idempotent.
    """

    class Direction(models.TextChoices):
        INBOUND = "in", gettext_lazy("Recebida")
        OUTBOUND = "out", gettext_lazy("Enviada")

    class Kind(models.TextChoices):
        TEXT = "text", gettext_lazy("Texto")
        MEDIA = "media", gettext_lazy("Mídia")
        CHOICE = "choice", gettext_lazy("Escolha")
        TEMPLATE = "template", gettext_lazy("Modelo")
        ASSISTANT = "assistant", gettext_lazy("Assistente")

    class Status(models.TextChoices):
        RECEIVED = "received", gettext_lazy("Recebida")
        QUEUED = "queued", gettext_lazy("Na fila")
        SENT = "sent", gettext_lazy("Enviada")
        DELIVERED = "delivered", gettext_lazy("Entregue")
        READ = "read", gettext_lazy("Lida")
        FAILED = "failed", gettext_lazy("Falhou")

    conversation = models.ForeignKey(Conversation, on_delete=models.PROTECT, related_name="+")
    direction = models.CharField(max_length=4, choices=Direction.choices)
    kind = models.CharField(max_length=12, choices=Kind.choices)
    text = models.TextField(max_length=4096, blank=True)
    # The kind of a media the patient sent (image, audio, video, document, sticker, location, other).
    media_type = models.CharField(max_length=16, blank=True)
    # The option the patient chose in a list or a button (#127), as the app sent it.
    choice = models.CharField(max_length=40, blank=True)
    # Meta's id of the file the patient sent (#211), downloaded by the media job; "" past the retention.
    media_id = models.CharField(max_length=120, blank=True)
    # What became of that file, as a code of ``inbox.MEDIA_STATUSES``: never the provider's text.
    media_status = models.CharField(max_length=16, blank=True)
    # The core's attachment of the file, read only through ``FileService``.
    attachment_id = models.UUIDField(null=True, blank=True)
    # The options an assistant's message offered (#127): ``[[id, title, description], ...]``.
    options = models.JSONField(default=list, blank=True)
    status = models.CharField(max_length=12, choices=Status.choices)
    author = models.ForeignKey("sk_accounts.User", on_delete=models.PROTECT, related_name="+", null=True, blank=True)
    provider_id = models.CharField(max_length=120, blank=True)
    at = models.DateTimeField()
    sent_at = models.DateTimeField(null=True, blank=True)
    delivered_at = models.DateTimeField(null=True, blank=True)
    read_at = models.DateTimeField(null=True, blank=True)
    attempts = models.PositiveIntegerField(default=0)
    # Why a send failed, as a code of the backend's errors: never the provider's text.
    error = models.CharField(max_length=40, blank=True)
    idempotency_key = models.CharField(max_length=200, blank=True)
    redacted_at = models.DateTimeField(null=True, blank=True)
    immutable_fields = ("conversation_id", "direction", "kind", "author_id", "idempotency_key")

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization", "provider_id"),
                condition=Q(deleted_at__isnull=True) & ~Q(provider_id=""),
                name="med_messages_one_conversation_message_per_provider_id",
            ),
            models.UniqueConstraint(
                fields=("organization", "idempotency_key"),
                condition=Q(deleted_at__isnull=True) & ~Q(idempotency_key=""),
                name="med_messages_one_conversation_message_per_key",
            ),
            models.CheckConstraint(
                condition=Q(direction__in=("in", "out")), name="med_messages_conversation_direction"
            ),
        ]
        indexes = [
            models.Index(fields=("organization", "conversation", "at"), name="med_msg_conv_at"),
            models.Index(fields=("organization", "at"), name="med_msg_conv_msg_at"),
        ]
        ordering = ("at", "sysid")


class QuickReply(OrganizationRecord):
    """A ready answer of the inbox (#126): a title to find it and the text, which the attendant can change."""

    inbox = models.ForeignKey(Inbox, on_delete=models.PROTECT, related_name="+")
    title = models.CharField(max_length=60)
    text = models.TextField(max_length=1000)
    is_active = models.BooleanField(default=True)
    immutable_fields = ("inbox_id",)

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization", "title"),
                condition=Q(deleted_at__isnull=True),
                name="med_messages_one_quick_reply_per_title",
            ),
        ]
        ordering = ("title", "sysid")
