"""The certificate vault (#95): the professional's account at the PSC, the clinic's A1 and the signatures.

``clinic.as_system`` is the context a job of another app runs in (``actor=None``). The PSC is the
double of ``scenario.FakePsc``: nothing here reaches the network.
"""

from __future__ import annotations

import hashlib
import re
from datetime import timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound
from skeleton.testing.jobs import run_pending_jobs

from .. import certificates, service_api
from ..models import Authorization, Certificate, SignatureUse
from ..service_api import SignatureService
from . import pki, scenario

ready = scenario.ready
keyed = scenario.keyed
vault = scenario.vault
APP_DIR = Path(__file__).resolve().parents[1]
DIGESTS = tuple(hashlib.sha256(f"documento {n}".encode()).hexdigest() for n in range(3))
INLINE_SCRIPT = re.compile(r"<script(?![^>]*\bsrc=)", re.IGNORECASE)


def client_for(user):
    client = Client()
    client.force_login(user)
    return client


def register_a1(clinic, *, key_certificate=None, password=pki.PFX_PASSWORD, key="a1"):
    key_certificate = key_certificate or pki.company()
    with clinic.as_user(clinic.a.admin) as admin:
        return SignatureService().register_company_certificate(
            actor=admin, pfx_base64=pki.pfx_b64(*key_certificate), password=password, idempotency_key=key
        )


@pytest.fixture
def a1_apps(monkeypatch):
    """Let this test module stand for the NFS-e: the A1 is used only by an app of ``A1_APPS``."""
    monkeypatch.setattr(service_api, "A1_APPS", frozenset({"med_signature"}))


# ---------------------------------------------------------------- vault


def test_pages_use_only_the_services():
    source = (APP_DIR / "views.py").read_text(encoding="utf-8")
    assert ".objects" not in source and "authorized_queryset" not in source


def test_the_setup_creates_one_vault_read_by_the_groups(keyed):
    side = keyed.a
    with keyed.as_user(side.admin) as admin:
        again = SignatureService().setup(actor=admin, idempotency_key="vault")
        assert again.writable
        with pytest.raises(Conflict):
            SignatureService().setup(actor=admin, idempotency_key="other")
    with keyed.as_user(side.doctor) as doctor:
        assert not SignatureService().vault(actor=doctor).writable
    with keyed.as_user(side.finance) as finance, pytest.raises(NotFound):
        SignatureService().vault(actor=finance)
    with keyed.as_user(keyed.b.admin, keyed.org_b) as other:
        assert not SignatureService().is_set_up(actor=other)


# ---------------------------------------------------------------- the clinic's A1


def test_the_clinic_registers_its_e_cnpj_without_keeping_the_file_or_the_password(keyed):
    info = register_a1(keyed)
    assert info.kind == "company" and info.status == "active" and info.not_after > timezone.now()
    with keyed.as_system():
        row = Certificate.objects.get(pk=info.sysid)
        assert row.private_key.reveal().startswith("-----BEGIN PRIVATE KEY-----")
        assert len(certificates.split_pem(row.chain_pem)) == 2
        stored = " ".join(str(getattr(row, item.attname)) for item in Certificate._meta.concrete_fields)
    assert pki.PFX_PASSWORD not in stored and "PRIVATE KEY" not in stored
    with keyed.as_user(keyed.a.admin) as admin:
        assert [item.sysid for item in SignatureService().certificates(actor=admin)] == [info.sysid]
        chain = SignatureService().certificate_chain(actor=admin, certificate_id=info.sysid)
        assert "PRIVATE" not in chain.certificate + "".join(chain.chain)
    with keyed.as_user(keyed.a.doctor) as doctor:
        assert SignatureService().certificates(actor=doctor) == ()
        with pytest.raises(NotFound):
            SignatureService().certificate_chain(actor=doctor, certificate_id=info.sysid)


def test_a_new_a1_retires_the_previous_one_and_erases_its_key(keyed):
    first = register_a1(keyed)
    again = register_a1(keyed, key="a1-again")
    assert again.sysid == first.sysid
    second = register_a1(keyed, key_certificate=pki.issue(common="CLINICA NOVA", cnpj=pki.CNPJ), key="a1-new")
    with keyed.as_system():
        old = Certificate.objects.get(pk=first.sysid)
        assert old.status == "retired" and not old.private_key
        assert Certificate.objects.get(pk=second.sysid).status == "active"


