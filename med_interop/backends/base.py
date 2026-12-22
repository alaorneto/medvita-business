"""The interface between the Interoperabilidade app and the RNDS (``docs/adr.md``, ADR 1).

A backend gets a token with the clinic's A1 (mutual TLS) and sends one RIA-R ``Bundle`` with it.
The token is a plain string the job keeps in memory for the call: never stored, logged, put in an
event, an error or a URL. The RNDS's errors come back as codes (``EHR-ERR924``), never its text,
which may echo a person's data. A network failure or a 5xx raises ``Unavailable`` and the job tries
again.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

SENT = "sent"
REFUSED = "refused"
DUPLICATE = "duplicate"
UNAUTHORIZED = "unauthorized"
# The RNDS's codes the app reads: an ``identifier.value`` already received, and an expired token.
DUPLICATE_CODE = "EHR-ERR866"
EXPIRED_CODE = "EHR-ERR882"


class TokenRefused(Exception):  # noqa: N818 - named after the RNDS's answer
    """The RNDS refused the token for the certificate (a 4xx): the code only, never the answer's text."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True, slots=True)
class Answer:
    """The answer to a ``Bundle``: sent with the document's id, or refused with the RNDS's code."""

    status: str
    rnds_id: str = ""
    code: str = ""


class RndsBackend(Protocol):
    def token(self, *, environment: str, identity: Any) -> str: ...

    def send(
        self, *, environment: str, uf: str, token: str, professional_cns: str, bundle: dict[str, Any]
    ) -> Answer: ...
