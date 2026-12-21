"""The NFS-e signed by the clinic's A1 in the vault of the Assinatura digital app (#13, #15).

Only the system, in a job of an app of ``A1_APPS``, reaches the A1: the DPS is signed with RSA-SHA1
by ``sign_digests`` and the call to the issuer carries the A1 as its client certificate
(``tls_identity``). The issuer is the NFS-e app's double; the CI never calls it.
"""

from __future__ import annotations

import base64
import re
from datetime import date

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding

from applications.med_nfse import backends, dps
from applications.med_nfse.service_api import NfseService
from applications.med_nfse.tests import scenario as nfse
from applications.med_signature.service_api import SignatureService
from applications.med_signature.tests import pki, scenario
from skeleton.service_api import Forbidden

ready = scenario.ready
keyed = scenario.keyed


@pytest.fixture
def practice(keyed):
    issuer = nfse.FakeIssuer()
    with backends.override(issuer):
        built = nfse.build(keyed, issuer)
        with keyed.as_user(keyed.a.admin) as admin:
            a1 = SignatureService().register_company_certificate(
                actor=admin, pfx_base64=pki.pfx_b64(*pki.company()), password=pki.PFX_PASSWORD, idempotency_key="a1"
            )
            NfseService().configure_emitter(
                actor=admin,
                enabled=True,
                mode="review",
                environment="restricted",
                cnpj=pki.CNPJ,
                municipality="3550308",
                starts_on=date(2025, 1, 1),
                certificate_id=a1.sysid,
            )
        yield built


def test_the_dps_is_signed_by_the_clinic_a1(practice, monkeypatch):
    identities = []

    def submit(*, environment, identity, signed_dps):
        identities.append(identity)
        practice.issuer.sent.append(signed_dps)
        key = nfse.access_key(1)
        return backends.Submission(backends.ISSUED, nfse.nfse_xml(key, 1))

    monkeypatch.setattr(practice.issuer, "submit", submit)
    practice.pay(practice.patient())
    practice.review()
    practice.emit(practice.only())
    assert practice.only().status == "issued"
    (identity,) = identities
    assert "PRIVATE KEY" not in repr(identity)
    assert identity.certificate_chain_pem.count("BEGIN CERTIFICATE") >= 2
    (document,) = practice.issuer.sent
    info = re.search(r"<SignedInfo>.*?</SignedInfo>", document, re.DOTALL).group(0)
    canonical = info.replace("<SignedInfo>", f'<SignedInfo xmlns="{dps.DSIG_NS}">', 1)
    value = re.search(r"<SignatureValue>(.*?)</SignatureValue>", document).group(1)
    _key, certificate = pki.company()
    certificate.public_key().verify(
        base64.b64decode(value),
        canonical.encode(),
        padding.PKCS1v15(),
        hashes.SHA1(),  # noqa: S303 - the layout's XMLDSig is RSA-SHA1
    )


def test_no_person_reaches_the_a1_for_tls_or_sha1(practice):
    with practice.clinic.as_user(practice.side.admin) as admin:
        [a1] = [item for item in SignatureService().certificates(actor=admin) if item.kind == "company"]
        with pytest.raises(Forbidden):
            SignatureService().tls_identity(actor=admin, certificate_id=a1.sysid)
        with pytest.raises(Forbidden):
            SignatureService().sign_digests(
                actor=admin,
                certificate_id=a1.sysid,
                digests=("0" * 40,),
                purpose="med_nfse.dps",
                idempotency_key="sha1",
                algorithm="sha1",
            )
