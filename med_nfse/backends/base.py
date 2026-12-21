"""The interface between the NFS-e app and the national issuer (``docs/adr.md``, ADR 1).

A backend sends a signed DPS, finds the NFS-e of a DPS already accepted, fetches an NFS-e and
registers an event (the cancellation). It never sees the clinic's key beyond the call: the
``identity`` is the A1's chain and key, in memory, for the mutual TLS. Errors come back as codes of
the issuer (``E0014``), never its text, and a network failure raises ``Unavailable`` so the job
tries again.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

ISSUED = "issued"
REJECTED = "rejected"
DUPLICATE = "duplicate"
REGISTERED = "registered"
# The issuer's codes the app reads: a DPS sent before (recovered by its Id) and a municipality
# outside the national issuer (ADR 1).
DUPLICATE_CODE = "E0014"
NOT_ADHERED_CODE = "E0039"


@dataclass(frozen=True, slots=True)
class Submission:
    """The answer to a DPS: the NFS-e XML when issued, the issuer's codes when rejected."""

    status: str
    nfse_xml: str = ""
    codes: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class EventResult:
    """The answer to an event: registered, or rejected with the issuer's codes."""

    status: str
    codes: tuple[str, ...] = ()


class NfseBackend(Protocol):
    def submit(self, *, environment: str, identity: Any, signed_dps: str) -> Submission: ...

    def find_dps(self, *, environment: str, identity: Any, dps_id: str) -> str: ...

    def fetch(self, *, environment: str, identity: Any, access_key: str) -> str: ...

    def register_event(self, *, environment: str, identity: Any, access_key: str, signed_event: str) -> EventResult: ...
