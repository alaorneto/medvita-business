"""Signing the signed encounter and the issued clinical document from their panels (#97).

The same signature as the laudo's (#160), on the two other sealed records of the Prontuário that have
a core PDF since Medvita Core v0.19.0 (alaorneto/medvita-core#402): the author signs; whoever reads the
record sees the signatures; the reception does not read it. The PSC is the app's ``FakePsc``; the core
renders the PDF with the double of its PDF engine.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from django.test import Client
from django.urls import reverse

from applications.med_records.service_api import RecordsService
from applications.med_signature import pades
from applications.med_signature.models import DocumentSignature
from applications.med_signature.service_api import SignatureService
from applications.med_signature.tests import pki, scenario
from skeleton.service_api import Conflict, Forbidden, NotFound
from skeleton.service_api.documents import DocumentService
from skeleton.testing.jobs import run_pending_jobs

from .records import issued_document, prepare_records, render_record_pdf, signed_encounter

ready = scenario.ready
keyed = scenario.keyed
vault = scenario.vault

# kind -> (slot of the Prontuário, the panel's code, the page, the panel listing, the record's id argument).
KINDS = {
    "encounter": ("med_signature.encounter", "med_records:encounter", "encounter_panels", "encounter_id"),
    "document": ("med_signature.document", "med_records:document", "document_panels", "document_id"),
}


def client_for(user):
    client = Client()
    client.force_login(user)
    return client


def record(vault, kind, *, pdf=True):
    """The vault with the doctor's account authorized and a sealed record of ``kind``, with its PDF by default."""
    clinic = vault.clinic
    prepare_records(clinic, vault.side)
    info = signed_encounter(clinic) if kind == "encounter" else issued_document(clinic)
    rendered = render_record_pdf(clinic, kind, info.header.sysid) if pdf else None
    return SimpleNamespace(clinic=clinic, side=vault.side, kind=kind, id=info.header.sysid, pdf=rendered, vault=vault)


def authorized(vault):
    linked = vault.link()
    vault.authorize(linked.sysid)
    return linked


def situation(item, user=None):
    method = SignatureService().encounter_signing if item.kind == "encounter" else SignatureService().document_signing
    with item.clinic.as_user(user or item.side.doctor) as actor:
        return method(actor=actor, **{KINDS[item.kind][3]: item.id})


def sign(item, user=None):
    service = SignatureService()
    method = service.sign_encounter if item.kind == "encounter" else service.sign_clinical_document
    with item.clinic.as_user(user or item.side.doctor) as actor:
        return method(actor=actor, **{KINDS[item.kind][3]: item.id})


def panels(item, user=None):
    _code, _page, listing, argument = KINDS[item.kind]
    with item.clinic.as_user(user or item.side.doctor) as actor:
        return {panel.code for panel in getattr(RecordsService(), listing)(actor=actor, **{argument: item.id})}


def page(item, user=None):
    response = client_for(user or item.side.doctor).get(
        reverse(KINDS[item.kind][1], args=(item.clinic.org_a.pk, item.id))
    )
    assert response.status_code == 200
    return response.content.decode()


def sign_url(item):
    return reverse(f"med_signature:{item.kind}_sign", args=(item.clinic.org_a.pk, item.id))


@pytest.mark.parametrize("kind", ["encounter", "document"])
def test_the_author_signs_from_the_panel_and_downloads_the_signed_pdf(vault, kind):
    authorized(vault)
    item = record(vault, kind)
    assert situation(item).state == "signable" and situation(item).document_id == item.pdf.sysid
    assert KINDS[kind][0] in panels(item)
    html = page(item)
    assert "Assinar com ICP" in html and sign_url(item) in html and "ainda não foi assinado" in html
    response = client_for(item.side.doctor).post(sign_url(item))
    assert response.status_code == 302 and response["Location"].endswith(f"/{item.id}/")
    assert situation(item).state == "signing"
    again = sign(item)  # Asking again while it is on its way gives the same signature.
    run_pending_jobs()
    done = situation(item)
    assert done.state == "signed" and done.kind == kind and done.record_id == item.id
    (signed,) = done.signatures
    assert (signed.sysid, signed.status, signed.document_id) == (again.sysid, "signed", item.pdf.sysid)
    html = page(item)
    assert "Assinar com ICP" not in html and "Assinado digitalmente" in html
    download = reverse(
        f"med_records:{kind}_pdf_download", args=(item.clinic.org_a.pk, item.id, signed.signed_document_id)
    )
    assert download in html
    assert client_for(item.side.doctor).get(download).status_code == 302
    with item.clinic.as_user(item.side.doctor) as doctor:
        content = DocumentService().content(actor=doctor, document_id=signed.signed_document_id)
        original = DocumentService().content(actor=doctor, document_id=item.pdf.sysid)
    assert content.startswith(original)
    checked = pades.verify(content, trust_pems=(pki.pem(pki.root()[1]),), other_pems=(pki.pem(pki.intermediate()[1]),))
    assert checked.intact and checked.valid and checked.trusted
    with pytest.raises(Conflict) as caught:
        sign(item)
    assert caught.value.code == "already_signed"


