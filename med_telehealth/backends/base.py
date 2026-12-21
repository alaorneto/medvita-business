"""The interface between the app and the video provider (ADR 1, "Interface de backend").

The app never talks to a provider outside a ``VideoBackend``. A backend gets the room's name (random),
who enters and the window the credential is good for, and answers the address that takes that
person into that room. The provider's secret is read by the caller in ``system_context`` (the core's
``AppSecretService``) and handed in: a backend keeps nothing, logs nothing and never puts the secret
in the address or in an error. The address it answers carries only a credential of that person,
for that room and that window.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol

PROFESSIONAL = "professional"
PATIENT = "patient"


@dataclass(frozen=True, slots=True)
class Participant:
    """Who enters: the role decides who moderates (the professional) and the name others see."""

    role: str
    display_name: str
    # A stable id of the person at the provider, never the CPF nor the email.
    ref: str = ""


@dataclass(frozen=True, slots=True)
class ProviderSettings:
    """What the platform configured for the provider (``configuration_fields``) and its secret."""

    domain: str
    app_id: str
    secret: str = field(repr=False)

    @property
    def ready(self) -> bool:
        return bool(self.domain and self.app_id and self.secret)


class VideoBackend(Protocol):
    """A video provider."""

    # The name written in the patient's record ("plataforma utilizada").
    label: str

    def join_url(
        self,
        *,
        settings: ProviderSettings,
        room: str,
        participant: Participant,
        not_before: datetime,
        expires_at: datetime,
    ) -> str:
        """The address that takes ``participant`` into ``room`` between ``not_before`` and ``expires_at``."""
        ...