@pytest.mark.parametrize(
    ("make", "password", "field"),
    [
        (pki.company, "senha-errada", "password"),
        (pki.physician, pki.PFX_PASSWORD, "pfx"),
        (lambda: pki.issue(common="VENCIDO", cnpj=pki.CNPJ, days=-1, starts=-30), pki.PFX_PASSWORD, "pfx"),
    ],
)
def test_a_bad_a1_is_refused_with_the_reason(keyed, make, password, field):
    with pytest.raises(InvalidInput) as error:
        register_a1(keyed, key_certificate=make(), password=password)
    assert field in error.value.errors
    assert password not in str(error.value.errors)


def test_only_who_changes_the_vault_registers_the_a1(keyed):
    with keyed.as_user(keyed.a.doctor) as doctor, pytest.raises(Forbidden):
        SignatureService().register_company_certificate(
            actor=doctor, pfx_base64=pki.pfx_b64(*pki.company()), password=pki.PFX_PASSWORD, idempotency_key="a1"
        )


def test_the_system_signs_with_the_a1_for_an_authorized_app_once_per_key(keyed, a1_apps):
    info = register_a1(keyed)
    with keyed.as_system() as system:
        signed = SignatureService().sign_digests(
            actor=system, certificate_id=info.sysid, digests=DIGESTS, purpose="med_nfse.invoice", idempotency_key="n1"
        )
        assert [item.digest for item in signed] == list(DIGESTS)
        pem = Certificate.objects.get(pk=info.sysid).certificate_pem
        assert all(certificates.verify_raw(pem, bytes.fromhex(item.digest), item.signature) for item in signed)
        again = SignatureService().sign_digests(
            actor=system, certificate_id=info.sysid, digests=DIGESTS, purpose="med_nfse.invoice", idempotency_key="n1"
        )
        assert again == signed
        uses = list(SignatureUse.objects.filter(certificate_id=info.sysid).order_by("position"))
        assert [use.digest for use in uses] == list(DIGESTS)
        assert {use.caller_app for use in uses} == {"med_signature"} and {use.requested_by for use in uses} == {None}
        with pytest.raises(Conflict) as error:
            SignatureService().sign_digests(
                actor=system,
                certificate_id=info.sysid,
                digests=DIGESTS[:1],
                purpose="med_nfse.invoice",
                idempotency_key="n1",
            )
        assert error.value.code == "idempotency_mismatch"


def test_the_a1_is_never_used_by_a_person_nor_by_an_app_outside_the_list(keyed):
    info = register_a1(keyed)
    with keyed.as_system() as system, pytest.raises(Forbidden):
        SignatureService().sign_digests(
            actor=system, certificate_id=info.sysid, digests=DIGESTS, purpose="med_nfse.invoice", idempotency_key="x"
        )
    with keyed.as_user(keyed.a.admin) as admin, pytest.raises(Forbidden):
        SignatureService().sign_digests(
            actor=admin, certificate_id=info.sysid, digests=DIGESTS, purpose="med_nfse.invoice", idempotency_key="x"
        )
    with keyed.as_user(keyed.a.doctor) as doctor, pytest.raises(NotFound):
        SignatureService().sign_digests(
            actor=doctor, certificate_id=info.sysid, digests=DIGESTS, purpose="med_nfse.invoice", idempotency_key="x"
        )


@pytest.mark.parametrize(
    "digests", [(), ("ABC",), (DIGESTS[0].upper(),), tuple(DIGESTS[0] for _ in range(51)), list(DIGESTS)]
)
def test_digests_are_one_to_fifty_lowercase_sha256(keyed, a1_apps, digests):
    info = register_a1(keyed)
    with keyed.as_system() as system, pytest.raises(InvalidInput):
        SignatureService().sign_digests(
            actor=system, certificate_id=info.sysid, digests=digests, purpose="med_nfse.invoice", idempotency_key="d"
        )


