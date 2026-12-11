"""Rules of the Messages app that need no actor: the kinds of message and the decision of each one.

The decision is Medvita Core's: ``PatientService.contact_for`` says, for the contact purpose, whether a
notice may reach the patient and by which channel. This module only turns its answer into the
situation of a message, so that the same rule holds when a message is queued and when it is sent.
"""

from __future__ import annotations

from typing import Any

from django.utils.translation import gettext_lazy

# The consent purpose of Medvita Core for notices about the patient's own care (reminders,
# confirmations): the app has no purpose of its own for them (#87); marketing is #129's.
CONTACT_PURPOSE = "med_patients.contact"

# The kinds of message of the app, by code, with the label of the patient's history.
KINDS = {
    "med_messages.reminder": gettext_lazy("Lembrete da consulta"),
    "med_messages.confirmation": gettext_lazy("Confirmação da consulta"),
    "med_messages.cancellation": gettext_lazy("Cancelamento da consulta"),
    "med_messages.waitlist_offer": gettext_lazy("Vaga liberada"),
    "med_messages.survey": gettext_lazy("Pesquisa de satisfação"),
    "med_messages.return": gettext_lazy("Aviso de retorno"),
}

# Why a message does not go: the reasons of ``PatientContact`` (``CONTACT_REASONS`` of Medvita Core).
REASONS = {
    "anonymized": gettext_lazy("Paciente anonimizado"),
    "deceased": gettext_lazy("Paciente falecido"),
    "restricted": gettext_lazy("Tratamento restrito"),
    "no_consent": gettext_lazy("Sem consentimento de contato"),
    "guardian_required": gettext_lazy("Sem responsável legal"),
    "no_channel": gettext_lazy("Sem contato no canal preferido"),
}

CHANNELS = {
    "whatsapp": gettext_lazy("WhatsApp"),
    "email": gettext_lazy("E-mail"),
    "phone": gettext_lazy("Telefone"),
}


def decision(contact: Any) -> tuple[str, str, str]:
    """The ``(status, channel, reason)`` of a message from a ``PatientContact``: queued only when allowed."""
    from .models import Message

    if contact.allowed:
        return Message.Status.QUEUED, contact.channel, ""
    return Message.Status.BLOCKED, "", contact.reason or "no_consent"


def recheck(message: Any, contact: Any) -> bool:
    """Block a queued message the patient can no longer receive (a revoked consent); True when it changed.

    The send (#88) calls it again right before the provider: a consent revoked after the message was
    queued holds for it too.
    """
    from .models import Message

    if message.status != Message.Status.QUEUED:
        return False
    status, channel, reason = decision(contact)
    if status == Message.Status.QUEUED and channel == message.channel:
        return False
    if status == Message.Status.QUEUED:
        message.channel = channel
        message.save(update_fields={"channel"})
        return True
    message.status, message.reason = status, reason
    message.save(update_fields={"status", "reason"})
    return True
