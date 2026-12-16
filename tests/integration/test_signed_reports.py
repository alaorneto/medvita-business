"""Signing the issued exam report from its panel (#160): the executante signs, the others see the signatures.

A scenario across apps: the Prontuário (the laudo, its PDF in the core and the slot
``med_records.report_panels``), the Agenda (the doctor the laudo names) and the Assinatura digital. The
PSC is the app's ``FakePsc``; the core renders the PDF with the double of its PDF engine.
"""

from __future__ import annotations

import re
from datetime import timedelta
from types import SimpleNamespace

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from applications.med_records.service_api import RecordsService
from applications.med_scheduling.service_api import SchedulingService
from applications.med_signature import pades
from applications.med_signature.models import Certificate, DocumentSignature
from applications.med_signature.service_api import SignatureService
from applications.med_signature.tests import pki, scenario
from skeleton.service_api import Conflict, Forbidden, NotFound
from skeleton.service_api.documents import DocumentService
from skeleton.testing.jobs import run_pending_jobs

from .records import issued_report, prepare_records, render_report_pdf

ready = scenario.ready
keyed = scenario.keyed
vault = scenario.vault

PANEL = "med_signature.report"


@pytest.fixture
def laudo(vault):
    """The vault with the doctor's account authorized at the PSC and an issued report with its PDF."""
    prepare_records(vault.clinic, vault.side)
    linked = vault.link()
    vault.authorize(linked.sysid)
    vault.certificate_id = linked.sysid
    vault.report = issued_report(vault.clinic)
    vault.pdf = render_report_pdf(vault.clinic, vault.report.header.sysid)
    return vault


def client_for(user):
    client = Client()
    client.force_login(user)
    return client


def situation(laudo, user=None):
    with laudo.clinic.as_user(user or laudo.side.doctor) as actor:
        return SignatureService().report_signing(actor=actor, report_id=laudo.report.header.sysid)


def panels(laudo, user=None):
    with laudo.clinic.as_user(user or laudo.side.doctor) as actor:
        return {
            item.code: item for item in RecordsService().report_panels(actor=actor, report_id=laudo.report.header.sysid)
        }


def page(laudo, user=None):
    url = reverse("med_records:report", args=(laudo.clinic.org_a.pk, laudo.report.header.sysid))
    response = client_for(user or laudo.side.doctor).get(url)
    assert response.status_code == 200
    return response.content.decode()


def sign_url(laudo, report_id=None):
    return reverse("med_signature:report_sign", args=(laudo.clinic.org_a.pk, report_id or laudo.report.header.sysid))


def colleague(laudo):
    """Another physician of A who reads the same clinical archive."""
    return laudo.clinic.add_member(laudo.side, "outra-medica@clinic.example.test", "professionals", "physicians")


def test_the_author_signs_the_laudo_from_its_panel_and_downloads_the_signed_pdf(laudo):
    assert situation(laudo).state == "signable"
    assert situation(laudo).document_id == laudo.pdf.sysid
    assert PANEL in panels(laudo)
    html = page(laudo)
    assert "Assinar com ICP" in html and sign_url(laudo) in html
    response = client_for(laudo.side.doctor).post(sign_url(laudo))
    assert response.status_code == 302
    assert response["Location"].endswith(f"/reports/{laudo.report.header.sysid}/")
    assert situation(laudo).state == "signing"
    # Asking again while it is on its way gives the same signature.
    with laudo.clinic.as_user(laudo.side.doctor) as doctor:
        again = SignatureService().sign_report(actor=doctor, report_id=laudo.report.header.sysid)
    run_pending_jobs()
    done = situation(laudo)
    assert done.state == "signed"
    (signed,) = done.signatures
    assert (signed.sysid, signed.status, signed.document_id) == (again.sysid, "signed", laudo.pdf.sysid)
    html = page(laudo)
    assert "Assinar com ICP" not in html and "Assinado digitalmente" in html
    download = reverse(
        "med_records:report_pdf_download",
        args=(laudo.clinic.org_a.pk, laudo.report.header.sysid, signed.signed_document_id),
    )
    assert download in html
    with laudo.clinic.as_user(laudo.side.doctor) as doctor:
        content = DocumentService().content(actor=doctor, document_id=signed.signed_document_id)
        original = DocumentService().content(actor=doctor, document_id=laudo.pdf.sysid)
    assert content.startswith(original)
    checked = pades.verify(content, trust_pems=(pki.pem(pki.root()[1]),), other_pems=(pki.pem(pki.intermediate()[1]),))
    assert checked.intact and checked.valid and checked.trusted and checked.policy_oid == pades.POLICY_OID
    with pytest.raises(Conflict) as caught, laudo.clinic.as_user(laudo.side.doctor) as doctor:
        SignatureService().sign_report(actor=doctor, report_id=laudo.report.header.sysid)
    assert caught.value.code == "already_signed"


