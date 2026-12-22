"""How the Indicadores app plugs in: the consumers of the schedule's and the Convênios app's events, the setup step.

Consumers run in the system context of the event's organization, without an actor: they only keep
the facts the event carries (the schedule, the kind, the times, the situation and, for a
cancellation, its reason; for a guide, the operator and the amounts) and never read another app's
data. The Convênios app is optional: without it no such event comes (#28). The other money indicators are not kept
here: the page reads them from the finance service as the person who opens it.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any
from uuid import UUID

from django.utils.translation import gettext, gettext_lazy

APP_LABEL = "med_insights"
GOAL_DOMAIN = "med_insights.goal"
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
INSURANCE_PREFIX = "med_insurance.guide_"
INSURANCE_EVENTS = tuple(f"{INSURANCE_PREFIX}{suffix}" for suffix in ("issued", "reconciled"))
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


def accepts_insurance(event_type: Any) -> bool:
    return event_type.code in INSURANCE_EVENTS


def _centavos(value: object) -> int | None:
    return value if type(value) is int and value >= 0 else None


def on_guide_event(envelope: Any) -> None:
    """Every guide event of the Convênios app: keep what was billed, paid and denied, never the patient (#28).

    A repeated or late event (a revision not newer than the last applied) changes nothing.
    """
    from .models import InsuranceFact

    board = _board()
    data = dict(envelope.data)
    operator = _uuid(data.get("operator"))
    billed, paid, denied = (_centavos(data.get(name)) for name in ("amount", "received_amount", "glossed_amount"))
    try:
        performed_on = date.fromisoformat(str(data.get("performed_on")))
    except ValueError:
        return
    if board is None or operator is None or billed is None or paid is None or denied is None:
        return
    revision = envelope.record_revision or 0
    fact = InsuranceFact.objects.filter(guide_id=envelope.record_sysid).first()
    if fact is None:
        fact = InsuranceFact(organization_id=envelope.organization_id, board=board, guide_id=envelope.record_sysid)
    elif revision and fact.last_revision >= revision:
        return
    fact.operator_id = operator
    fact.operator_name = str(data.get("operator_name", ""))[:120]
    fact.performed_on = performed_on
    fact.billed, fact.paid, fact.denied = billed, paid, denied
    fact.last_revision = max(revision, fact.last_revision)
    fact.save()


def setup_done(*, actor: Any) -> bool:
    from .service_api import InsightsService

    return InsightsService().is_set_up(actor=actor)


def follows(*, actor: Any) -> bool:
    """The menu entry is for who follows the indicators, and for who can still turn them on (#232)."""
    from skeleton.service_api import NotFound
    from skeleton.service_api.access import AccessService

    from .service_api import InsightsService

    try:
        InsightsService().board(actor=actor)
    except NotFound:
        return "access.manage" in AccessService().capabilities(actor=actor)
    return True


def register_all() -> None:
    """Called in ``ready()``: one consumer per event of an appointment, one of the guides, and the setup step."""
    from applications.med_patients.service_api import SetupStep, register_setup_step
    from skeleton.events.registry import register_consumer
    from skeleton.system.navigation_visibility import register_navigation_visibility
    from skeleton.web.vocabulary import register_status

    for suffix in EVENTS:
        register_consumer(
            f"{EVENT_PREFIX}{suffix}",
            f"{APP_LABEL}.fact_on_{suffix}",
            on_appointment_event,
            owner_app=APP_LABEL,
        )
    # The Convênios app may not be installed: a consumer of an event nobody registers is a check error.
    register_consumer(
        "*", f"{APP_LABEL}.insurance_facts", on_guide_event, owner_app=APP_LABEL, accepts=accepts_insurance
    )
    register_setup_step(
        SetupStep(
            "med_insights.board",
            gettext("Indicadores"),
            "med_insights:setup",
            setup_done,
            70,
            description=gettext_lazy("A agenda, o dinheiro e as metas do mês, ao lado do mês anterior."),
        )
    )
    register_navigation_visibility("med_insights", follows)
    register_status(
        GOAL_DOMAIN,
        {
            "running": (gettext_lazy("Em andamento"), "brand"),
            "reached": (gettext_lazy("Atingida"), "success"),
            "missed": (gettext_lazy("Não atingida"), "warning"),
            "out": (gettext_lazy("Fora do mês"), "neutral"),
        },
    )
