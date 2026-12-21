"""The RNDS's token asked with the clinic's A1 in the vault of the Assinatura digital app (#40).

Only the system, in a job of an app of ``A1_APPS``, reaches the A1: the job of the
Interoperabilidade hands its chain and key, in memory, to the client certificate of the token's
call (``tls_identity``). The RNDS is the app's double; the CI never calls it.
"""

from __future__ import annotations

import uuid

import pytest

from applications.med_interop import backends
from applications.med_interop.service_api import InteropService
from applications.med_interop.tests import scenario as interop
from applications.med_signature.service_api import SignatureService
from applications.med_signature.tests import pki, scenario
from skeleton.service_api import Conflict, Forbidden

ready = scenario.ready
keyed = scenario.keyed


@pytest.fixture
def practice(keyed):
    rnds = interop.FakeRnds()
    with backends.override(rnds):
        built = interop.build(keyed, rnds)
        with keyed.as_user(keyed.a.admin) as admin:
            a1 = SignatureService().register_company_certificate(
                actor=admin, pfx_base64=pki.pfx_b64(*pki.company()), password=pki.PFX_PASSWORD, idempotency_key="a1"
            )
            InteropService().configure(
                actor=admin,
                cnes=interop.CNES,
                requester_id=interop.REQUESTER,
                environment="homologation",
                uf="SP",
                certificate_id=a1.sysid,
            )
        yield built


def test_the_token_is_asked_with_the_clinic_a1(practice):
    found = practice.dose(practice.patient())
    assert practice.get(found.sysid).status == "sent"
    (identity,) = practice.rnds.identities
    assert "PRIVATE KEY" not in repr(identity)
    assert identity.certificate_chain_pem.count("BEGIN CERTIFICATE") >= 2
    assert "PRIVATE KEY" in identity.private_key_pem


def test_a_certificate_outside_the_vault_is_refused(practice):
    with practice.clinic.as_user(practice.side.admin) as admin:
        current = InteropService().settings(actor=admin)
        with pytest.raises(Conflict) as error:
            InteropService().configure(
                actor=admin,
                cnes=interop.CNES,
                requester_id=interop.REQUESTER,
                environment="homologation",
                uf="SP",
                certificate_id=uuid.uuid4(),
                expected_revision=current.revision,
            )
    assert error.value.code == "certificate_unusable"


def test_a_person_never_reaches_the_a1(practice):
    with practice.clinic.as_user(practice.side.admin) as admin:
        certificate_id = InteropService().settings(actor=admin).certificate_id
        with pytest.raises(Forbidden):
            SignatureService().tls_identity(actor=admin, certificate_id=certificate_id)
