"""How the Indicadores app plugs into Medvita Core: the schedule's event consumers and the setup step.

Consumers run in the system context of the event's organization, without an actor: they only keep
the facts the event carries (the schedule, the kind, the times, the situation and, for a
cancellation, its reason) and never read another app's data. The money indicators are not kept
here: the page reads them from the finance service as the person who opens it.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from django.utils.translation import gettext

APP_LABEL = "med_insights"
EVENT_PREFIX = "med_scheduling.appointment_"
EVENTS = (
    "booked",
    "rescheduled",
    "confirmed",
    "arrived",
    "arrival_undone",
    "started",
    "completed",
    "no_show",
    "cancelled",
    "modality_changed",
)
STATUSES = ("scheduled", "confirmed", "arrived", "in_progress", "completed", "no_show", "cancelled")


def _board() -> Any:
    from .models import InsightsBoard

    return InsightsBoard.objects.order_by("created_at").first()


def _uuid(value: object) -> UUID | None:
    try:
        return UUID(str(value)) if value else None
    except ValueError:
        return None


def _moment(value: object) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else None


def on_appointment_event(envelope: Any) -> None:
    """Every appointment event of the schedule: keep the appointment's fact up to date, never the patient.

    A repeated or late event (a revision not newer than the last applied) changes nothing.
    """
    from .models import AppointmentFact

    board = _board()
    data = dict(envelope.data)
    schedule = _uuid(data.get("schedule"))
    starts, ends = _moment(data.get("starts_at")), _moment(data.get("ends_at"))
    status = str(data.get("status", ""))
    if board is None or schedule is None or starts is None or ends is None or status not in STATUSES:
        return
    revision = envelope.record_revision or 0
    fact = AppointmentFact.objects.filter(appointment_id=envelope.record_sysid).first()
    suffix = envelope.event_type.removeprefix(EVENT_PREFIX)
    if fact is None:
        fact = AppointmentFact(
            organization_id=envelope.organization_id,
            board=board,
            appointment_id=envelope.record_sysid,
            booked_at=envelope.occurred_at if suffix == "booked" else None,
        )
    elif fact.source == AppointmentFact.Source.EVENTS and revision and fact.last_revision >= revision:
        return
    fact.schedule_id = schedule
    fact.appointment_type_id = _uuid(data.get("appointment_type"))
    fact.mode = str(data.get("mode") or "booked")[:10]
    fact.modality = str(data.get("modality") or "in_person")[:12]
    fact.status = status
    fact.starts_at, fact.ends_at = starts, ends
    if suffix == "cancelled":
        fact.cancelled_at = envelope.occurred_at
        fact.cancel_reason = str(data.get("cancel_reason", ""))[:12]
        fact.cancelled_via = str(data.get("cancelled_via", ""))[:12]
    fact.source = AppointmentFact.Source.EVENTS
    fact.last_revision = max(revision, fact.last_revision)
    fact.save()


def setup_done(*, actor: Any) -> bool:
    from .service_api import InsightsService

    return InsightsService().is_set_up(actor=actor)


def register_all() -> None:
    """Called in ``ready()``: one consumer per appointment event of the schedule, and the setup step."""
    from applications.med_patients.service_api import SetupStep, register_setup_step
    from skeleton.events.registry import register_consumer

    for suffix in EVENTS:
        register_consumer(
            f"{EVENT_PREFIX}{suffix}",
            f"{APP_LABEL}.fact_on_{suffix}",
            on_appointment_event,
            owner_app=APP_LABEL,
        )
    register_setup_step(SetupStep("med_insights.board", gettext("Indicadores"), "med_insights:setup", setup_done, 70))
