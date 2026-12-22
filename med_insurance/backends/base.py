"""The interface between Convênios and an operator's TISS webservice (``docs/adr.md``, ADR 6).

A backend posts one SOAP message to the operator's address and returns what came back: the HTTP
status and the body, as bytes, for the app to read as untrusted XML. A network failure raises
``Unavailable`` (the job tries again); a host the manifest does not declare raises the core's
``Forbidden`` (``refused:host_not_declared``), which is final. The message carries the MD5 of the
password: a backend never logs it nor puts it anywhere but in the request body.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True, slots=True)
class Answer:
    status: int
    body: bytes


class TissBackend(Protocol):
    def eligibility(self, *, url: str, message: bytes) -> Answer: ...