@pytest.mark.parametrize("kind", ["encounter", "document"])
def test_another_professional_sees_the_signature_but_does_not_sign(vault, kind):
    authorized(vault)
    item = record(vault, kind)
    other = item.clinic.add_member(item.side, "outra-medica@clinic.example.test", "professionals", "physicians")
    assert situation(item, other).state == "not_author"
    assert KINDS[kind][0] not in panels(item, other), "nothing to show to someone else before a signature"
    assert client_for(other).post(sign_url(item)).status_code == 404
    with pytest.raises(Forbidden):
        sign(item, other)
    client_for(item.side.doctor).post(sign_url(item))
    run_pending_jobs()
    assert KINDS[kind][0] in panels(item, other)
    html = page(item, other)
    assert "Assinado digitalmente" in html and "Assinar com ICP" not in html and "por você" not in html
    # The reception does not read the record: neither the panel, the service nor the action.
    assert client_for(item.side.reception).post(sign_url(item)).status_code == 404
    with pytest.raises(NotFound):
        situation(item, item.side.reception)
    with item.clinic.as_system():
        assert DocumentSignature.objects.count() == 1


@pytest.mark.parametrize("kind", ["encounter", "document"])
def test_without_a_pdf_the_author_is_told_to_generate_it(vault, kind):
    authorized(vault)
    item = record(vault, kind, pdf=False)
    assert situation(item).state == "no_pdf"
    words = "Gere o PDF do atendimento" if kind == "encounter" else "Gere o PDF do documento"
    html = page(item)
    assert words in html and "Assinar com ICP" not in html
    response = client_for(item.side.doctor).post(sign_url(item), follow=True)
    assert words in response.content.decode()
    item.pdf = render_record_pdf(item.clinic, kind, item.id)
    assert situation(item).state == "signable"


def test_a_replaced_document_is_not_signed(vault):
    authorized(vault)
    item = record(vault, "document")
    records = RecordsService()
    with item.clinic.as_user(item.side.doctor) as doctor:
        draft = records.replace_document(actor=doctor, document_id=item.id, idempotency_key="substitui")
        records.issue_document(actor=doctor, document_id=draft.header.sysid, expected_revision=draft.header.revision)
    replaced = situation(item)
    assert replaced.state == "replaced" and replaced.replaced_by_code
    html = page(item)
    assert "Este documento foi substituído" in html and "Assinar com ICP" not in html
    with item.clinic.as_system():
        assert not DocumentSignature.objects.exists()


def test_a_draft_has_no_signing(vault):
    """A draft encounter and a draft document: nothing to sign, NotFound."""
    clinic = vault.clinic
    item = record(vault, "encounter", pdf=False)
    records = RecordsService()
    with clinic.as_user(vault.side.doctor) as doctor:
        chart_id = records.encounter(actor=doctor, encounter_id=item.id).header.chart_id
        draft = records.start_encounter(actor=doctor, chart_id=chart_id, idempotency_key="rascunho")
        document = records.draft_document(
            actor=doctor, chart_id=chart_id, kind="med_records.certificate", idempotency_key="rascunho-doc"
        )
        with pytest.raises(NotFound):
            SignatureService().encounter_signing(actor=doctor, encounter_id=draft.header.sysid)
        with pytest.raises(NotFound):
            SignatureService().sign_clinical_document(actor=doctor, document_id=document.header.sysid)
