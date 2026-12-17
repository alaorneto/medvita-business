"""Issuing the structured prescription into the chart and signing it with ICP-Brasil (#100).

The prescription of ``applications.med_prescription`` issues a clinical document of the Prontuário,
which needs the doctor's professional record (Agenda médica): that is why these scenarios are here,
across the apps. The signature is the Digital signature's, from the document's panel (#97), with the
app's ``FakePsc``; the core renders the PDF with the double of its PDF engine.
"""

from __future__ import annotations

from typing import Any

import pytest
from django.test import Client
from django.urls import reverse

from applications.med_prescription.service_api import DOCUMENT_KIND, PrescriptionService
from applications.med_prescription.tests import scenario as rx_scenario
from applications.med_records.service_api import RecordsService
from applications.med_scheduling.service_api import SchedulingService
from applications.med_signature import pades
from applications.med_signature.service_api import SignatureService
from applications.med_signature.tests import pki
from applications.med_signature.tests import scenario as signature_scenario
from skeleton.service_api import Conflict
from skeleton.service_api.access import AccessService
from skeleton.service_api.documents import DocumentService
from skeleton.testing.jobs import run_pending_jobs

from .records import render_record_pdf

ready = signature_scenario.ready
keyed = signature_scenario.keyed
vault = signature_scenario.vault

AMOXICILLIN = {
    "medication": "Amoxicilina",
    "presentation": "500 mg, cápsula",
    "quantity": "21 cápsulas",
    "route": "oral",
    "dosage": "Tomar 1 cápsula de 8 em 8 horas por 7 dias.",
}
CREAM = {
    "medication": "Creme de ureia 10%",
    "quantity": "1 bisnaga",
    "route": "tópico",
    "dosage": "Aplicar nas mãos à noite.",
}


def client_for(user):
    client = Client()
    client.force_login(user)
    return client


def professional(clinic: Any, side: Any) -> None:
    """The practice with the side's doctor: the Prontuário issues only with the professional's council."""
    with clinic.as_user(side.admin, side.organization) as admin:
        SchedulingService().setup(
            actor=admin,
            practice_name="Consultório Central",
            reader_group_ids=tuple(side.groups.values()),
            manager_group_ids=(side.groups["reception"],),
            idempotency_key="practice",
        )
        SchedulingService().register_professional(
            actor=admin,
            membership_user_id=side.doctor.pk,
            display_name="Dra. Ana",
            council_number="123456",
            council_state="SP",
            idempotency_key=f"doctor-{side.doctor.pk}",
        )


def prescribing(clinic: Any, *, registry: bool = True) -> rx_scenario.Rx:
    clinic.activate("med_prescription")
    rx_scenario.prepare(clinic, clinic.a, registry=registry)
    professional(clinic, clinic.a)
    chart_id, patient_id = rx_scenario.chart(clinic, clinic.a)
    return rx_scenario.Rx(clinic=clinic, chart_id=chart_id, patient_id=patient_id)


@pytest.fixture
def rx(clinic):
    return prescribing(clinic)


def grant_admin_reading(rx) -> None:
    """The administrator grants herself the reading of the clinic archive, which opens her its trail."""
    with rx.clinic.as_user(rx.side.admin) as admin:
        for archive in RecordsService().managed_archives(actor=admin):
            AccessService().grant_record_access(
                actor=admin,
                table_key="med_records.archive",
                record_id=archive.sysid,
                action="read",
                membership_user_id=admin.pk,
            )


def catalog_option(rx, query: str):
    with rx.doctor() as doctor:
        return PrescriptionService().search_medications(actor=doctor, query=query)


def issued(rx, *items) -> Any:
    info = rx.fill(rx.start(), *items)
    service = PrescriptionService()
    with rx.doctor() as doctor:
        review = service.review_prescription(
            actor=doctor, prescription_id=info.header.sysid, expected_revision=info.revision
        )
        return service.issue_prescription(
            actor=doctor, prescription_id=info.header.sysid, expected_revision=review.prescription.revision
        )


