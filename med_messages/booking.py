"""The booking assistant of the inbox (#127): the patient books or moves an appointment in the conversation.

It answers only in an inbox with the assistant on, in a conversation nobody took. It offers, as
buttons and lists of WhatsApp, what Medvita Core publishes for online booking
(``SchedulingService.public_schedules`` and ``public_slots``); the booking and the move go always
through the schedule (``book_by_patient`` and ``reschedule_by_patient``), in ``system_context``.
A number tied to no patient books nothing: the conversation goes to the reception.

Each offer is kept in the conversation (``assistant_offer``), and a choice is read only against
the last one sent: an old button, or a text in the middle of a step, passes the conversation to an
attendant ("na dúvida, um atendente assume"). The step is the conversation's ``assistant_step``:
"" (nothing pending), ``menu``, ``schedule``, ``slot``, ``appointment``, ``move_slot`` or
``handoff`` (the reception answers until the conversation is resolved).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from django.utils import timezone
from django.utils.translation import gettext

from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound

from .models import Conversation, ConversationMessage

BOOK, MOVE, HUMAN = "a:book", "a:move", "a:human"
# How far the slots are looked for, and how many go in one list (WhatsApp's limit is 10 rows).
SLOT_DAYS = 14
OPTIONS = 10
WEEKDAYS = ("seg", "ter", "qua", "qui", "sex", "sáb", "dom")


def _say(conversation: Conversation, text: str, options: tuple[tuple[str, str, str], ...] = ()) -> None:
    from .inbox import queue

    queue(conversation, kind=ConversationMessage.Kind.ASSISTANT, text=text, options=options)


def _step(conversation: Conversation, step: str, offer: list[Any] | None = None) -> None:
    conversation.assistant_step, conversation.assistant_offer = step, offer or []
    conversation.save(update_fields={"assistant_step", "assistant_offer"})


def _handoff(conversation: Conversation, text: str | None = None) -> None:
    _say(conversation, text or gettext("Vou passar sua conversa para a recepção, que responde por aqui."))
    _step(conversation, "handoff")


def _menu(conversation: Conversation) -> None:
    _say(
        conversation,
        gettext("Olá! Como podemos ajudar?"),
        (
            (BOOK, gettext("Marcar consulta"), ""),
            (MOVE, gettext("Remarcar consulta"), ""),
            (HUMAN, gettext("Falar com a recepção"), ""),
        ),
    )
    _step(conversation, "menu")


def _zone() -> ZoneInfo:
    from applications.med_patients.service_api import clinic_timezone

    return ZoneInfo(clinic_timezone(actor=None).name)


def _when(moment: datetime) -> str:
    local = moment.astimezone(_zone())
    return f"{WEEKDAYS[local.weekday()]} {local:%d/%m} {local:%H:%M}"


def _published() -> list[tuple[Any, Any]]:
    from applications.med_scheduling.service_api import SchedulingService

    pairs = []
    for schedule in SchedulingService().public_schedules(actor=None):
        for kind in schedule.types:
            pairs.append((schedule, kind))
    return pairs


def _offer_kinds(conversation: Conversation) -> None:
    pairs = _published()[:OPTIONS]
    if not pairs:
        _handoff(conversation, gettext("A marcação por aqui não está aberta. A recepção vai continuar a conversa."))
        return
    if len(pairs) == 1:
        schedule, kind = pairs[0]
        _offer_slots(conversation, str(schedule.sysid), str(kind.sysid), step="slot")
        return
    offer = [{"s": str(schedule.sysid), "t": str(kind.sysid)} for schedule, kind in pairs]
    rows = tuple(
        (f"o:{index}", schedule.name[:24], f"{kind.name} · {schedule.professional_name}"[:72])
        for index, (schedule, kind) in enumerate(pairs)
    )
    _say(conversation, gettext("Escolha a agenda e o tipo de atendimento."), rows)
    _step(conversation, "schedule", offer)


def _slots(schedule_id: str, type_id: str) -> list[Any]:
    from applications.med_scheduling.service_api import SchedulingService

    today = timezone.now().astimezone(_zone()).date()
    try:
        found = SchedulingService().public_slots(
            actor=None,
            schedule_id=UUID(schedule_id),
            appointment_type_id=UUID(type_id),
            start_date=today,
            end_date=today + timedelta(days=SLOT_DAYS - 1),
        )
    except (NotFound, InvalidInput):
        return []
    return list(found[:OPTIONS])


def _offer_slots(
    conversation: Conversation, schedule_id: str, type_id: str, *, step: str, extra: dict[str, str] | None = None
) -> None:
    slots = _slots(schedule_id, type_id)
    if not slots:
        _handoff(conversation, gettext("Não há horários livres nas próximas duas semanas. A recepção vai ajudar."))
        return
    offer = [{"s": schedule_id, "t": type_id, "at": slot.starts_at.isoformat(), **(extra or {})} for slot in slots]
    rows = tuple((f"o:{index}", _when(slot.starts_at), "") for index, slot in enumerate(slots))
    _say(conversation, gettext("Escolha um horário."), rows)
    _step(conversation, step, offer)


def _offer_appointments(conversation: Conversation) -> None:
    from applications.med_scheduling.service_api import SchedulingService

    published = {(str(schedule.sysid), str(kind.sysid)): schedule.name for schedule, kind in _published()}
    found = SchedulingService().patient_appointments(actor=None, patient_id=conversation.patient_id)
    movable = [
        item
        for item in found
        if item.status in ("scheduled", "confirmed")
        and (str(item.schedule_id), str(item.appointment_type_id)) in published
    ][:OPTIONS]
    if not movable:
        _handoff(
            conversation, gettext("Não encontramos consulta que possa ser remarcada por aqui. A recepção vai ajudar.")
        )
        return
    offer = [
        {
            "a": str(item.sysid),
            "s": str(item.schedule_id),
            "t": str(item.appointment_type_id),
            "from": item.starts_at.isoformat(),
        }
        for item in movable
    ]
    rows = tuple(
        (f"o:{index}", _when(item.starts_at), published[(str(item.schedule_id), str(item.appointment_type_id))][:72])
        for index, item in enumerate(movable)
    )
    _say(conversation, gettext("Qual consulta você quer remarcar?"), rows)
    _step(conversation, "appointment", offer)


def _chosen(conversation: Conversation, message: ConversationMessage) -> dict[str, str] | None:
    """The option of the last offer the patient chose, or None for anything else."""
    if message.kind != ConversationMessage.Kind.CHOICE or not message.choice.startswith("o:"):
        return None
    try:
        index = int(message.choice[2:])
    except ValueError:
        return None
    offer = conversation.assistant_offer
    if not isinstance(offer, list) or not 0 <= index < len(offer) or not isinstance(offer[index], dict):
        return None
    return offer[index]


def _book(conversation: Conversation, message: ConversationMessage, option: dict[str, str]) -> None:
    from applications.med_scheduling.service_api import SchedulingService

    starts_at = datetime.fromisoformat(option["at"])
    try:
        SchedulingService().book_by_patient(
            actor=None,
            schedule_id=UUID(option["s"]),
            appointment_type_id=UUID(option["t"]),
            patient_id=conversation.patient_id,
            starts_at=starts_at,
            idempotency_key=f"conversation:{message.pk}",
        )
    except Conflict as error:
        if error.code == "slot_unavailable":
            _say(conversation, gettext("Esse horário acabou de ser ocupado."))
            _offer_slots(conversation, option["s"], option["t"], step="slot")
            return
        _handoff(conversation)
        return
    except (NotFound, Forbidden, InvalidInput):
        _handoff(conversation)
        return
    _say(conversation, gettext("Consulta marcada para %(when)s. Até lá!") % {"when": _when(starts_at)})
    _step(conversation, "")


def _move(conversation: Conversation, option: dict[str, str]) -> None:
    from applications.med_scheduling.service_api import SchedulingService

    starts_at = datetime.fromisoformat(option["at"])
    try:
        SchedulingService().reschedule_by_patient(
            actor=None,
            appointment_id=UUID(option["a"]),
            patient_id=conversation.patient_id,
            starts_at=starts_at,
            expected_starts_at=datetime.fromisoformat(option["from"]),
        )
    except Conflict as error:
        if error.code == "slot_unavailable":
            _say(conversation, gettext("Esse horário acabou de ser ocupado."))
            _offer_slots(
                conversation,
                option["s"],
                option["t"],
                step="move_slot",
                extra={"a": option["a"], "from": option["from"]},
            )
            return
        _handoff(conversation)
        return
    except (NotFound, Forbidden, InvalidInput):
        _handoff(conversation)
        return
    _say(conversation, gettext("Consulta remarcada para %(when)s.") % {"when": _when(starts_at)})
    _step(conversation, "")


def answer(conversation: Conversation, message: ConversationMessage) -> None:
    """Answer the patient's message, in the transaction of the receipt (the conversation is locked)."""
    step = conversation.assistant_step
    if step == "handoff":
        return
    if message.choice == HUMAN:
        _handoff(conversation, gettext("Certo, a recepção vai responder por aqui."))
        return
    if message.choice in (BOOK, MOVE) and step == "menu":
        if conversation.patient_id is None:
            _handoff(
                conversation,
                gettext("Não encontramos seu cadastro por este número. A recepção vai continuar a conversa."),
            )
        elif message.choice == BOOK:
            _offer_kinds(conversation)
        else:
            _offer_appointments(conversation)
        return
    if step == "":
        _menu(conversation)
        return
    option = _chosen(conversation, message)
    if option is None or conversation.patient_id is None:
        _handoff(conversation)
        return
    if step == "schedule":
        _offer_slots(conversation, option["s"], option["t"], step="slot")
    elif step == "slot":
        _book(conversation, message, option)
    elif step == "appointment":
        _offer_slots(
            conversation, option["s"], option["t"], step="move_slot", extra={"a": option["a"], "from": option["from"]}
        )
    elif step == "move_slot":
        _move(conversation, option)
    else:
        _handoff(conversation)
