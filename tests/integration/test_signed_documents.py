"""Signing a document of the core (#96): the laudo's PDF, signed at the PSC and kept as a derived document.

A scenario across apps: the Prontuário (the laudo and its PDF in the core), the Agenda (the doctor the
laudo names) and the Assinatura digital. The PSC is the app's ``FakePsc``, which signs with the
test ICP's key of the holder; nothing reaches the network.
"""

from __future__ import annotations

import io
from datetime import timedelta
from typing import Any

import pytest

from applications.med_patients.service_api import PatientInput, PatientService
from applications.med_records.service_api import RecordsService
from applications.med_scheduling.service_api import SchedulingService
from applications.med_signature import jobs, pades
from applications.med_signature.models import DocumentSignature, SignatureUse
from applications.med_signature.service_api import DOCUMENT_PURPOSE, SignatureService
from applications.med_signature.tests import pki, scenario
from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound, Unavailable
from skeleton.service_api.documents import DocumentService
from skeleton.testing.documents import pdf_engine_double
from skeleton.testing.jobs import run_pending_jobs

ready = scenario.ready
keyed = scenario.keyed
vault = scenario.vault


def prepare_records(clinic: Any, side: Any) -> None:
    """The side's practice with its doctor, and the shared records written by the professionals."""
    groups = side.groups
    with clinic.as_user(side.admin, side.organization) as admin:
        if side is not clinic.a:
            PatientService().setup(
                actor=admin,
                name="Pacientes",
                writer_group_ids=(groups["reception"], groups["professionals"]),
                reader_group_ids=(groups["finance"],),
                idempotency_key="patients",
            )
        SchedulingService().setup(
            actor=admin,
            practice_name="Consultório Central",
            reader_group_ids=tuple(groups.values()),
            manager_group_ids=(groups["reception"],),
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
        RecordsService().setup(
            actor=admin, mode="shared", member_group_ids=(groups["professionals"],), idempotency_key="records"
        )


def report_document(clinic: Any, side: Any = None, *, key: str = "laudo") -> Any:
    """The PDF of an issued lab report of a new patient, rendered by the core: a document of the core.

    Everything through the Medvita Core's services (``prepare_records`` first): the patient, the
    chart and the report. The core renders it with the double of its PDF engine
    (``skeleton.testing.documents``), so no WeasyPrint is needed; its render job, storage and seal
    run as in production. Returns the core's ``DocumentInfo``, ``available``.
    """
    side = side or clinic.a
    records = RecordsService()
    with clinic.as_user(side.reception, side.organization) as reception:
        patient = PatientService().create(actor=reception, data=PatientInput(full_name=f"Paciente {key}"))
    with clinic.as_user(side.doctor, side.organization) as doctor:
        chart = records.open_chart(actor=doctor, patient_id=patient.sysid)
        report = records.draft_report(
            actor=doctor, chart_id=chart.sysid, template_ref="med_records.exam_report", idempotency_key=key
        )
        report = records.update_report(
            actor=doctor,
            report_id=report.header.sysid,
            sections={"technique": "Automação.", "findings": "Normal.", "conclusion": "Sem alterações."},
            expected_revision=report.header.revision,
            exam_name="Hemograma completo",
        )
        report = records.issue_report(
            actor=doctor, report_id=report.header.sysid, expected_revision=report.header.revision
        )
        pdf = records.issue_report_pdf(actor=doctor, report_id=report.header.sysid, idempotency_key=f"{key}-pdf")
    with pdf_engine_double(pages=2) as engine:
        run_pending_jobs()
    assert len(engine.rendered) == 1
    with clinic.as_user(side.doctor, side.organization) as doctor:
        return DocumentService().get(actor=doctor, document_id=pdf.sysid)


@pytest.fixture
def signing(vault):
    """The vault with the doctor's account authorized at the PSC and an available laudo PDF."""
    prepare_records(vault.clinic, vault.side)
    linked = vault.link()
    vault.authorize(linked.sysid)
    vault.certificate_id = linked.sysid
    vault.document = report_document(vault.clinic)
    return vault


def ask(signing, *, user=None, document_id=None, certificate_id=None, key="sign"):
    with signing.clinic.as_user(user or signing.side.doctor) as actor:
        return SignatureService().sign_document(
            actor=actor,
            certificate_id=certificate_id or signing.certificate_id,
            document_id=document_id or signing.document.sysid,
            idempotency_key=key,
        )


def follow(signing, signature_id, user=None):
    with signing.clinic.as_user(user or signing.side.doctor) as actor:
        return SignatureService().document_signature(actor=actor, signature_id=signature_id)


def content_of(signing, document_id, user=None):
    with signing.clinic.as_user(user or signing.side.doctor) as actor:
        return DocumentService().content(actor=actor, document_id=document_id)


def verify(content):
    return pades.verify(content, trust_pems=(pki.pem(pki.root()[1]),), other_pems=(pki.pem(pki.intermediate()[1]),))


def test_the_holder_signs_the_laudo_and_the_core_keeps_the_signed_pdf_with_the_original(signing):
    assert (signing.document.state, signing.document.page_count) == ("available", 2)
    asked = ask(signing)
    assert asked.status == "pending" and asked.signed_document_id is None
    assert ask(signing) == asked, "the same key gives the same signature"
    run_pending_jobs()
    done = follow(signing, asked.sysid)
    assert done.status == "signed" and done.error == "" and done.signed_at is not None
    with signing.clinic.as_user(signing.side.doctor) as doctor:
        derived = DocumentService().get(actor=doctor, document_id=done.signed_document_id)
        listed = (
            DocumentService()
            .list_for_record(actor=doctor, table_key=signing.document.table_key, record_id=signing.document.record_id)
            .items
        )
        signatures = SignatureService().document_signatures(actor=doctor, document_id=signing.document.sysid)
        from_derived = SignatureService().document_signatures(actor=doctor, document_id=derived.sysid)
    assert derived.derived_from == signing.document.sysid and derived.derivation_label == jobs.SIGNED_LABEL
    assert (derived.table_key, derived.record_id) == (signing.document.table_key, signing.document.record_id)
    assert {item.sysid for item in listed} >= {signing.document.sysid, derived.sysid}
    assert signatures == from_derived == (done,)
    original = content_of(signing, signing.document.sysid)
    signed = content_of(signing, derived.sysid)
    assert signed.startswith(original)
    found = verify(signed)
    assert found.intact and found.valid and found.trusted and found.covers_whole_file
    assert (found.filter, found.subfilter, found.policy_oid) == ("/PBAD_PAdES", "/PBAD.PAdES", pades.POLICY_OID)
    # One digest at the PSC, named by the purpose only: never the patient nor the document's title.
    [(_, hashes)] = signing.psc.signed
    assert [item.alias for item in hashes] == [f"{DOCUMENT_PURPOSE} 1"]
    with signing.clinic.as_system():
        row = DocumentSignature.objects.get(pk=asked.sysid)
        use = SignatureUse.objects.get(pk=row.signature_use_id)
    assert row.original_sha256 == signing.document.sha256 and row.signed_sha256 == derived.sha256
    assert use.purpose == DOCUMENT_PURPOSE and use.caller_app == "med_signature"


def test_a_signed_pdf_is_signed_again_by_another_signature_on_top(signing):
    run_first = ask(signing)
    run_pending_jobs()
    first = follow(signing, run_first.sysid)
    again = ask(signing, document_id=first.signed_document_id, key="second")
    run_pending_jobs()
    second = follow(signing, again.sysid)
    assert second.status == "signed"
    content = content_of(signing, second.signed_document_id)
    assert content.startswith(content_of(signing, first.signed_document_id))
    from pyhanko.pdf_utils.reader import PdfFileReader

    assert len(PdfFileReader(io.BytesIO(content)).embedded_signatures) == 2
    assert verify(content).intact


def test_only_the_holder_signs_and_only_a_document_they_read(signing):
    clinic = signing.clinic
    other = clinic.add_member(signing.side, "outra-medica@clinic.example.test", "professionals")
    with pytest.raises(NotFound):
        ask(signing, user=other)
    with pytest.raises(NotFound):
        ask(signing, user=signing.side.reception)
    prepare_records(clinic, clinic.b)
    elsewhere = report_document(clinic, clinic.b, key="laudo-b")
    with pytest.raises(NotFound):
        ask(signing, document_id=elsewhere.sysid)
    with pytest.raises(NotFound):
        with clinic.as_user(signing.side.reception) as reception:
            SignatureService().document_signatures(actor=reception, document_id=signing.document.sysid)
    asked = ask(signing)
    with pytest.raises(NotFound):
        follow(signing, asked.sysid, user=other)
    with pytest.raises(Conflict) as caught:
        ask(signing, document_id=report_document(clinic, key="outro").sysid)
    assert caught.value.code == "idempotency_mismatch"
    with pytest.raises(InvalidInput):
        ask(signing, key="espaço inválido")
    with clinic.as_system():
        assert DocumentSignature.objects.count() == 1


def test_a_document_whose_pdf_is_not_rendered_yet_is_not_signed(signing):
    """A document the professional reads but still pending: Conflict, unlike the 404 of one they do not read."""
    with signing.clinic.as_user(signing.side.doctor) as doctor:
        pending = RecordsService().issue_report_pdf(
            actor=doctor, report_id=signing.document.record_id, idempotency_key="laudo-pendente"
        )
        assert DocumentService().get(actor=doctor, document_id=pending.sysid).state == "pending"
    with pytest.raises(Conflict) as caught:
        ask(signing, document_id=pending.sysid)
    assert caught.value.code == "document_unavailable"
    with signing.clinic.as_system():
        assert not DocumentSignature.objects.exists()


def test_the_clinic_a1_does_not_sign_documents(signing):
    with signing.clinic.as_user(signing.side.admin) as admin:
        a1 = SignatureService().register_company_certificate(
            actor=admin, pfx_base64=pki.pfx_b64(*pki.company()), password=pki.PFX_PASSWORD, idempotency_key="a1"
        )
    with pytest.raises((Forbidden, NotFound)):
        ask(signing, certificate_id=a1.sysid)


def test_without_a_live_session_nothing_is_asked_nor_kept(signing):
    with signing.clinic.as_user(signing.side.doctor) as doctor:
        [mine] = SignatureService().certificates(actor=doctor)
        SignatureService().end_authorization(actor=doctor, authorization_id=mine.authorization_id)
    with pytest.raises(Conflict) as caught:
        ask(signing)
    assert caught.value.code == "authorization_required"
    with signing.clinic.as_system():
        assert not DocumentSignature.objects.exists()


def test_a_token_refused_by_the_psc_leaves_the_signature_failed_and_no_derived_document(signing):
    asked = ask(signing)
    signing.psc.fail_sign = "unauthorized"
    run_pending_jobs()
    done = follow(signing, asked.sysid)
    assert (done.status, done.error, done.signed_document_id) == ("failed", "authorization_required", None)
    with signing.clinic.as_user(signing.side.doctor) as doctor:
        listed = (
            DocumentService()
            .list_for_record(actor=doctor, table_key=signing.document.table_key, record_id=signing.document.record_id)
            .items
        )
    assert [item.sysid for item in listed] == [signing.document.sysid]
    with signing.clinic.as_system():
        assert not SignatureUse.objects.filter(purpose=DOCUMENT_PURPOSE).exists()


def test_an_unreachable_psc_rolls_the_job_back_to_be_tried_again(signing):
    asked = ask(signing)
    signing.psc.fail_sign = "network_error"
    with signing.clinic.as_user(signing.side.doctor) as doctor:
        with pytest.raises(Unavailable):
            jobs.sign_document_job(actor=doctor, signature_id=asked.sysid)
    assert follow(signing, asked.sysid).status == "pending"
    with signing.clinic.as_system():
        assert not SignatureUse.objects.filter(purpose=DOCUMENT_PURPOSE).exists()
    signing.psc.fail_sign = ""
    with signing.clinic.as_user(signing.side.doctor) as doctor:
        jobs.sign_document_job(actor=doctor, signature_id=asked.sysid)
    assert follow(signing, asked.sysid).status == "signed"


def test_a_pdf_that_no_longer_matches_its_seal_is_not_signed(signing, monkeypatch):
    asked = ask(signing)
    original = DocumentService.content

    def changed(self, *, actor, document_id):
        return original(self, actor=actor, document_id=document_id) + b"\n% changed\n"

    monkeypatch.setattr(DocumentService, "content", changed)
    run_pending_jobs()
    done = follow(signing, asked.sysid)
    assert (done.status, done.error) == ("failed", "document_changed")
    assert signing.psc.signed == []


def test_the_sweep_closes_a_signature_left_pending(signing, monkeypatch):
    asked = ask(signing)
    with signing.clinic.as_system():
        jobs.sweep_job()
    assert follow(signing, asked.sysid).status == "pending", "within the hour it waits for the job"
    monkeypatch.setattr(jobs, "SIGN_LIMIT", timedelta(seconds=-1))
    with signing.clinic.as_system():
        jobs.sweep_job()
    done = follow(signing, asked.sysid)
    assert (done.status, done.error) == ("failed", "timed_out")
