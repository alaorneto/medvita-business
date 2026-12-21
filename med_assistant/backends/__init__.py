"""The AI provider behind ``TranscriptionBackend`` and ``LanguageBackend`` (ADR 1, "Provedor").

``transcription()`` is Amazon Transcribe and ``language()`` is Claude on Amazon Bedrock, both in
``sa-east-1`` through the core's ``OutboundService``; the tests swap them with ``override(...)``:
the CI never calls AWS.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from .base import (
    Completion,
    LanguageBackend,
    ProviderError,
    ProviderRefused,
    ProviderSettings,
    ProviderUnavailable,
    TranscriptionBackend,
)

__all__ = [
    "Completion",
    "LanguageBackend",
    "ProviderError",
    "ProviderRefused",
    "ProviderSettings",
    "ProviderUnavailable",
    "TranscriptionBackend",
    "language",
    "override",
    "transcription",
]

_override: list[dict[str, Any]] = []


def transcription() -> TranscriptionBackend:
    for found in reversed(_override):
        if found.get("transcription") is not None:
            return found["transcription"]
    from .aws import TranscribeBackend

    return TranscribeBackend()


def language() -> LanguageBackend:
    for found in reversed(_override):
        if found.get("language") is not None:
            return found["language"]
    from .aws import BedrockBackend

    return BedrockBackend()


@contextmanager
def override(*, transcription: Any = None, language: Any = None) -> Iterator[None]:
    """Use these backends inside the block (tests only)."""
    _override.append({"transcription": transcription, "language": language})
    try:
        yield
    finally:
        _override.pop()
