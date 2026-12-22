"""What the portal's home says (#227): the next appointment on top, then what is left to do.

The appointments come from the agenda; what is left to do, from the apps, by the slot
``med_portal.home_tasks``: each contribution answers ``rows`` for the core's action list, and a row may
carry what the panel on top needs to speak of its appointment (``lead``). The page never knows of
payment, room or form: only of rows, in the order of the contributions.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext

from . import timetable
from .integration import HOME_LINKS, HOME_TASKS
from .service_api import CHANGEABLE

LIVE = (*CHANGEABLE, "arrived", "in_progress")
# Documents issued in the last days, shown on the home; the portal does not know which were read.
RECENT_DAYS = 14
RECENT_DOCUMENTS = 3


def coming(appointments: Any) -> list[Any]:
    """The appointments still to happen, or happening, the soonest first."""
    now = timezone.now()
    return [row for row in appointments if row.status in LIVE and row.ends_at > now]


def greeting(user: Any, patients: Any) -> str:
    """ "Olá, Ana": the patient's own name, or the account's; without either, only "Olá"."""
    own = next((patient.display_name for patient in patients if patient.is_self), "")
    name = own or getattr(getattr(user, "profile", None), "display_name", "") or ""
    first = name.split()[0] if name.split() else ""
    if not first or "@" in first:
        return gettext("Olá")
    return gettext("Olá, %(name)s") % {"name": first}


def tasks(request: Any, organization_id: UUID, patients: Any, terms: Any) -> list[dict[str, Any]]:
    """What the person has to do: the rows of the apps, in their order, then the terms to accept."""
    from skeleton.web.slots import resolve_slot

    rows: list[dict[str, Any]] = []
    for item in resolve_slot(request, HOME_TASKS, organization_id=organization_id):
        found = item.data.get("rows") if isinstance(item.data, dict) else None
        rows.extend(dict(row) for row in found or ())
    rows.extend(
        {
            "title": gettext("Ler e aceitar: %(title)s") % {"title": term.title},
            "detail": gettext("A clínica pede que você leia e aceite a versão %(version)s do texto.")
            % {"version": term.version},
            "icon": "documentation",
            "patient_id": term.patient_id,
            "action": {
                "label": gettext("Ler o termo"),
                "url": reverse("med_portal_portal:term", args=(organization_id, term.term_id, term.patient_id)),
                "subject": term.title,
            },
        }
        for term in terms
    )
    names = names_to_show(patients)
    for row in rows:
        name = names.get(row.get("patient_id"))
        if name:
            row["detail"] = " · ".join(filter(None, (name, str(row.get("detail") or ""))))
    return rows


def names_to_show(patients: Any) -> dict[UUID, str]:
    """The patients the page names: every one when there are several, and whoever is not the person."""
    several = len(patients) > 1
    return {patient.sysid: patient.display_name for patient in patients if several or not patient.is_self}


def modality_text(appointment: Any) -> str:
    return gettext("Por vídeo") if appointment.modality == "telehealth" else gettext("Na clínica")


def describe(appointment: Any, names: dict[UUID, str], zone: ZoneInfo) -> dict[str, str]:
    """An appointment in two lines: when and with whom; for whom, what and where."""
    parts = (names.get(appointment.patient_id, ""), appointment.type_name, modality_text(appointment))
    return {
        "title": timetable.with_whom(timetable.when(appointment.starts_at, zone), appointment.professional_name),
        "detail": " · ".join(part for part in parts if part),
    }


def panel(
    appointment: Any,
    *,
    rows: list[dict[str, Any]],
    acting: frozenset[UUID],
    movable: frozenset[UUID],
    names: dict[UUID, str],
    zone: ZoneInfo,
    organization_id: UUID,
    eyebrow: str,
) -> dict[str, Any]:
    """The panel of an appointment: the words and the action of its first task that leads, and moving or cancelling."""
    text = describe(appointment, names, zone)
    lead = next((row for row in rows if row.get("lead") and row.get("appointment_id") == appointment.sysid), None)
    words = lead["lead"] if lead else {}
    action = lead.get("action") if lead else None
    changeable = (
        appointment.patient_id in acting
        and appointment.status in CHANGEABLE
        and appointment.starts_at > timezone.now()
        and not words.get("now")
    )
    return {
        "appointment_id": appointment.sysid,
        "eyebrow": words.get("eyebrow") or eyebrow,
        "title": text["title"],
        "detail": text["detail"],
        "extra": words.get("detail", ""),
        "primary": action,
        "can_cancel": changeable,
        # An appointment waiting for payment is not moved here: its deadline and its page are of this hour.
        "can_move": changeable and appointment.schedule_id in movable and not words.get("holds"),
        "change_url": reverse("med_portal_portal:change", args=(organization_id, appointment.sysid)),
        "lead": lead,
    }


def pick(appointments: list[Any], rows: list[dict[str, Any]]) -> Any:
    """The appointment on top: the one whose room is open now, or the soonest."""
    now = {row.get("appointment_id") for row in rows if (row.get("lead") or {}).get("now")}
    return next((row for row in appointments if row.sysid in now), appointments[0] if appointments else None)


def booked_notice(appointment: Any, rows: list[dict[str, Any]], zone: ZoneInfo) -> str:
    """What the page says right after a booking: the hour is reserved and, when an app asks for it, until when to pay."""
    lead = next((row for row in rows if row.get("lead") and row.get("appointment_id") == appointment.sysid), None)
    if lead and lead["lead"].get("notice"):
        return str(lead["lead"]["notice"])
    return gettext("Horário reservado: %(when)s.") % {
        "when": timetable.with_whom(timetable.when(appointment.starts_at, zone), appointment.professional_name)
    }


def recent(documents: Any) -> list[Any]:
    """The documents of the last days whose PDF can be downloaded."""
    since: datetime = timezone.now() - timedelta(days=RECENT_DAYS)
    return [row for row in documents if row.pdf_id and row.issued_at and row.issued_at >= since][:RECENT_DOCUMENTS]


def links(request: Any, organization_id: UUID) -> list[dict[str, Any]]:
    """The cards the apps offer to a page of theirs in the portal (``med_portal.home_links``)."""
    from skeleton.web.slots import resolve_slot

    cards = []
    for item in resolve_slot(request, HOME_LINKS, organization_id=organization_id):
        for card, url in zip(item.data or (), item.urls, strict=False):
            if url:
                cards.append(
                    {
                        "title": card.label,
                        "text": card.value,
                        "url": url,
                        "icon": item.contribution.icon or "documents",
                    }
                )
    return cards
