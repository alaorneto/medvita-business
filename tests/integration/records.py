"""The sealed records of the Prontuário for the scenarios across apps, and their PDFs rendered by the core.

The issued report (#160), the signed encounter and the issued clinical document (#97).

Everything through the Medvita Core's services; the core renders the PDF with the double of its PDF
engine (``skeleton.testing.documents``), so no WeasyPrint is needed.
"""

from __future__ import annotations

from typing import Any

from applications.med_patients.service_api import PatientInput, PatientService
from applications.med_records.service_api import RecordsService
from applications.med_scheduling.service_api import SchedulingService
from skeleton.service_api.documents import DocumentService
from skeleton.testing.documents import pdf_engine_double
from skeleton.testing.jobs import run_pending_jobs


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


def issued_report(clinic: Any, side: Any = None, *, key: str = "laudo", author: Any = None) -> Any:
    """An issued lab report of a new patient, by ``author`` (the side's doctor by default), without a PDF.

    Everything through the Medvita Core's services (``prepare_records`` first): the patient, the
    chart and the report. Returns the ``ReportInfo``.
    """
    side = side or clinic.a
    author = author or side.doctor
    records = RecordsService()
    with clinic.as_user(side.reception, side.organization) as reception:
        patient = PatientService().create(actor=reception, data=PatientInput(full_name=f"Paciente {key}"))
    with clinic.as_user(author, side.organization) as doctor:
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
        return records.issue_report(
            actor=doctor, report_id=report.header.sysid, expected_revision=report.header.revision
        )


def render_report_pdf(
    clinic: Any, report_id: Any, side: Any = None, *, key: str = "laudo-pdf", user: Any = None
) -> Any:
    """The PDF of an issued report, rendered by the core with the double of its PDF engine: the ``DocumentInfo``.

    The core's render job, storage and seal run as in production; only WeasyPrint is replaced
    (``skeleton.testing.documents``).
    """
    side = side or clinic.a
    user = user or side.doctor
    with clinic.as_user(user, side.organization) as actor:
        pdf = RecordsService().issue_report_pdf(actor=actor, report_id=report_id, idempotency_key=key)
    with pdf_engine_double(pages=2) as engine:
        run_pending_jobs()
    assert len(engine.rendered) == 1
    with clinic.as_user(user, side.organization) as actor:
        return DocumentService().get(actor=actor, document_id=pdf.sysid)


def report_document(clinic: Any, side: Any = None, *, key: str = "laudo") -> Any:
    """The PDF of an issued lab report of a new patient, rendered by the core: an ``available`` document of the core."""
    report = issued_report(clinic, side, key=key)
    return render_report_pdf(clinic, report.header.sysid, side, key=f"{key}-pdf")


def _chart(clinic: Any, side: Any, author: Any, key: str) -> Any:
    with clinic.as_user(side.reception, side.organization) as reception:
        patient = PatientService().create(actor=reception, data=PatientInput(full_name=f"Paciente {key}"))
    with clinic.as_user(author, side.organization) as doctor:
        return RecordsService().open_chart(actor=doctor, patient_id=patient.sysid)


def signed_encounter(clinic: Any, side: Any = None, *, key: str = "atendimento", author: Any = None) -> Any:
    """A signed encounter of a new patient, by ``author`` (the side's doctor by default), without a PDF: the ``EncounterInfo``."""
    side = side or clinic.a
    author = author or side.doctor
    records = RecordsService()
    chart = _chart(clinic, side, author, key)
    with clinic.as_user(author, side.organization) as doctor:
        draft = records.start_encounter(actor=doctor, chart_id=chart.sysid, idempotency_key=key)
        draft = records.save_section(
            actor=doctor,
            encounter_id=draft.header.sysid,
            section_type="med_records.free_text",
            data=(),
            text="Dor lombar; orientações e retorno em 7 dias.",
            expected_revision=draft.header.revision,
        )
        return records.sign_encounter(
            actor=doctor, encounter_id=draft.header.sysid, expected_revision=draft.header.revision
        )


def issued_document(clinic: Any, side: Any = None, *, key: str = "receita", author: Any = None) -> Any:
    """An issued simple prescription of a new patient, by ``author``, without a PDF: the ``DocumentInfo``."""
    side = side or clinic.a
    author = author or side.doctor
    records = RecordsService()
    chart = _chart(clinic, side, author, key)
    with clinic.as_user(author, side.organization) as doctor:
        draft = records.draft_document(
            actor=doctor, chart_id=chart.sysid, kind="med_records.simple_prescription", idempotency_key=key
        )
        draft = records.update_document(
            actor=doctor,
            document_id=draft.header.sysid,
            title="Receita simples",
            body="Dipirona 500 mg, 1 comprimido de 6/6 h se dor.",
            expected_revision=draft.header.revision,
        )
        return records.issue_document(
            actor=doctor, document_id=draft.header.sysid, expected_revision=draft.header.revision
        )


def render_record_pdf(clinic: Any, kind: str, record_id: Any, side: Any = None, *, key: str = "pdf") -> Any:
    """The PDF of a signed encounter or an issued document (``kind``), rendered with the double of the PDF engine."""
    side = side or clinic.a
    with clinic.as_user(side.doctor, side.organization) as actor:
        if kind == "encounter":
            pdf = RecordsService().issue_encounter_pdf(actor=actor, encounter_id=record_id, idempotency_key=key)
        else:
            pdf = RecordsService().issue_document_pdf(actor=actor, document_id=record_id, idempotency_key=key)
    with pdf_engine_double() as engine:
        run_pending_jobs()
    assert len(engine.rendered) == 1
    with clinic.as_user(side.doctor, side.organization) as actor:
        return DocumentService().get(actor=actor, document_id=pdf.sysid)
