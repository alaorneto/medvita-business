"""What the lists of the agenda say of a message (#228): the reminder at the reception, the offer at the waitlist.

Medvita Core's scheduling asks once for the whole list (``register_row_marks``) and draws the words; the
service of this app authorizes. The words never say what the appointment is.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from uuid import UUID

from django.utils import timezone
from django.utils.translation import gettext, gettext_lazy

# The patient, not the clinic, is the reason these do not go: nothing to fix before calling them.
REFUSED = frozenset({"no_consent", "restricted"})
REMINDER = {
    "queued": (gettext_lazy("Ainda não saiu"), "neutral"),
    "sent": (gettext_lazy("Enviado"), "neutral"),
    "delivered": (gettext_lazy("Entregue"), "neutral"),
    "read": (gettext_lazy("Lido, sem resposta"), "warning"),
    "blocked": (gettext_lazy("Não enviado"), "danger"),
    "failed": (gettext_lazy("Não entregue"), "danger"),
}


def reminder_words(state: Any) -> tuple[str, str] | None:
    """The text and the tone of a reminder; None for a state the list has nothing to say of."""
    if state.answer:
        return gettext("Respondido"), "success"
    if state.status == "blocked" and state.reason in REFUSED:
        return gettext("Não aceita mensagem"), "neutral"
    found = REMINDER.get(state.status)
    return (str(found[0]), found[1]) if found else None


def offer_words(state: Any) -> tuple[str, str] | None:
    """The text and the tone of an offer; the hour when it went today, the day when it did not."""
    if state.answer:
        return (gettext("Não quis o horário"), "neutral") if state.answer == "declined" else None
    if state.status == "blocked" and state.reason in REFUSED:
        return gettext("Não aceita mensagem"), "neutral"
    if state.status in ("blocked", "failed"):
        return gettext("Oferta não entregue"), "danger"
    if state.at is None:
        return gettext("Oferta na fila"), "neutral"
    local = timezone.localtime(state.at)
    if local.date() == timezone.localdate():
        return gettext("Recebeu a oferta às %(hour)s") % {"hour": local.strftime("%H:%M")}, "info"
    return gettext("Recebeu a oferta em %(day)s") % {"day": local.strftime("%d/%m")}, "info"


def _marks(states: Any, words: Any, kind: str) -> Mapping[UUID, Any]:
    from applications.med_scheduling.service_api import RowMark

    said = ((state.row_id, words(state)) for state in states)
    return {row_id: RowMark(kind, found[0], found[1]) for row_id, found in said if found}


def reminder_marks(*, actor: Any, ids: tuple[UUID, ...]) -> Mapping[UUID, Any]:
    from .service_api import MessagesService

    states = MessagesService().reminder_states(actor=actor, appointment_ids=ids)
    return _marks(states, reminder_words, "reminder")


def offer_marks(*, actor: Any, ids: tuple[UUID, ...]) -> Mapping[UUID, Any]:
    from .service_api import MessagesService

    return _marks(MessagesService().offer_states(actor=actor, entry_ids=ids), offer_words, "info")


def register() -> None:
    from applications.med_scheduling.service_api import register_row_marks

    register_row_marks("med_messages.reminder", reminder_marks)
    register_row_marks("med_messages.offer", offer_marks, rows="waitlist")