def test_the_doctor_prescribes_from_the_catalog_and_by_hand_and_issues_into_the_chart(rx):
    option = next(item for item in catalog_option(rx, "amoxicilina") if item.product == "AMOXICILINA")
    info = rx.start()
    assert info.writable and info.items == () and info.header.status == "draft"
    info = rx.fill(info, {**AMOXICILLIN, "product_ref": str(option.sysid)}, CREAM)
    assert [item.medication for item in info.items] == ["Amoxicilina", "Creme de ureia 10%"]
    service = PrescriptionService()
    with rx.doctor() as doctor:
        review = service.review_prescription(
            actor=doctor, prescription_id=info.header.sysid, expected_revision=info.revision
        )
        assert review.allergy_ids == ()
        issued = service.issue_prescription(
            actor=doctor, prescription_id=info.header.sysid, expected_revision=review.prescription.revision
        )
        assert issued.header.status == "issued" and not issued.writable and issued.header.issued_at
        document = RecordsService().document(actor=doctor, document_id=issued.header.document_id)
        headers = RecordsService().documents(actor=doctor, chart_id=rx.chart_id)
    assert document.header.kind == DOCUMENT_KIND and document.header.issued and document.header.seal_digest
    assert document.header.title == "Receita"
    assert "Paciente: Paciente Receita" in document.body
    assert "1. Amoxicilina, 500 mg, cápsula — 21 cápsulas" in document.body
    assert "Uso tópico" in document.body
    assert [item.sysid for item in headers if item.kind == DOCUMENT_KIND] == [document.header.sysid]
    with rx.doctor() as doctor, pytest.raises(Conflict) as error:
        service.update_prescription(
            actor=doctor, prescription_id=info.header.sysid, items=(CREAM,), expected_revision=issued.revision
        )
    assert error.value.code == "issued"


def test_a_cited_allergy_needs_confirmation(rx):
    with rx.doctor() as doctor:
        allergy = RecordsService().add_allergy(
            actor=doctor, chart_id=rx.chart_id, substance="Amoxicilina", severity="severe", idempotency_key="a1"
        )
    info = rx.fill(rx.start(), AMOXICILLIN)
    service = PrescriptionService()
    with rx.doctor() as doctor:
        review = service.review_prescription(
            actor=doctor, prescription_id=info.header.sysid, expected_revision=info.revision
        )
        assert review.allergy_ids == (allergy.sysid,)
        with pytest.raises(Conflict) as error:
            service.issue_prescription(
                actor=doctor, prescription_id=info.header.sysid, expected_revision=review.prescription.revision
            )
        assert error.value.code == "allergy" and "Amoxicilina" not in str(error.value)
        issued = service.issue_prescription(
            actor=doctor,
            prescription_id=info.header.sysid,
            expected_revision=review.prescription.revision,
            confirmed_allergy_ids=(allergy.sysid,),
        )
        document = RecordsService().document(actor=doctor, document_id=issued.header.document_id)
    assert issued.header.status == "issued" and document.header.allergy_confirmed


def test_reading_a_prescription_goes_to_the_chart_trail(rx):
    info = rx.fill(rx.start(), AMOXICILLIN)
    with rx.doctor() as doctor:
        PrescriptionService().prescription(actor=doctor, prescription_id=info.header.sysid)
    grant_admin_reading(rx)
    with rx.clinic.as_user(rx.side.admin) as admin:
        entries = RecordsService().access_log(actor=admin, chart_id=rx.chart_id).items
    assert any(
        entry.target_app == "med_prescription" and entry.target_id == info.header.sysid and entry.action == "read"
        for entry in entries
    )