def test_another_professional_sees_the_signature_but_does_not_sign(laudo):
    other = colleague(laudo)
    assert situation(laudo, other).state == "not_author"
    assert PANEL not in panels(laudo, other), "nothing to show to someone else before a signature"
    assert client_for(other).post(sign_url(laudo)).status_code == 404
    with pytest.raises(Forbidden), laudo.clinic.as_user(other) as actor:
        SignatureService().sign_report(actor=actor, report_id=laudo.report.header.sysid)
    client_for(laudo.side.doctor).post(sign_url(laudo))
    run_pending_jobs()
    assert PANEL in panels(laudo, other)
    html = page(laudo, other)
    assert "Assinado digitalmente" in html and "Assinar com ICP" not in html and "por você" not in html
    # The reception does not read the report: neither the page nor the action.
    assert client_for(laudo.side.reception).post(sign_url(laudo)).status_code == 404
    with laudo.clinic.as_system():
        assert DocumentSignature.objects.count() == 1


def test_a_laudo_replaced_by_its_correction_is_not_signed(laudo):
    records = RecordsService()
    with laudo.clinic.as_user(laudo.side.doctor) as doctor:
        correction = records.rectify_report(
            actor=doctor, report_id=laudo.report.header.sysid, reason="Valor corrigido.", idempotency_key="retifica"
        )
        records.issue_report(
            actor=doctor, report_id=correction.header.sysid, expected_revision=correction.header.revision
        )
    replaced = situation(laudo)
    assert replaced.state == "replaced" and replaced.replaced_by_code
    html = page(laudo)
    assert "substituído por uma retificação" in html and "Assinar com ICP" not in html
    response = client_for(laudo.side.doctor).post(sign_url(laudo), follow=True)
    assert "substituído por uma retificação" in response.content.decode()
    with laudo.clinic.as_system():
        assert not DocumentSignature.objects.exists()


def test_an_expired_certificate_is_refused_with_a_clear_message(laudo):
    with laudo.clinic.as_system():
        row = Certificate.objects.get(pk=laudo.certificate_id)
        row.not_after = timezone.now() - timedelta(days=1)
        row.save()
    expired = situation(laudo)
    assert (expired.state, expired.certificate_id) == ("certificate_expired", laudo.certificate_id)
    html = page(laudo)
    assert "O seu certificado venceu" in html and "Venceu em" in html and "Assinar com ICP" not in html
    response = client_for(laudo.side.doctor).post(sign_url(laudo), follow=True)
    assert "O seu certificado venceu" in response.content.decode()
    with laudo.clinic.as_system():
        assert not DocumentSignature.objects.exists()


def test_the_author_is_told_what_is_missing_before_signing(vault):
    """No account, then no session, then no PDF: each says what to do, and none offers the button."""
    clinic = vault.clinic
    prepare_records(clinic, vault.side)
    report = issued_report(clinic)
    laudo = SimpleNamespace(clinic=clinic, side=vault.side, report=report)
    assert situation(laudo).state == "no_account"
    html = page(laudo)
    assert "Ligue a sua conta" in html and reverse("med_signature:mine", args=(clinic.org_a.pk,)) in html
    linked = vault.link()
    assert situation(laudo).state == "authorization_required"
    assert "Autorize uma sessão" in page(laudo)
    vault.authorize(linked.sysid)
    assert situation(laudo).state == "no_pdf"
    html = page(laudo)
    assert "Gere o PDF do laudo" in html and "Assinar com ICP" not in html
    with pytest.raises(Conflict) as caught, clinic.as_user(vault.side.doctor) as doctor:
        SignatureService().sign_report(actor=doctor, report_id=report.header.sysid)
    assert caught.value.code == "no_pdf"
    render_report_pdf(clinic, report.header.sysid)
    assert situation(laudo).state == "signable"