def test_the_a1_signs_sha1_digests_only_for_the_system(keyed, a1_apps):
    """#9: the XMLDSig RSA-SHA1 of the national NFS-e signs SHA-1 digests, never for a person."""
    info = register_a1(keyed)
    digest = hashlib.sha1(b"infDPS").hexdigest()  # noqa: S324 - the layout's XMLDSig
    with keyed.as_system() as system:
        signed = SignatureService().sign_digests(
            actor=system,
            certificate_id=info.sysid,
            digests=(digest,),
            purpose="med_nfse.dps",
            idempotency_key="s1",
            algorithm="sha1",
        )
        pem = Certificate.objects.get(pk=info.sysid).certificate_pem
        assert certificates.verify_raw(pem, bytes.fromhex(digest), signed[0].signature, "sha1")
        assert not certificates.verify_raw(pem, bytes.fromhex(digest), signed[0].signature)
        with pytest.raises(InvalidInput):
            SignatureService().sign_digests(
                actor=system,
                certificate_id=info.sysid,
                digests=DIGESTS,
                purpose="med_nfse.dps",
                idempotency_key="s2",
                algorithm="sha1",
            )
        with pytest.raises(InvalidInput):
            SignatureService().sign_digests(
                actor=system,
                certificate_id=info.sysid,
                digests=(digest,),
                purpose="med_nfse.dps",
                idempotency_key="s3",
                algorithm="md5",
            )
    with keyed.as_user(keyed.a.admin) as admin, pytest.raises(Forbidden):
        SignatureService().sign_digests(
            actor=admin,
            certificate_id=info.sysid,
            digests=(digest,),
            purpose="med_nfse.dps",
            idempotency_key="s4",
            algorithm="sha1",
        )


def test_the_tls_identity_is_the_a1_chain_and_key_only_for_the_system_of_an_authorized_app(keyed, a1_apps):
    info = register_a1(keyed)
    with keyed.as_system() as system:
        identity = SignatureService().tls_identity(actor=system, certificate_id=info.sysid)
        row = Certificate.objects.get(pk=info.sysid)
    assert identity.certificate_chain_pem.startswith(row.certificate_pem)
    assert "PRIVATE KEY" in identity.private_key_pem and "PRIVATE" not in repr(identity)
    with keyed.as_user(keyed.a.admin) as admin, pytest.raises(Forbidden):
        SignatureService().tls_identity(actor=admin, certificate_id=info.sysid)


def test_the_tls_identity_is_refused_to_an_app_outside_the_list(keyed):
    info = register_a1(keyed)
    with keyed.as_system() as system, pytest.raises(Forbidden):
        SignatureService().tls_identity(actor=system, certificate_id=info.sysid)


# ---------------------------------------------------------------- the professional's account at the PSC


def test_the_professional_authorizes_at_the_psc_and_signs_with_the_session(vault):
    linked = vault.link()
    assert linked.status == "pending" and linked.not_after is None
    with vault.clinic.as_user(vault.side.doctor) as doctor, pytest.raises(Conflict):
        SignatureService().link_account(actor=doctor, provider="safeid", idempotency_key="link-2")
    done = vault.authorize(linked.sysid)
    assert done.status == "active" and done.authorize_url == ""
    assert timedelta(hours=3, minutes=59) < done.expires_at - timezone.now() <= timedelta(hours=4)
    sent = vault.psc.authorized[0]
    assert sent["redirect_uri"] == (
        "https://medvita.example.test" + reverse("med_signature:psc_return", args=(vault.clinic.org_a.pk,))
    )
    assert sent["lifetime"] == scenario.LIFETIME and pki.CPF not in str(sent)
    row = vault.row(done.sysid)
    assert row.access_token.reveal() == "token-1-code-1" and not row.code and not row.code_verifier
    assert "token-1" not in repr(row.access_token) and len(row.state_digest) == 64
    with vault.clinic.as_user(vault.side.doctor) as doctor:
        [mine] = SignatureService().certificates(actor=doctor)
        assert mine.status == "active" and mine.authorized_until == done.expires_at
        assert mine.authorization_id == done.sysid and "ANA MEDICA" in mine.subject_name
        signed = SignatureService().sign_digests(
            actor=doctor,
            certificate_id=linked.sysid,
            digests=DIGESTS,
            purpose="med_records.encounter",
            idempotency_key="e1",
        )
        again = SignatureService().sign_digests(
            actor=doctor,
            certificate_id=linked.sysid,
            digests=DIGESTS,
            purpose="med_records.encounter",
            idempotency_key="e1",
        )
    assert again == signed and len(vault.psc.signed) == 1
    token, hashes = vault.psc.signed[0]
    assert token == "token-1-code-1" and [item.digest.hex() for item in hashes] == list(DIGESTS)
    with vault.clinic.as_system():
        pem = Certificate.objects.get(pk=linked.sysid).certificate_pem
        assert SignatureUse.objects.filter(authorization_id=done.sysid).count() == 3
    assert all(certificates.verify_raw(pem, bytes.fromhex(item.digest), item.signature) for item in signed)