def test_the_issue_page_leads_to_the_document(rx):
    organization = rx.side.organization.pk
    info = rx.fill(rx.start(), AMOXICILLIN)
    client = client_for(rx.side.doctor)
    edit = reverse("med_prescription:edit", args=(organization, info.header.sysid))
    fields = {f"items-0-{key}": value for key, value in AMOXICILLIN.items()}
    review = client.post(edit, {"expected_revision": info.revision, "item_count": 1, **fields, "action": "review"})
    assert review.status_code == 200
    with rx.doctor() as doctor:
        info = PrescriptionService().prescription(actor=doctor, prescription_id=info.header.sysid)
    response = client.post(
        reverse("med_prescription:issue", args=(organization, info.header.sysid)), {"expected_revision": info.revision}
    )
    assert response.status_code == 302
    assert response["Location"] == reverse("med_records:document", args=(organization, info.header.document_id))
    page = client.get(response["Location"])
    assert page.status_code == 200 and "Amoxicilina" in page.content.decode()
    chart = client.get(reverse("med_records:patient_section", args=(organization, rx.patient_id))).content.decode()
    assert "Abrir o documento" in chart and "Emitida" in chart


def test_the_issued_prescription_is_signed_with_icp_from_the_document_panel(vault):
    item = prescribing(vault.clinic, registry=False)
    linked = vault.link()
    vault.authorize(linked.sysid)
    prescription = issued(item, AMOXICILLIN)
    document_id = prescription.header.document_id
    pdf = render_record_pdf(item.clinic, "document", document_id)
    with item.doctor() as doctor:
        assert SignatureService().document_signing(actor=doctor, document_id=document_id).state == "signable"
    response = client_for(item.side.doctor).post(
        reverse("med_signature:document_sign", args=(item.clinic.org_a.pk, document_id))
    )
    assert response.status_code == 302
    run_pending_jobs()
    with item.doctor() as doctor:
        done = SignatureService().document_signing(actor=doctor, document_id=document_id)
        (signed,) = done.signatures
        content = DocumentService().content(actor=doctor, document_id=signed.signed_document_id)
        original = DocumentService().content(actor=doctor, document_id=pdf.sysid)
    assert done.state == "signed" and signed.status == "signed" and content.startswith(original)
    checked = pades.verify(content, trust_pems=(pki.pem(pki.root()[1]),), other_pems=(pki.pem(pki.intermediate()[1]),))
    assert checked.intact and checked.valid and checked.trusted


# ------------------------------------------------------------------------- controlled prescription (#101)

SERTRALINE = {
    "medication": "Cloridrato de sertralina",
    "presentation": "50 mg, comprimido",
    "quantity": "30 (trinta) comprimidos",
    "route": "oral",
    "dosage": "Tomar 1 comprimido pela manhã.",
}
CODEINE = {
    "medication": "Paracetamol + fosfato de codeína",
    "presentation": "500 mg + 30 mg",
    "quantity": "12 (doze) comprimidos",
    "route": "oral",
    "dosage": "1 comprimido de 6 em 6 horas se dor.",
}


def test_a_controlled_medicine_is_issued_as_the_special_prescription_in_two_copies(rx):
    prescription = issued(rx, SERTRALINE)
    assert prescription.header.kind == "special" and prescription.kind == "special"
    with rx.doctor() as doctor:
        document = RecordsService().document(actor=doctor, document_id=prescription.header.document_id)
    assert document.header.issued and document.header.kind == DOCUMENT_KIND
    assert document.header.title == "Receita de controle especial"
    first, second = document.body.split("2ª via - Orientação ao Paciente")
    assert first.startswith("1ª via - Retenção da Farmácia ou Drogaria")
    for copy in (first, second):
        assert "Paciente: Paciente Receita" in copy and "Avenida Paulista, 1000" in copy
        assert "Cloridrato de sertralina, 50 mg, comprimido — 30 (trinta) comprimidos" in copy
        assert "Identificação do comprador" in copy


