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

from applications.med_prescription.models import Prescription
from applications.med_prescription.service_api import DOCUMENT_KIND, PrescriptionService
from applications.med_prescription.tests import scenario as rx_scenario
from applications.med_records.service_api import RecordsService
from applications.med_scheduling.service_api import SchedulingService
from applications.med_signature import pades
from applications.med_signature.service_api import SignatureService
from applications.med_signature.tests import pki
from applications.med_signature.tests import scenario as signature_scenario
from skeleton.service_api import Conflict, NotFound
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


def reach_clinic(clinic: Any) -> None:
    """The phone and the address of the practice, for the foot of the pages a patient opens."""
    with clinic.as_user(clinic.a.admin) as admin:
        practice = SchedulingService().practice(actor=admin)
        SchedulingService().update_practice(
            actor=admin,
            changes=(("phone", "(61) 3333-0000"), ("address", "Rua A, 10"), ("city", "Brasília"), ("state", "DF")),
            expected_revision=practice.revision,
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


def issued(rx, *items, key: str = "rx") -> Any:
    info = rx.fill(rx.start(key), *items)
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


def test_the_prescription_of_an_encounter_is_issued_back_into_it(rx):
    """#230: "Emitir" returns to the draft, where the patient's documents are; signing warns of a draft prescription."""
    organization = rx.side.organization.pk
    client = client_for(rx.side.doctor)
    with rx.doctor() as doctor:
        encounter = RecordsService().start_encounter(actor=doctor, chart_id=rx.chart_id, idempotency_key="e1").header
        info = PrescriptionService().start_prescription(
            actor=doctor, chart_id=rx.chart_id, encounter_id=encounter.sysid, idempotency_key="in"
        )
    info = rx.fill(info, AMOXICILLIN)
    sign = client.get(reverse("med_records:encounter_sign", args=(organization, encounter.sysid))).content.decode()
    assert "está em rascunho" in sign and "Amoxicilina" not in sign
    edit = reverse("med_prescription:edit", args=(organization, info.header.sysid))
    fields = {f"items-0-{key}": value for key, value in AMOXICILLIN.items()}
    review = client.post(edit, {"expected_revision": info.revision, "item_count": 1, **fields, "action": "review"})
    html = review.content.decode()
    assert "Emitir e voltar ao atendimento" in html and 'type="checkbox"' not in html
    with rx.doctor() as doctor:
        info = PrescriptionService().prescription(actor=doctor, prescription_id=info.header.sysid)
        assert RecordsService().document(actor=doctor, document_id=info.header.document_id).header.encounter_id == (
            encounter.sysid
        )
    done = client.post(
        reverse("med_prescription:issue", args=(organization, info.header.sysid)), {"expected_revision": info.revision}
    )
    back = reverse("med_records:encounter_edit", args=(organization, encounter.sysid))
    assert done.status_code == 302 and done["Location"] == back
    page = client.get(back).content.decode()
    share = reverse("med_prescription:share", args=(organization, info.header.sysid))
    assert f'action="{share}"' in page and "emitida às" in page
    assert reverse("med_records:document_print", args=(organization, info.header.document_id)) in page
    sign = client.get(reverse("med_records:encounter_sign", args=(organization, encounter.sysid))).content.decode()
    assert "a assinatura do atendimento não a emite" not in sign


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


# ------------------------------------------------------------------------------ patient's link (#104)

PUBLIC_URL = "https://clinica.example.test"


def emailed(clinic: Any, *, preference: str = "email", consent: bool = True) -> rx_scenario.Rx:
    """The prescribing clinic with a patient who is reached by e-mail (Medvita Core's contact consent)."""
    from applications.med_patients.service_api import PatientInput, PatientService

    prescribing(clinic)
    side = clinic.a
    with clinic.as_user(side.reception, side.organization) as reception:
        patient = PatientService().create(
            actor=reception,
            data=PatientInput(
                full_name="Joana Receita",
                email="joana@paciente.example.test",
                phone="+5511987654321",
                contact_preference=preference,
                **rx_scenario.ADDRESS,
            ),
        )
        if consent:
            PatientService().grant_consent(
                actor=reception,
                patient_id=patient.sysid,
                purpose="med_patients.contact",
                collected_via="paper",
                idempotency_key=f"grant-{patient.sysid}",
            )
    with clinic.as_user(side.doctor, side.organization) as doctor:
        opened = RecordsService().open_chart(actor=doctor, patient_id=patient.sysid)
    return rx_scenario.Rx(clinic=clinic, chart_id=opened.sysid, patient_id=patient.sysid)


@pytest.fixture
def public(settings):
    settings.SKELETON_PUBLIC_URL = PUBLIC_URL


def share(item, prescription) -> Any:
    with item.doctor() as doctor:
        return PrescriptionService().share_prescription(actor=doctor, prescription_id=prescription.header.sysid)


def test_the_patient_gets_the_link_by_email_and_downloads_the_pdf(clinic, public, mailoutbox):
    item = emailed(clinic)
    prescription = issued(item, AMOXICILLIN)
    with pytest.raises(Conflict) as pending:
        share(item, prescription)
    assert pending.value.code == "pdf_pending"
    pdf = render_record_pdf(item.clinic, "document", prescription.header.document_id, key="med_prescription")
    shared = share(item, prescription)
    assert shared.sent and shared.channel == "email" and not shared.signed and shared.url.startswith(PUBLIC_URL)
    assert "url=" not in repr(shared)
    run_pending_jobs()
    (mail,) = mailoutbox
    # The e-mail goes by Medvita Core's notice (#183), with its subject.
    assert mail.to == ["joana@paciente.example.test"] and mail.subject == "Aviso da clínica"
    assert shared.url in mail.body and "Joana" in mail.body and "Amoxicilina" not in mail.body
    response = Client().get(shared.url.removeprefix(PUBLIC_URL))
    assert response.status_code == 200 and response["Content-Type"] == "application/pdf"
    with item.doctor() as doctor:
        original = DocumentService().content(actor=doctor, document_id=pdf.sysid)
        info = PrescriptionService().prescription(actor=doctor, prescription_id=prescription.header.sysid)
    assert b"".join(response.streaming_content if response.streaming else [response.content]) == original
    assert info.sharing.active and info.sharing.channel == "email" and info.sharing.sent_at is not None


def test_an_expired_link_is_refused(clinic, public, monkeypatch):
    from datetime import timedelta

    from django.utils import timezone

    item = emailed(clinic)
    prescription = issued(item, AMOXICILLIN)
    render_record_pdf(item.clinic, "document", prescription.header.document_id)
    shared = share(item, prescription)
    assert shared.expires_at - timezone.now() > timedelta(days=29)
    later = shared.expires_at + timedelta(minutes=1)
    monkeypatch.setattr(timezone, "now", lambda: later)
    response = Client().get(shared.url.removeprefix(PUBLIC_URL))
    assert response.get("Content-Type") != "application/pdf"
    with item.doctor() as doctor:
        info = PrescriptionService().prescription(actor=doctor, prescription_id=prescription.header.sysid)
    assert not info.sharing.active


def test_a_new_link_revokes_the_old_one_and_revoking_stops_the_download(clinic, public):
    item = emailed(clinic)
    prescription = issued(item, AMOXICILLIN)
    render_record_pdf(item.clinic, "document", prescription.header.document_id)
    first = share(item, prescription)
    second = share(item, prescription)
    assert first.url != second.url
    assert Client().get(first.url.removeprefix(PUBLIC_URL)).get("Content-Type") != "application/pdf"
    assert Client().get(second.url.removeprefix(PUBLIC_URL))["Content-Type"] == "application/pdf"
    with item.doctor() as doctor:
        PrescriptionService().revoke_link(actor=doctor, prescription_id=prescription.header.sysid)
    assert Client().get(second.url.removeprefix(PUBLIC_URL)).get("Content-Type") != "application/pdf"


def test_a_link_the_app_refuses_says_how_to_reach_the_clinic(clinic, public):
    """The link is live in the core and is no longer the prescription's: its page has no patient nor medicine."""
    item = emailed(clinic)
    reach_clinic(clinic)
    prescription = issued(item, AMOXICILLIN)
    render_record_pdf(item.clinic, "document", prescription.header.document_id)
    path = share(item, prescription).url.removeprefix(PUBLIC_URL)
    with clinic.as_system(clinic.org_a):
        row = Prescription.objects.get(pk=prescription.header.sysid)
        row.link_id = None
        row.save(update_fields={"link_id"})
    page = Client().get(path)
    html = page.content.decode()
    assert page.status_code == 404 and "Este link não abre mais a receita" in html
    assert 'href="tel:6133330000"' in html and "Rua A, 10, Brasília/DF" in html
    assert "Joana" not in html and "Amoxicilina" not in html


def test_without_a_sender_for_the_channel_the_link_is_shown_once_in_the_page(clinic, public, mailoutbox):
    item = emailed(clinic, preference="whatsapp")
    prescription = issued(item, AMOXICILLIN)
    render_record_pdf(item.clinic, "document", prescription.header.document_id)
    organization = item.side.organization.pk
    client = client_for(item.side.doctor)
    document = client.get(reverse("med_records:document", args=(organization, prescription.header.document_id)))
    html = document.content.decode()
    assert "Entregar ao paciente" in html and "A receita ainda não foi enviada ao paciente." in html
    response = client.post(reverse("med_prescription:share", args=(organization, prescription.header.sysid)))
    page = response.content.decode()
    assert response.status_code == 200 and "no-store" in response["Cache-Control"]
    assert "A clínica não tem envio automático pelo canal preferido do paciente." in page
    assert f'value="{PUBLIC_URL}/l/' in page
    run_pending_jobs()
    assert mailoutbox == []
    again = client.get(reverse("med_records:document", args=(organization, prescription.header.document_id)))
    assert "Entregue por quem prescreveu." in again.content.decode() and "/l/" not in again.content.decode()


def test_without_contact_consent_nothing_goes_by_email(clinic, public, mailoutbox):
    item = emailed(clinic, consent=False)
    prescription = issued(item, AMOXICILLIN)
    render_record_pdf(item.clinic, "document", prescription.header.document_id)
    shared = share(item, prescription)
    run_pending_jobs()
    assert not shared.sent and shared.reason == "no_consent" and mailoutbox == []


def test_with_messages_the_link_goes_by_whatsapp_without_the_prescription_knowing(clinic, public, settings):
    """#183 and #184: Medvita Core hands the notice to the Messages app, which the prescription never imports."""
    from cryptography.fernet import Fernet

    from applications.med_messages import backends
    from applications.med_messages.service_api import MessagesService
    from applications.med_messages.tests.scenario import FakeBackend

    settings.APP_SECRET_ENCRYPTION_KEYS = [Fernet.generate_key().decode()]
    item = emailed(clinic, preference="whatsapp")
    clinic.activate("med_messages")
    with clinic.as_user(item.side.admin, item.side.organization) as admin:
        MessagesService().setup(actor=admin, idempotency_key="center")
    prescription = issued(item, AMOXICILLIN)
    render_record_pdf(item.clinic, "document", prescription.header.document_id)
    with backends.override("whatsapp", FakeBackend()) as whatsapp:
        shared = share(item, prescription)
        run_pending_jobs()
    assert shared.sent and shared.channel == "whatsapp" and shared.reason == ""
    (sent,) = whatsapp.sent
    assert sent.to.endswith("11987654321") and sent.template == "medvita_aviso_clinica"
    (text,) = sent.variables
    assert shared.url in text and "Joana" in text and "Amoxicilina" not in text and "\n" not in text
    organization = item.side.organization.pk
    page = client_for(item.side.doctor).get(
        reverse("med_records:document", args=(organization, prescription.header.document_id))
    )
    assert "Enviado por WhatsApp em" in page.content.decode()


def test_the_signed_pdf_is_the_one_the_patient_gets(vault, settings, mailoutbox):
    settings.SKELETON_PUBLIC_URL = PUBLIC_URL
    item = prescribing(vault.clinic, registry=False)
    linked = vault.link()
    vault.authorize(linked.sysid)
    prescription = issued(item, AMOXICILLIN)
    document_id = prescription.header.document_id
    render_record_pdf(item.clinic, "document", document_id)
    client_for(item.side.doctor).post(reverse("med_signature:document_sign", args=(item.clinic.org_a.pk, document_id)))
    run_pending_jobs()
    shared = share(item, prescription)
    with item.doctor() as doctor:
        (signed,) = SignatureService().document_signing(actor=doctor, document_id=document_id).signatures
        content = DocumentService().content(actor=doctor, document_id=signed.signed_document_id)
    response = Client().get(shared.url.removeprefix(PUBLIC_URL))
    assert shared.signed and response["Content-Type"] == "application/pdf"
    assert b"".join(response.streaming_content if response.streaming else [response.content]) == content


# ------------------------------------------------------------------------------ replacement (#230, medvita-core#477)


def document_editor(item: Any, document_id: Any) -> str:
    return reverse("med_prescription:document_editor", args=(item.side.organization.pk, document_id))


def replace(item: Any, prescription: Any) -> Any:
    """The draft that takes the place of an issued prescription, started by the button of the page."""
    url = document_editor(item, prescription.header.document_id)
    started = client_for(item.side.doctor).post(url)
    assert started.status_code == 302
    with item.doctor() as doctor:
        draft = PrescriptionService().draft_for_document(actor=doctor, document_id=prescription.header.document_id)
        assert started["Location"] == reverse("med_prescription:edit", args=(item.side.organization.pk, draft.sysid))
        return PrescriptionService().prescription(actor=doctor, prescription_id=draft.sysid)


def review_and_issue(item: Any, info: Any) -> Any:
    service = PrescriptionService()
    with item.doctor() as doctor:
        review = service.review_prescription(
            actor=doctor, prescription_id=info.header.sysid, expected_revision=info.revision
        )
        return service.issue_prescription(
            actor=doctor, prescription_id=info.header.sysid, expected_revision=review.prescription.revision
        )


def test_an_issued_prescription_is_replaced_by_a_structured_one(rx):
    old, client = issued(rx, AMOXICILLIN, CREAM), client_for(rx.side.doctor)
    organization, document_id = rx.side.organization.pk, old.header.document_id
    url, common = (
        document_editor(rx, document_id),
        reverse("med_records:document_replace", args=(organization, document_id)),
    )
    assert client.get(common)["Location"] == url
    assert url in client.get(reverse("med_records:document", args=(organization, document_id))).content.decode()

    def documents() -> list[Any]:
        with rx.doctor() as doctor:
            return [
                (item.sysid, item.revision) for item in RecordsService().documents(actor=doctor, chart_id=rx.chart_id)
            ]

    before = documents()
    page = client.get(url)
    assert page.status_code == 200 and "Começar a substituição" in page.content.decode()
    assert "com os mesmos medicamentos" in page.content.decode()
    assert client.post(common, {"idempotency_key": "r"}).status_code == 409 and documents() == before
    draft = replace(rx, old)
    assert [item.medication for item in draft.items] == ["Amoxicilina", "Creme de ureia 10%"]
    # Asked again, by the button or by the address, it is the same draft that goes on.
    assert client.get(url)["Location"] == client.post(url)["Location"] and len(documents()) == 2
    edit = reverse("med_prescription:edit", args=(organization, draft.header.sysid))
    assert "Esta receita substitui o documento" in client.get(edit).content.decode()
    new = review_and_issue(rx, rx.fill(draft, CREAM))
    with rx.doctor() as doctor:
        records = RecordsService()
        header = records.document_header(actor=doctor, document_id=new.header.document_id)
        replaced = records.document(actor=doctor, document_id=document_id)
        kept = PrescriptionService().prescription(actor=doctor, prescription_id=old.header.sysid)
    assert header.replaces_id == document_id and replaced.header.replaced_by_code == header.code
    assert "Amoxicilina" in replaced.body and len(kept.items) == 2 and kept.header.status == "issued"
    # Replaced once: the page says by which one, and nothing starts another.
    html = client.get(url).content.decode()
    assert header.code in html and "Começar a substituição" not in html
    assert client.post(url).status_code == 409
    assert client.get(document_editor(rx, new.header.document_id)).status_code == 200


def test_the_replacement_goes_through_the_controlled_rules(rx):
    draft = replace(rx, issued(rx, AMOXICILLIN))
    draft = rx.fill(draft, {**AMOXICILLIN, "medication": "Morfina 10 mg"})
    with rx.doctor() as doctor, pytest.raises(Conflict) as error:
        PrescriptionService().review_prescription(
            actor=doctor, prescription_id=draft.header.sysid, expected_revision=draft.revision
        )
    assert error.value.code == "notification_required"


def test_an_issued_document_of_the_common_editor_is_replaced_from_a_blank_prescription(rx):
    with rx.doctor() as doctor:
        records = RecordsService()
        old = records.draft_document(
            actor=doctor, chart_id=rx.chart_id, kind=DOCUMENT_KIND, title="Receita", body="Texto", idempotency_key="old"
        ).header
        records.issue_document(actor=doctor, document_id=old.sysid, expected_revision=old.revision)
    client = client_for(rx.side.doctor)
    assert "receita em branco" in client.get(document_editor(rx, old.sysid)).content.decode()
    started = client.post(document_editor(rx, old.sysid))
    with rx.doctor() as doctor:
        draft = PrescriptionService().draft_for_document(actor=doctor, document_id=old.sysid)
        assert started["Location"].endswith(f"/{draft.sysid}/") and draft.item_count == 0
        info = PrescriptionService().prescription(actor=doctor, prescription_id=draft.sysid)
    new = review_and_issue(rx, rx.fill(info, CREAM))
    with rx.doctor() as doctor:
        body = RecordsService().document(actor=doctor, document_id=new.header.document_id).body
    assert "Creme de ureia" in body and "Texto" not in body


def test_only_the_author_or_who_manages_the_archive_replaces(rx):
    old, clinic = issued(rx, AMOXICILLIN), rx.clinic
    url = document_editor(rx, old.header.document_id)
    colleague = clinic.add_member(rx.side, "caio-a@clinic.example.test", "physicians", "professionals")
    client = client_for(colleague)
    page = client.get(url)
    assert page.status_code == 200 and "Começar a substituição" not in page.content.decode()
    assert "Só quem emitiu a receita" in page.content.decode() and client.post(url).status_code == 404
    nurse = client_for(clinic.add_member(rx.side, "rita-a@clinic.example.test", "professionals"))
    assert "é preciso prescrever" in nurse.get(url).content.decode() and nurse.post(url).status_code == 404
    for user in (rx.side.reception, clinic.b.doctor):
        assert client_for(user).get(url).status_code == client_for(user).post(url).status_code == 404
    with clinic.as_user(clinic.b.doctor, clinic.b.organization) as foreign, pytest.raises(NotFound):
        PrescriptionService().replace_prescription(actor=foreign, document_id=old.header.document_id)


def test_a_document_replaced_meanwhile_is_not_replaced_twice(rx):
    """Two drafts replace the same document: the first one issued wins and the other is refused, still a draft."""
    old = issued(rx, AMOXICILLIN)
    draft = rx.fill(replace(rx, old), CREAM)
    records = RecordsService()
    with rx.doctor() as doctor:
        other = records.replace_document(
            actor=doctor, document_id=old.header.document_id, idempotency_key="elsewhere"
        ).header
        records.issue_document(actor=doctor, document_id=other.sysid, expected_revision=other.revision)
    with pytest.raises(Conflict) as error:
        review_and_issue(rx, draft)
    assert error.value.code == "already_replaced"
    edit = reverse("med_prescription:edit", args=(rx.side.organization.pk, draft.header.sysid))
    assert "já foi substituído por" in client_for(rx.side.doctor).get(edit).content.decode()


def test_the_link_of_a_replaced_prescription_stops_and_is_not_sent_again(clinic, public):
    item = emailed(clinic)
    old = issued(item, AMOXICILLIN)
    render_record_pdf(item.clinic, "document", old.header.document_id)
    link = share(item, old).url.removeprefix(PUBLIC_URL)
    draft = replace(item, old)
    assert Client().get(link)["Content-Type"] == "application/pdf"
    review_and_issue(item, item.fill(draft, CREAM))
    assert Client().get(link).get("Content-Type") != "application/pdf"
    with pytest.raises(Conflict) as error:
        share(item, old)
    assert error.value.code == "already_replaced"


def test_the_review_names_every_allergy_of_the_patient(rx):
    """The strip of the review says the allergies the text does not cite too, never that there is none."""
    with rx.doctor() as doctor:
        RecordsService().add_allergy(
            actor=doctor, chart_id=rx.chart_id, substance="Dipirona", severity="severe", idempotency_key="a1"
        )
    info = rx.fill(rx.start(), CREAM)
    edit = reverse("med_prescription:edit", args=(rx.side.organization.pk, info.header.sysid))
    fields = {f"items-0-{key}": value for key, value in CREAM.items()}
    sent = {"expected_revision": info.revision, "item_count": 1, **fields, "action": "review"}
    html = client_for(rx.side.doctor).post(edit, sent).content.decode()
    assert "Texto que será emitido" in html and "Dipirona" in html and "Sem alergias registradas" not in html