def test_nobody_else_uses_or_completes_a_professional_authorization(vault):
    linked = vault.link()
    other = vault.clinic.add_member(vault.side, "outra-medica@clinic.example.test", "professionals")
    with vault.clinic.as_user(other) as actor:
        with pytest.raises(NotFound):
            SignatureService().authorize_url(actor=actor, certificate_id=linked.sysid, lifetime=3600)
        assert SignatureService().certificates(actor=actor) == ()
    with vault.clinic.as_user(vault.side.doctor) as doctor:
        started = SignatureService().authorize_url(actor=doctor, certificate_id=linked.sysid, lifetime=3600)
    run_pending_jobs()
    with vault.clinic.as_user(vault.side.doctor) as doctor:
        url = SignatureService().authorization(actor=doctor, authorization_id=started.sysid).authorize_url
    state = parse_qs(urlsplit(url).query)["state"][0]
    with vault.clinic.as_user(other) as actor:
        with pytest.raises(NotFound):
            SignatureService().complete_authorization(actor=actor, state=state, code="stolen")
        with pytest.raises(NotFound):
            SignatureService().authorization(actor=actor, authorization_id=started.sysid)
    with vault.clinic.as_user(vault.side.doctor) as doctor:
        SignatureService().complete_authorization(actor=doctor, state=state, code="code-1")
        with pytest.raises(NotFound):
            SignatureService().complete_authorization(actor=doctor, state=state, code="code-1")
    run_pending_jobs()
    with vault.clinic.as_user(other) as actor, pytest.raises(NotFound):
        SignatureService().sign_digests(
            actor=actor,
            certificate_id=linked.sysid,
            digests=DIGESTS,
            purpose="med_records.encounter",
            idempotency_key="e1",
        )


@pytest.mark.parametrize("lifetime", [60, 299, 43201, 7 * 24 * 3600, "3600"])
def test_the_authorization_lives_from_five_minutes_to_twelve_hours(vault, lifetime):
    linked = vault.link()
    with vault.clinic.as_user(vault.side.doctor) as doctor, pytest.raises(InvalidInput):
        SignatureService().authorize_url(actor=doctor, certificate_id=linked.sysid, lifetime=lifetime)


@pytest.mark.parametrize("return_url", ["https://elsewhere.example.test/", "//elsewhere.example.test/", "javascript:x"])
def test_the_return_path_stays_in_the_instance(vault, return_url):
    linked = vault.link()
    with vault.clinic.as_user(vault.side.doctor) as doctor, pytest.raises(InvalidInput):
        SignatureService().authorize_url(actor=doctor, certificate_id=linked.sysid, return_url=return_url)


@pytest.mark.parametrize(
    ("change", "error"),
    [
        ({"identification": pki.OTHER_CPF}, "holder_mismatch"),
        ({"identification_type": "CNPJ", "identification": pki.CNPJ}, "not_a_person"),
        ({"holder": pki.company(), "identification": ""}, "not_a_person"),
        ({"holder": pki.issue(common="VENCIDO", cpf=pki.CPF, days=-1, starts=-30)}, "certificate_expired"),
        ({"fail_exchange": "denied"}, "denied"),
    ],
)
def test_an_authorization_that_does_not_check_out_keeps_nothing(vault, change, error):
    for name, value in change.items():
        setattr(vault.psc, name, value)
    linked = vault.link()
    done = vault.authorize(linked.sysid)
    assert done.status == "failed" and done.error == error
    row = vault.row(done.sysid)
    assert not row.access_token and not row.code and not row.code_verifier
    with vault.clinic.as_system():
        assert Certificate.objects.get(pk=linked.sysid).certificate_pem == ""


def test_the_professional_who_does_not_authorize_at_the_psc_ends_it(vault):
    linked = vault.link()
    with vault.clinic.as_user(vault.side.doctor) as doctor:
        started = SignatureService().authorize_url(actor=doctor, certificate_id=linked.sysid, lifetime=3600)
    run_pending_jobs()
    state = vault.psc.authorized[0]["state"]
    with vault.clinic.as_user(vault.side.doctor) as doctor:
        done = SignatureService().complete_authorization(actor=doctor, state=state, error="user_denied")
    assert done.sysid == started.sysid and done.status == "failed" and done.error == "denied"


