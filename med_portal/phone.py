"""The phone channel of the portal's invitations (#191): the link and the code, by WhatsApp through Mensagens.

The core calls ``deliver`` after the commit, in the system context of the invitation's
organization (``register_external_phone_channel``). The Mensagens app is reached only through the
public service registry (an optional integration, as in the pre-visit forms): the number, the link
and the code go in the call and are kept nowhere here. Without the app, or when it refuses, the
delivery fails and the core logs it without data; the person asks for another code.
"""

from __future__ import annotations

import uuid
from typing import Any

from skeleton.service_api import Unavailable

APP_LABEL = "med_portal"
KINDS = {"invitation": "med_portal.phone_invitation", "code": "med_portal.phone_code"}


def deliver(message: Any) -> None:
    from skeleton.service_api.registry import service_registry

    from .models import PortalLink
    from .service_api import phone_ready

    kind = KINDS.get(message.kind)
    sender = next(
        (cls for cls in service_registry().get("io.medvita.messages", ()) if hasattr(cls, "send_access")), None
    )
    if kind is None or sender is None or not phone_ready():
        raise Unavailable()
    link = PortalLink.objects.filter(invitation_id=message.invitation_id, status=PortalLink.Status.INVITED).first()
    if link is None:
        raise Unavailable()
    values = {"link": message.url} if message.kind == "invitation" else {"code": message.code}
    sent = sender().send_access(
        actor=None,
        patient_id=link.patient_id,
        kind=kind,
        phone=message.phone,
        expires_at=message.expires_at,
        source_ref=link.pk,
        # Every delivery is new: a code asked again is another message.
        idempotency_key=f"{message.invitation_id}:{message.kind}:{uuid.uuid4().hex}",
        **values,
    )
    if sent.status != "sent":
        raise Unavailable()


def register_phone_channel() -> None:
    from skeleton.service_api.external import register_external_phone_channel

    register_external_phone_channel(APP_LABEL, deliver)
