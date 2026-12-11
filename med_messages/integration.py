"""How the Messages app plugs into Medvita Core: the setup step, the patient's tab and the data subject's report."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from django.utils.translation import gettext

APP_LABEL = "med_messages"


def setup_done(*, actor: Any) -> bool:
    from .service_api import MessagesService

    return MessagesService().is_set_up(actor=actor)


def reads_history(*, actor: Any, patient_id: UUID) -> bool:
    """``visible`` of the "Mensagens" tab: who reads the center and the patient (NotFound hides it)."""
    from .service_api import MessagesService

    MessagesService().patient_messages(actor=actor, patient_id=patient_id)
    return True


def patient_data(*, actor: Any, patient_id: UUID) -> tuple[tuple[str, str], ...]:
    """Section of the data subject's report: how many messages, by situation, the actor reads."""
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
    return tuple(
        (gettext("Mensagens: %(status)s") % {"status": labels[status]}, str(count))
        for status, count in sorted(counts.items())
    )


def contributions() -> tuple[Any, ...]:
    from skeleton.system.slots import SlotContribution

    return (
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


def register_all() -> None:
    """Called in ``ready()``: the setup step, the data subject's section and the patient's tab."""
    from applications.med_patients.service_api import SetupStep, register_patient_data_provider, register_setup_step
    from skeleton.system.slots import contribute

    register_patient_data_provider("med_messages.messages", patient_data)
    register_setup_step(SetupStep("med_messages.center", gettext("Mensagens"), "med_messages:setup", setup_done, 60))
    for contribution in contributions():
        contribute(contribution)