def test_without_a_live_session_the_signature_asks_for_a_new_authorization(vault):
    linked = vault.link()
    with vault.clinic.as_user(vault.side.doctor) as doctor:
        with pytest.raises(Conflict) as error:
            SignatureService().sign_digests(
                actor=doctor,
                certificate_id=linked.sysid,
                digests=DIGESTS,
                purpose="med_records.encounter",
                idempotency_key="e1",
            )
    assert error.value.code == "certificate_inactive"
    first = vault.authorize(linked.sysid)
    vault.psc.fail_sign = "unauthorized"
    with vault.clinic.as_user(vault.side.doctor) as doctor, pytest.raises(Conflict) as error:
        SignatureService().sign_digests(
            actor=doctor,
            certificate_id=linked.sysid,
            digests=DIGESTS,
            purpose="med_records.encounter",
            idempotency_key="e2",
        )
    assert error.value.code == "authorization_required"
    with vault.clinic.as_system():
        assert not SignatureUse.objects.exists()
    # The new authorization ends the one the PSC no longer takes, and erases its token.
    vault.psc.fail_sign = ""
    second = vault.authorize(linked.sysid)
    old = vault.row(first.sysid)
    assert old.status == "ended" and old.error == "replaced" and not old.access_token
    with vault.clinic.as_user(vault.side.doctor) as doctor:
        SignatureService().sign_digests(
            actor=doctor,
            certificate_id=linked.sysid,
            digests=DIGESTS,
            purpose="med_records.encounter",
            idempotency_key="e2",
        )
    assert vault.psc.signed[-1][0] == "token-2-code-1" and second.status == "active"


def test_the_holder_ends_the_session_and_retires_the_account(vault):
    linked = vault.link()
    first = vault.authorize(linked.sysid)
    with vault.clinic.as_user(vault.side.doctor) as doctor:
        ended = SignatureService().end_authorization(actor=doctor, authorization_id=first.sysid)
    assert ended.status == "ended" and not vault.row(first.sysid).access_token
    second = vault.authorize(linked.sysid)
    with vault.clinic.as_user(vault.side.doctor) as doctor:
        current = SignatureService().certificates(actor=doctor)[0]
        retired = SignatureService().retire_certificate(
            actor=doctor, certificate_id=linked.sysid, expected_revision=current.revision
        )
        assert retired.status == "retired"
        assert SignatureService().certificates(actor=doctor) == ()
    row = vault.row(second.sysid)
    assert row.status == "ended" and row.error == "retired" and not row.access_token


# ---------------------------------------------------------------- sweep


def test_the_sweep_erases_expired_tokens_and_warns_of_expiry_once(vault, monkeypatch):
    from skeleton.service_api.notifications import NotificationService

    from ..jobs import sweep_job

    sent = []
    monkeypatch.setattr(NotificationService, "notify", lambda self, **kwargs: sent.append(kwargs))
    vault.psc.holder = pki.issue(common="ANA MEDICA:12345678909", cpf=pki.CPF, days=20)
    linked = vault.link()
    done = vault.authorize(linked.sysid)
    with vault.clinic.as_system():
        Authorization.objects.filter(pk=done.sysid).update(expires_at=timezone.now() - timedelta(minutes=1))
        sweep_job()
        sweep_job()
        assert Certificate.objects.get(pk=linked.sysid).expiry_notified_at is not None
    assert [item["type_code"] for item in sent] == ["med_signature.certificate_expiring"]
    assert sent[0]["recipients"].users == (vault.side.doctor.pk,) and pki.CPF not in str(sent[0]["payload"])
    row = vault.row(done.sysid)
    assert row.status == "ended" and row.error == "expired" and not row.access_token


# ---------------------------------------------------------------- pages