def test_after_a_failure_the_author_signs_again(laudo):
    laudo.psc.fail_sign = "unauthorized"
    client_for(laudo.side.doctor).post(sign_url(laudo))
    run_pending_jobs()
    failed = situation(laudo)
    assert [item.status for item in failed.signatures] == ["failed"]
    assert "o provedor recusou a sessão" in page(laudo)
    laudo.psc.fail_sign = ""
    laudo.authorize(laudo.certificate_id)
    assert situation(laudo).state == "signable"
    client_for(laudo.side.doctor).post(sign_url(laudo))
    run_pending_jobs()
    assert [item.status for item in situation(laudo).signatures] == ["signed", "failed"]


@pytest.fixture
def both(vault):
    clinic = vault.clinic
    person = clinic.shared_person("laudo-slots", "professionals", "physicians")
    for side in (clinic.a, clinic.b):
        prepare_records(clinic, side)
        with clinic.as_user(side.admin, side.organization) as admin:
            SchedulingService().register_professional(
                actor=admin,
                membership_user_id=person.pk,
                display_name="Dra. Contrato",
                council_number="654321",
                council_state="SP",
                idempotency_key=f"shared-{person.pk}",
            )
    contract = SimpleNamespace(a=clinic.org_a, b=clinic.org_b, admin_a=clinic.a.admin)
    return SimpleNamespace(clinic=clinic, person=person, scenario=contract)


def test_the_report_panel_keeps_the_slot_contract(both, monkeypatch):
    """The steps of the core's ``assert_slot_contract``, one by one, all but the 4th.

    The kit's step 4 disables the slot's owner (the Prontuário, a member of the Medvita suite) without
    disabling first the apps outside the suite that depend on it, and the core refuses
    (alaorneto/skeleton#1402). Until it is fixed, this test runs the other steps by hand.
    """
    from django.core.checks import run_checks

    clinic = both.clinic
    person = both.person
    report_a = issued_report(clinic, clinic.a, key="contrato-a", author=person).header.sysid
    report_b = issued_report(clinic, clinic.b, key="contrato-b", author=person).header.sysid

    def seen(user, organization, report_id):
        with clinic.as_user(user, organization) as actor:
            return {item.code for item in RecordsService().report_panels(actor=actor, report_id=report_id)}

    # 0. The declaration checks of the slots pass.
    assert not [item for item in run_checks() if item.id in ("skeleton.E055", "skeleton.E056")]
    # 1. The author sees it.
    assert PANEL in seen(person, clinic.org_a, report_a)
    # 2. Default deny: the reception does not read the report.
    with pytest.raises(NotFound):
        seen(clinic.a.reception, clinic.org_a, report_a)
    # 3. The Assinatura digital disabled in A hides it; enabled again shows it.
    clinic.deactivate("med_signature", clinic.org_a)
    assert PANEL not in seen(person, clinic.org_a, report_a)
    clinic.activate("med_signature", clinic.org_a)
    assert PANEL in seen(person, clinic.org_a, report_a)
    # 5. Organization B: seen with a subject of B, nothing with a subject of A.
    assert PANEL in seen(person, clinic.org_b, report_b)
    with pytest.raises(NotFound):
        seen(person, clinic.org_b, report_a)
    with pytest.raises(NotFound), clinic.as_user(person, clinic.org_b) as actor:
        SignatureService().report_signing(actor=actor, report_id=report_a)
    # 7. The panel's links carry only the organization and the report.
    laudo = SimpleNamespace(
        clinic=clinic, side=clinic.a, report=SimpleNamespace(header=SimpleNamespace(sysid=report_a))
    )
    html = page(laudo, person)
    assert "Ligue a sua conta" in html
    links = set(re.findall(r'(?:href|action)="(/[^"]*med_signature[^"]*)"', html))
    assert links and all(
        set(re.findall(r"[0-9a-f-]{36}", link)) <= {str(clinic.org_a.pk), str(report_a)} for link in links
    )
    # 6. A context that raises never takes the page down: the page answers and the panel is gone.

    def broken(self, **kwargs):
        raise RuntimeError("falhou")

    monkeypatch.setattr(SignatureService, "report_signing", broken)
    html = page(laudo, person)
    assert "Ligue a sua conta" not in html
