"""What the provider says of each sent message (#92): delivered, read or failed, kept at the most advanced.

Runs in ``system_context`` of the organization (the job of the provider's webhook). Meta's statuses
arrive in batches, out of order and again on retries, so a status only moves a message forward:
``sent`` → ``delivered`` → ``read``; ``failed`` only applies to a message still ``sent`` (Meta does
not fail what it delivered), and gives back its consumption, since it did not go. A status of a
message the app does not know (another platform's, or a purged one) is ignored.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from django.db import transaction

from .backends import DELIVERY_STATUSES, ProviderEvent
from .models import Message

WEBHOOK_CODE = "whatsapp"
STATUS_JOB = "med_messages.whatsapp_status"
CHECK_JOB = "med_messages.check_whatsapp"
TOKEN_STORED, TOKEN_MISSING = "stored", "missing"
RANK = {status: position for position, status in enumerate(DELIVERY_STATUSES, start=1)}


def apply(events: Iterable[ProviderEvent], *, channel: str = "whatsapp") -> int:
    """Apply the provider's statuses to the messages of ``channel``; returns how many messages changed."""
    from .reminders import _give_back

    events = sorted(events, key=lambda event: (event.at, RANK.get(event.status, 0)))
    ids = {event.provider_id for event in events if event.provider_id}
    if not ids:
        return 0
    changed: dict[Any, Message] = {}
    with transaction.atomic():
        rows = {
            row.provider_id: row
            for row in Message.objects.select_for_update()
            .filter(channel=channel, provider_id__in=ids, status__in=tuple(RANK))
            .order_by("sysid")
        }
        for event in events:
            row = rows.get(event.provider_id)
            if row is None or row.status not in RANK:
                continue
            if event.status == "failed":
                if row.status != Message.Status.SENT:
                    continue
                row.status = Message.Status.FAILED
                row.last_error = row.reason = event.error or "provider_error"
                _give_back(row)
            elif RANK.get(event.status, 0) > RANK[row.status]:
                row.status = event.status
                if row.delivered_at is None:
                    row.delivered_at = event.at
                if event.status == Message.Status.READ:
                    row.read_at = event.at
            else:
                continue
            changed[row.pk] = row
        for row in changed.values():
            row.save(update_fields={"status", "reason", "last_error", "delivered_at", "read_at"})
    return len(changed)


def handle_whatsapp(payload: Any, *, phone_number_id: str) -> int:
    """A verified call of Meta's webhook: the statuses of the clinic's own number, applied.

    A payload of another number changes nothing (the verifier refuses it first; this is the
    second guard). The patient's own messages go to the inbox (#125), and the statuses of its
    answers (#126) to them.
    """
    from . import inbox
    from .backends.whatsapp import parse_messages, parse_statuses, phone_number_ids

    if not phone_number_id or phone_number_ids(payload) - {phone_number_id}:
        return 0
    statuses = parse_statuses(payload)
    return apply(statuses) + inbox.apply_statuses(statuses) + inbox.receive(parse_messages(payload))


def status_job(*, delivery_id: Any) -> None:
    """The job of Meta's webhook: reads the call the core verified and recorded, and applies it.

    Runs in ``system_context`` of the organization of the route. A body already purged (past the
    core's short retention) or an organization without the center changes nothing.
    """
    from skeleton.service_api.inbound_webhooks import InboundWebhookService

    from .backends.whatsapp import _center

    delivery = InboundWebhookService().delivery(actor=None, delivery_id=delivery_id)
    center = _center()
    if delivery.body_purged or center is None:
        return
    handle_whatsapp(delivery.json(), phone_number_id=center.whatsapp_phone_number_id)


def check_job() -> str:
    """The job ``med_messages.check_whatsapp`` (#228): whether the clinic's token is stored, and only that.

    A page never reads a secret, so the settings show what this job last found. Nothing is asked of
    Meta: a token it refuses still counts as stored, and the send says why it failed.
    """
    from skeleton.service_api.app_secrets import AppSecretService

    from .backends.whatsapp import TOKEN_SECRET_NAME
    from .models import MessageCenter

    center = MessageCenter.objects.order_by("created_at").first()
    if center is None:
        return ""
    secret = AppSecretService().get(actor=None, name=TOKEN_SECRET_NAME)
    state = TOKEN_MISSING if secret is None else TOKEN_STORED
    if center.whatsapp_token_state != state:
        center.whatsapp_token_state = state
        center.save(update_fields={"whatsapp_token_state"})
    return state