def test_an_adendo_limit_is_confirmed_before_the_special_prescription(rx):
    info = rx.fill(rx.start(), CODEINE)
    service = PrescriptionService()
    with rx.doctor() as doctor:
        review = service.review_prescription(
            actor=doctor, prescription_id=info.header.sysid, expected_revision=info.revision
        )
        with pytest.raises(Conflict) as error:
            service.issue_prescription(
                actor=doctor, prescription_id=info.header.sysid, expected_revision=review.prescription.revision
            )
        assert error.value.code == "limit_unconfirmed"
        done = service.issue_prescription(
            actor=doctor,
            prescription_id=info.header.sysid,
            expected_revision=review.prescription.revision,
            limits_confirmed=True,
        )
    assert done.header.status == "issued" and done.header.kind == "special"


def test_the_review_page_asks_for_the_limit_and_issues(rx):
    organization = rx.side.organization.pk
    info = rx.fill(rx.start(), CODEINE)
    client = client_for(rx.side.doctor)
    edit = reverse("med_prescription:edit", args=(organization, info.header.sysid))
    fields = {f"items-0-{key}": value for key, value in CODEINE.items()}
    review = client.post(edit, {"expected_revision": info.revision, "item_count": 1, **fields, "action": "review"})
    html = review.content.decode()
    assert review.status_code == 200 and "Limite do adendo" in html and "limits_confirmed" in html
    assert "2ª via - Orientação ao Paciente" in html
    with rx.doctor() as doctor:
        info = PrescriptionService().prescription(actor=doctor, prescription_id=info.header.sysid)
    url = reverse("med_prescription:issue", args=(organization, info.header.sysid))
    refused = client.post(url, {"expected_revision": info.revision})
    assert refused.status_code == 409 and "Confirme que cada item" in refused.content.decode()
    done = client.post(url, {"expected_revision": info.revision, "limits_confirmed": "1"})
    assert done.status_code == 302
    assert done["Location"] == reverse("med_records:document", args=(organization, info.header.document_id))


# ------------------------------------------------------------------------------ alerts (#103)


def test_the_review_page_shows_the_cores_allergy_alert_and_still_issues(rx):
    with rx.doctor() as doctor:
        RecordsService().add_allergy(
            actor=doctor, chart_id=rx.chart_id, substance="Amoxicilina", severity="severe", idempotency_key="a1"
        )
        RecordsService().add_medication(
            actor=doctor, chart_id=rx.chart_id, name="Amoxicilina", dose="500 mg", idempotency_key="m1"
        )
    organization = rx.side.organization.pk
    info = rx.fill(rx.start(), AMOXICILLIN)
    client = client_for(rx.side.doctor)
    edit = reverse("med_prescription:edit", args=(organization, info.header.sysid))
    fields = {f"items-0-{key}": value for key, value in AMOXICILLIN.items()}
    review = client.post(edit, {"expected_revision": info.revision, "item_count": 1, **fields, "action": "review"})
    html = review.content.decode()
    assert review.status_code == 200
    assert "Aviso de alergia" in html and "confirmed_allergy" in html and "GRAVE" in html
    assert "Medicamento já em uso" in html
    with rx.doctor() as doctor:
        info = PrescriptionService().prescription(actor=doctor, prescription_id=info.header.sysid)
        (allergy,) = RecordsService().allergies(actor=doctor, chart_id=rx.chart_id)
    url = reverse("med_prescription:issue", args=(organization, info.header.sysid))
    done = client.post(url, {"expected_revision": info.revision, "confirmed_allergy": str(allergy.sysid)})
    assert done.status_code == 302
    assert done["Location"] == reverse("med_records:document", args=(organization, info.header.document_id))


def test_without_allergy_the_review_page_has_no_alert(rx):
    organization = rx.side.organization.pk
    info = rx.fill(rx.start(), CREAM)
    client = client_for(rx.side.doctor)
    edit = reverse("med_prescription:edit", args=(organization, info.header.sysid))
    fields = {f"items-0-{key}": value for key, value in CREAM.items()}
    review = client.post(edit, {"expected_revision": info.revision, "item_count": 1, **fields, "action": "review"})
    html = review.content.decode()
    assert review.status_code == 200 and "Aviso de alergia" not in html and "Medicamento já em uso" not in html
