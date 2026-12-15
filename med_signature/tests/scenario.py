"""The scenario of the vault tests: one clinic with the vault, and a PSC double that signs with a test ICP.

A test module takes the fixtures by name (``ready = scenario.ready``): the app's tests are imported
as ``applications.med_signature.tests``, which a ``conftest.py`` here would not be. The double
stands in for the PSC behind ``backends.override``: the CI never calls a PSC.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

from applications.med_patients.service_api import PatientService
from skeleton.testing.jobs import run_pending_jobs

from .. import backends, certificates
from ..models import Authorization
from ..service_api import SignatureService
from . import pki

LIFETIME = 4 * 3600


@dataclass
class FakePsc:
    """A PSC that authorizes the CPF of ``identification`` and signs with the key of ``holder``."""

    code: str = "safeid"
    label: str = "SafeID"
    holder: tuple[Any, Any] = field(default_factory=pki.physician)
    identification: str = pki.CPF
    identification_type: str = "CPF"
    expires_in: int = 7 * 24 * 3600
    fail_exchange: str = ""
    fail_sign: str = ""
    configured: bool = True
    authorized: list[dict[str, Any]] = field(default_factory=list)
    signed: list[tuple[str, tuple[backends.HashToSign, ...]]] = field(default_factory=list)
    tokens: int = 0

    def credentials(self) -> backends.Credentials:
        if not self.configured:
            raise backends.PscError("not_configured")
        return backends.Credentials(client_id="client-test", client_secret="secret-test")  # noqa: S106

    def authorize_url(self, *, credentials, redirect_uri, state, code_challenge, lifetime) -> str:
        self.authorized.append(
            {"redirect_uri": redirect_uri, "state": state, "challenge": code_challenge, "lifetime": lifetime}
        )
        return f"https://psc.example.test/authorize?state={state}&lifetime={lifetime}"

    def exchange(self, *, credentials, code, code_verifier, redirect_uri) -> backends.Token:
        if self.fail_exchange:
            raise backends.PscError(self.fail_exchange)
        self.tokens += 1
        return backends.Token(
            access_token=f"token-{self.tokens}-{code}",
            expires_in=self.expires_in,
            identification_type=self.identification_type,
            identification=self.identification,
        )

    def certificate(self, *, access_token) -> backends.DiscoveredCertificate:
        return backends.DiscoveredCertificate(alias="ana-cloud", certificate=pki.pem(self.holder[1]))

    def sign(self, *, access_token, alias, hashes) -> dict[str, str]:
        if self.fail_sign:
            raise backends.PscError(self.fail_sign)
        self.signed.append((access_token, hashes))
        key = self.holder[0]
        from cryptography.hazmat.primitives import serialization

        private = key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        ).decode("ascii")
        return {item.id: certificates.sign_raw(private, item.digest) for item in hashes}


@dataclass
class Vault:
    clinic: Any
    psc: FakePsc

    @property
    def side(self) -> Any:
        return self.clinic.a

    def link(self, user: Any = None) -> Any:
        with self.clinic.as_user(user or self.side.doctor) as actor:
            return SignatureService().link_account(actor=actor, provider="safeid", idempotency_key="link")

    def authorize(self, certificate_id: Any, user: Any = None, *, lifetime: int = LIFETIME) -> Any:
        """The whole round trip at the PSC: prepare, the professional's return, the exchange."""
        user = user or self.side.doctor
        with self.clinic.as_user(user) as actor:
            started = SignatureService().authorize_url(
                actor=actor, certificate_id=certificate_id, return_url="/", lifetime=lifetime
            )
        run_pending_jobs()
        with self.clinic.as_user(user) as actor:
            pending = SignatureService().authorization(actor=actor, authorization_id=started.sysid)
            state = parse_qs(urlsplit(pending.authorize_url).query)["state"][0]
            SignatureService().complete_authorization(actor=actor, state=state, code="code-1")
        run_pending_jobs()
        with self.clinic.as_user(user) as actor:
            return SignatureService().authorization(actor=actor, authorization_id=started.sysid)

    def row(self, authorization_id: Any) -> Authorization:
        with self.clinic.as_system():
            return Authorization.objects.get(pk=authorization_id)


@pytest.fixture
def ready(clinic):
    """Organization A with the registry and the vault, read by the professionals and the physicians."""
    side = clinic.a
    groups = side.groups
    clinic.activate("med_signature")
    with clinic.as_user(side.admin) as admin:
        PatientService().setup(
            actor=admin,
            name="Pacientes",
            writer_group_ids=(groups["reception"], groups["professionals"]),
            reader_group_ids=(groups["finance"],),
            idempotency_key="patients",
        )
        SignatureService().setup(
            actor=admin,
            reader_group_ids=(groups["professionals"], groups["physicians"]),
            idempotency_key="vault",
        )
    return clinic


@pytest.fixture
def keyed(ready, settings):
    """``ready`` with the keyring of the app secrets, as a deployment has it (the key, the token)."""
    from cryptography.fernet import Fernet

    settings.APP_SECRET_ENCRYPTION_KEYS = [Fernet.generate_key().decode()]
    return ready


@pytest.fixture
def vault(keyed):
    psc = FakePsc()
    with backends.override("safeid", psc):
        yield Vault(clinic=keyed, psc=psc)
