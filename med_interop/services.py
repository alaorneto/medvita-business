"""Domain rules of the Interoperabilidade app, on its own models; the service API authorizes and calls them.

Nothing here reads another app's tables: the patient's identifiers and the professional's CNS come
in from the services of Medvita Core, read by the service API as the actor.
"""

from __future__ import annotations

from typing import Any

from skeleton.service_api import Conflict

from . import codes
from .models import RndsSettings, VaccineRecord

Status = VaccineRecord.Status

# Who may follow each situation. A dose waits ("pending") until it has everything to send; a refused
# one is sent again once the cause is solved; a sent one is "replaced" when its correction is sent.
TRANSITIONS: dict[str, frozenset[str]] = {
    Status.PENDING: frozenset({Status.SENDING}),
    Status.SENDING: frozenset({Status.SENT, Status.REFUSED, Status.PENDING, Status.SENDING}),
    Status.REFUSED: frozenset({Status.SENDING, Status.PENDING}),
    Status.SENT: frozenset({Status.REPLACED}),
    Status.REPLACED: frozenset(),
}
# A correction still on its way: a new correction of the same dose waits for it.
OPEN_CORRECTION = (Status.PENDING, Status.SENDING)
# What is missing to send, in the order the page explains it.
MISSING = ("settings", "certificate", "patient_document", "professional_cns", "vaccine_codes")
# A send the job may have lost (its retries ran out): after this many hours it may be asked again.
STALE_HOURS = 24


def can_move(current: str, target: str) -> bool:
    return target in TRANSITIONS.get(current, frozenset())


def move(row: VaccineRecord, target: str, **values: Any) -> VaccineRecord:
    """Change the situation, with the other fields of the step; ``Conflict("invalid_transition")`` otherwise."""
    if not can_move(row.status, target):
        raise Conflict("invalid_transition")
    row.status = target
    for name, value in values.items():
        setattr(row, name, value)
    row.save(update_fields={"status", *values})
    return row


def settings_complete(config: RndsSettings | None) -> bool:
    return (
        config is not None
        and codes.is_cnes(config.cnes)
        and bool(codes.REQUESTER.fullmatch(config.requester_id or ""))
        and (config.environment != RndsSettings.Environment.PRODUCTION or config.uf in codes.UFS)
    )


def missing(
    config: RndsSettings | None, *, patient_identifier: str, professional_cns: str, vaccine: Any
) -> tuple[str, ...]:
    """What keeps a dose from being sent, as codes of ``MISSING``; empty when it can go."""
    found = []
    if not settings_complete(config):
        found.append("settings")
    if config is None or config.certificate_id is None:
        found.append("certificate")
    if not patient_identifier:
        found.append("patient_document")
    if not codes.is_cns(professional_cns):
        found.append("professional_cns")
    if not (
        codes.IMMUNOBIOLOGICAL.fullmatch(vaccine.immunobiological_code or "")
        and codes.MANUFACTURER.fullmatch(vaccine.manufacturer_code or "")
    ):
        found.append("vaccine_codes")
    return tuple(found)
