"""The portal's ``timetable`` for the patient's link of a message (#228): a copy, since an app imports no other's module."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext

# The slots are shown one week at a time; the agenda answers at most 62 days per question.
DAYS = 7


def day_text(day: date, today: date) -> str:
    """ "Hoje", "Amanhã" or "Terça, 22/12" (with the year when it is another)."""
    if day == today:
        return gettext("Hoje")
    if day == today + timedelta(days=1):
        return gettext("Amanhã")
    weekday = date_format(day, "l").split("-")[0].capitalize()
    return f"{weekday}, {day.strftime('%d/%m' if day.year == today.year else '%d/%m/%Y')}"


def when(moment: datetime, zone: ZoneInfo) -> str:
    """ "Terça, 22/12, às 14:00"."""
    local = moment.astimezone(zone)
    today = timezone.now().astimezone(zone).date()
    return gettext("%(day)s, às %(hour)s") % {
        "day": day_text(local.date(), today),
        "hour": local.strftime("%H:%M"),
    }


def short(moment: datetime, zone: ZoneInfo) -> str:
    """ "22/12, às 14:00", for a button or the middle of a sentence."""
    local = moment.astimezone(zone)
    return gettext("%(day)s, às %(hour)s") % {"day": local.strftime("%d/%m"), "hour": local.strftime("%H:%M")}


def with_whom(moment: str, professional: str) -> str:
    if not professional:
        return moment
    return gettext("%(when)s, com %(professional)s") % {"when": moment, "professional": professional}


def parse_moment(value: object) -> datetime | None:
    """An aware moment from an ISO text of the page, or ``None``."""
    try:
        moment = datetime.fromisoformat(str(value or ""))
    except ValueError:
        return None
    return None if timezone.is_naive(moment) else moment


def first_day(value: str | None, today: date) -> date:
    """The first day of the week shown: the one asked for, never before today."""
    try:
        asked = date.fromisoformat(value) if value else today
    except ValueError:
        asked = today
    # A date at the end of the calendar would overflow the week after it.
    return min(max(asked, today), today + timedelta(days=366))


def week(found: Any, *, first: date, today: date, zone: ZoneInfo, chosen: datetime | None) -> dict[str, Any]:
    """The free slots of a week by day, the neighbour weeks and which slot was chosen, for ``_slot_days.html``."""
    days: dict[date, list[dict[str, Any]]] = {}
    picked = None
    for slot in found:
        local = slot.starts_at.astimezone(zone)
        if slot.starts_at == chosen:
            picked = local
        days.setdefault(local.date(), []).append(
            {"value": local.isoformat(), "hour": local.strftime("%H:%M"), "chosen": slot.starts_at == chosen}
        )
    return {
        "days": [(day_text(day, today), hours) for day, hours in sorted(days.items())],
        "first": first,
        "last": first + timedelta(days=DAYS - 1),
        "previous": max(first - timedelta(days=DAYS), today) if first > today else None,
        "next": first + timedelta(days=DAYS),
        "picked": picked,
        "picked_text": short(picked, zone) if picked else "",
    }
