"""The contract between the vault and a PSC (``docs/adr.md``, "Certificado do profissional").

Every PSC speaks the API of DOC-ICP-17.01 § 6.4: OAuth 2.0 with the authorization code and PKCE
``S256``, the scope ``signature_session``, ``certificate-discovery`` and ``POST /oauth/signature``
with the ``RAW`` format. A backend only brings what differs (the address, the encoding of the
hash). The calls that reach the network run in a job, never in a request (``OutboundService``).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

# What went wrong at the PSC, as codes: never the PSC's text, which may echo the holder.
ERRORS = frozenset(
    {
        "not_configured",
        "network_error",
        "provider_error",
        "denied",
        "unauthorized",
        "not_a_person",
        "no_certificate",
    }
)
# The codes after which the same call may work later: the job tries again.
TRANSIENT = frozenset({"network_error", "provider_error"})


class PscError(Exception):
    """A failed call to the PSC; ``code`` is one of ``ERRORS``, the only thing the message says."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True, slots=True)
class Credentials:
    """The platform's application at the PSC: instance secrets, read only in a job."""

    client_id: str
    client_secret: str


@dataclass(frozen=True, slots=True, repr=False)
class Token:
    """The PSC's answer to the code: the token, its life in seconds and who authorized (CPF or CNPJ).

    ``identification`` is personal data: the vault compares it with the certificate and drops it.
    """

    access_token: str
    expires_in: int
    identification_type: str
    identification: str

    def __repr__(self) -> str:
        return f"Token(expires_in={self.expires_in}, identification_type={self.identification_type!r})"


@dataclass(frozen=True, slots=True)
class DiscoveredCertificate:
    alias: str
    certificate: str


@dataclass(frozen=True, slots=True)
class HashToSign:
    """One SHA-256 digest to sign; ``id`` comes back with its signature, ``alias`` is shown by the PSC."""

    id: str
    alias: str
    digest: bytes


class PscBackend(Protocol):
    code: str
    label: str

    def credentials(self) -> Credentials:
        """The platform's client id and secret (instance secrets); ``PscError("not_configured")`` without them."""
        ...

    def authorize_url(
        self, *, credentials: Credentials, redirect_uri: str, state: str, code_challenge: str, lifetime: int
    ) -> str:
        """Where the professional authorizes ``signature_session`` for ``lifetime`` seconds; no network."""
        ...

    def exchange(self, *, credentials: Credentials, code: str, code_verifier: str, redirect_uri: str) -> Token:
        """The token for the code of the PSC's return (``POST /oauth/token``)."""
        ...

    def certificate(self, *, access_token: str) -> DiscoveredCertificate:
        """The certificate the professional authorized (``certificate-discovery``, ``from_authorization``)."""
        ...

    def sign(self, *, access_token: str, alias: str, hashes: tuple[HashToSign, ...]) -> dict[str, str]:
        """The RAW signature (Base64) of each hash, by its ``id`` (``POST /oauth/signature``)."""
        ...
