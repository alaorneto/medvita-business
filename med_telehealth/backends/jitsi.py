"""Jitsi Meet run by the platform, with the token authentication of its Prosody (ADR 1).

The server is configured with ``AUTH_TYPE=jwt``, ``JWT_APP_ID`` and ``JWT_APP_SECRET`` (the app's
instance secret ``jitsi_app_secret``): a room only opens for someone who carries a token signed with
that secret, for that room and inside its window. The token is HS256, made here with the standard
library: it names the room, the window (``nbf`` and ``exp``), the person's display name and whether
they moderate. The professional moderates; the patient does not. Recording and live streaming are
turned off on the client too (the server has no Jibri, ADR 2).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from datetime import datetime
from urllib.parse import quote

from .base import PROFESSIONAL, Participant, ProviderSettings

# What the meeting turns off for everyone: the app-install prompt on a phone (the browser is enough),
# recording, streaming and the invitation of other people from inside the room.
CLIENT_CONFIG = (
    "config.disableDeepLinking=true",
    "config.prejoinConfig.enabled=true",
    "config.fileRecordingsEnabled=false",
    "config.localRecording.disable=true",
    "config.liveStreamingEnabled=false",
    "config.disableInviteFunctions=true",
    "config.transcription.enabled=false",
)


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def token(
    *, settings: ProviderSettings, room: str, participant: Participant, not_before: datetime, expires_at: datetime
) -> str:
    """The HS256 token of one person for one room and one window."""
    header = {"alg": "HS256", "typ": "JWT"}
    claims = {
        "aud": settings.app_id,
        "iss": settings.app_id,
        "sub": settings.domain,
        "room": room,
        "nbf": int(not_before.timestamp()),
        "exp": int(expires_at.timestamp()),
        "context": {
            "user": {
                "id": participant.ref,
                "name": participant.display_name,
                "moderator": participant.role == PROFESSIONAL,
            },
            "features": {"recording": False, "livestreaming": False, "transcription": False},
        },
        "moderator": participant.role == PROFESSIONAL,
    }
    signing = ".".join(
        _b64(json.dumps(part, separators=(",", ":"), ensure_ascii=False).encode("utf-8")) for part in (header, claims)
    )
    signature = hmac.new(settings.secret.encode("utf-8"), signing.encode("ascii"), hashlib.sha256).digest()
    return f"{signing}.{_b64(signature)}"


class JitsiBackend:
    """Jitsi Meet on the platform's own server."""

    label = "Jitsi Meet (servidor da plataforma)"

    def join_url(
        self,
        *,
        settings: ProviderSettings,
        room: str,
        participant: Participant,
        not_before: datetime,
        expires_at: datetime,
    ) -> str:
        signed = token(
            settings=settings, room=room, participant=participant, not_before=not_before, expires_at=expires_at
        )
        name = quote(json.dumps(participant.display_name, ensure_ascii=False), safe="")
        fragment = "&".join((*CLIENT_CONFIG, f"userInfo.displayName={name}"))
        return f"https://{settings.domain}/{quote(room, safe='')}?jwt={signed}#{fragment}"
