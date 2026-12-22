"""The interfaces between the app and the AI provider (ADR 1, "Provedor"): ``TranscriptionBackend`` and ``LanguageBackend``.

The app never talks to a provider outside these two. The platform's credential is read by the
caller in ``system_context`` (the core's ``AppSecretService``, only in the app's system jobs) and
handed in as ``ProviderSettings``; a backend keeps nothing, logs nothing, and never puts the
credential, the audio or the text in an address, an error or a file name. The keys a backend gets
are the ``sysid`` of the app's request, which says nothing of the patient.

A failure is one of two errors: ``ProviderUnavailable`` (network, throttling, the provider's 5xx:
the job is tried again by the core) and ``ProviderRefused`` (the provider's 4xx, a transcription
that failed, an answer that cannot be read: the request fails, without a new try). Both carry only
a short code.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


class ProviderError(Exception):
    """A failure of the provider, named by a short code; never its body, the text or the credential."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code[:40]


class ProviderUnavailable(ProviderError):
    """Try again later: the network, throttling or the provider's own failure."""


class ProviderRefused(ProviderError):
    """Do not try again: the provider refused the request or could not do it."""


@dataclass(frozen=True, slots=True)
class ProviderSettings:
    """The platform's credential and its working bucket (instance secrets of ``runtime.secret_fields``)."""

    access_key_id: str
    secret_access_key: str = field(repr=False)
    bucket: str = ""
    # A temporary credential's token (``x-amz-security-token``), when the platform uses one.
    session_token: str = field(default="", repr=False)

    @property
    def ready(self) -> bool:
        return bool(self.access_key_id and self.secret_access_key and self.bucket)


@dataclass(frozen=True, slots=True)
class Completion:
    """What the language model answered, and the tokens it counted (for the usage of the platform)."""

    text: str
    input_tokens: int = 0
    output_tokens: int = 0


class TranscriptionBackend(Protocol):
    """A speech-to-text provider that works in batch: the audio goes, the text comes back later."""

    label: str

    def start(self, *, settings: ProviderSettings, key: str, audio: bytes, media_format: str) -> None:
        """Send the audio of ``key`` and start its transcription in Brazilian Portuguese; again is harmless."""
        ...

    def result(self, *, settings: ProviderSettings, key: str) -> str | None:
        """The transcript of ``key`` when ready, else ``None``; the copies at the provider stay until ``discard``."""
        ...

    def discard(self, *, settings: ProviderSettings, key: str) -> None:
        """Remove what the provider keeps of ``key`` (the audio, the transcript, the job); nothing kept is harmless."""
        ...


class LanguageBackend(Protocol):
    """A language model that answers one instruction (``system``) and one text (``prompt``)."""

    label: str

    def complete(self, *, settings: ProviderSettings, system: str, prompt: str, max_tokens: int) -> Completion:
        """The model's answer, in text."""
        ...