def test_the_professional_page_and_the_psc_round_trip(vault):
    org = vault.clinic.org_a.pk
    client = client_for(vault.side.doctor)
    page = client.get(reverse("med_signature:mine", args=(org,)))
    assert page.status_code == 200 and not INLINE_SCRIPT.search(page.content.decode())
    assert client.post(reverse("med_signature:mine_link", args=(org,)), {"provider": "safeid"}).status_code == 302
    with vault.clinic.as_user(vault.side.doctor) as doctor:
        [linked] = SignatureService().certificates(actor=doctor)
    started = client.post(reverse("med_signature:mine_authorize", args=(org, linked.sysid)), {"lifetime": "3600"})
    assert started.status_code == 302 and "/authorizations/" in started["Location"]
    waiting = client.get(started["Location"])
    assert waiting.status_code == 200 and b'http-equiv="refresh"' in waiting.content
    run_pending_jobs()
    to_psc = client.get(started["Location"])
    assert to_psc.status_code == 302 and to_psc["Location"].startswith("https://psc.example.test/")
    state = parse_qs(urlsplit(to_psc["Location"]).query)["state"][0]
    back = client.get(reverse("med_signature:psc_return", args=(org,)), {"state": state, "code": "code-9"})
    assert back.status_code == 302
    run_pending_jobs()
    finished = client.get(back["Location"])
    assert finished.status_code == 302
    page = client.get(reverse("med_signature:mine", args=(org,)))
    content = page.content.decode()
    assert "Autorizada até" in content and "token-" not in content and "code-9" not in content
    assert pki.CPF not in content


def test_a_refused_authorization_signs_nothing_and_says_what_to_do(vault):
    """#230: the way back is the person's own "Assinatura digital", with what to do next."""
    org = vault.clinic.org_a.pk
    client = client_for(vault.side.doctor)
    mine = reverse("med_signature:mine", args=(org,))
    linked = vault.link()
    started = client.post(reverse("med_signature:mine_authorize", args=(org, linked.sysid)), {"lifetime": "3600"})
    waiting = client.get(started["Location"]).content.decode()
    assert f'href="{mine}"' in waiting and "Nenhum documento é assinado" in waiting
    run_pending_jobs()
    to_psc = client.get(started["Location"])
    state = parse_qs(urlsplit(to_psc["Location"]).query)["state"][0]
    back = client.get(reverse("med_signature:psc_return", args=(org,)), {"state": state, "error": "access_denied"})
    ended = client.get(back["Location"], follow=True)
    text = ended.content.decode()
    assert "Nenhum documento foi assinado. Você não autorizou no provedor. Autorize de novo" in text
    assert state not in text and "Sem sessão autorizada" in text


def test_only_the_readers_see_the_pages(vault):
    org = vault.clinic.org_a.pk
    assert client_for(vault.side.finance).get(reverse("med_signature:mine", args=(org,))).status_code == 404
    # The core refuses its administration screens to who is not an administrator (403).
    assert client_for(vault.side.doctor).get(reverse("med_signature:settings", args=(org,))).status_code in {403, 404}
    admin = client_for(vault.side.admin)
    settings_page = admin.get(reverse("med_signature:settings", args=(org,)))
    assert settings_page.status_code == 200 and "Prontuário" in settings_page.content.decode()


def test_the_settings_page_takes_the_a1_file(keyed):
    from django.core.files.uploadedfile import SimpleUploadedFile

    org = keyed.org_a.pk
    admin = client_for(keyed.a.admin)
    upload = SimpleUploadedFile("a1.pfx", pki.pfx(*pki.company()), content_type="application/x-pkcs12")
    sent = admin.post(reverse("med_signature:settings", args=(org,)), {"pfx": upload, "password": pki.PFX_PASSWORD})
    assert sent.status_code == 302
    page = admin.get(reverse("med_signature:settings", args=(org,))).content.decode()
    assert "CLINICA TESTE LTDA" in page and pki.PFX_PASSWORD not in page and "PRIVATE KEY" not in page
    wrong = SimpleUploadedFile("a1.pfx", pki.pfx(*pki.company()), content_type="application/x-pkcs12")
    refused = admin.post(reverse("med_signature:settings", args=(org,)), {"pfx": wrong, "password": "errada"})
    assert refused.status_code == 400 and "A senha não abre" in refused.content.decode()


def test_the_expiry_notice_reaches_the_inbox_of_who_reads_the_vault(vault):
    """The core's fan-out runs in system context: the re-check still finds who reads the vault (#199)."""
    from skeleton.service_api.notifications import NotificationService
    from skeleton.testing.jobs import run_pending_jobs

    from ..jobs import sweep_job

    vault.psc.holder = pki.issue(common="ANA MEDICA:12345678909", cpf=pki.CPF, days=20)
    linked = vault.link()
    vault.authorize(linked.sysid)
    with vault.clinic.as_system():
        sweep_job()
    run_pending_jobs()
    with vault.clinic.as_user(vault.side.doctor) as doctor:
        assert NotificationService().unread_count(actor=doctor) >= 1
