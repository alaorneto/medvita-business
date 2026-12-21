"""What the FHIR export of a chart gathers, as the actor, from the services of Medvita Core (#41).

Every read goes through ``RecordsService``, ``PatientService`` and ``SchedulingService`` as the
actor: a chart the actor cannot read is ``NotFound``, and the reads the Prontuário records by itself
(an encounter, a document, a result set, the allergies) stay in its trail. Drafts never go: only the
signed encounters, the issued documents and the confirmed result sets no correction replaced.

The labels below are the Prontuário's own words for its section types and kinds. The core does not
expose them in its service API, so they are repeated here and an unknown code falls back to itself
(or, for a document, to its title).
"""

from __future__ import annotations

import uuid
from typing import Any
from uuid import UUID

from django.utils import timezone

from skeleton.service_api import Forbidden, NotFound

from .fhir import chart as fhir

PAGE = 100
SECTION_LABELS = {
    "med_records.anamnesis": "Anamnese",
    "med_records.vitals": "Sinais vitais",
    "med_records.physical_exam": "Exame físico",
    "med_records.assessment": "Hipóteses diagnósticas",
    "med_records.plan": "Conduta",
    "med_records.evolution": "Evolução (SOAP)",
    "med_records.free_text": "Observações adicionais",
    "med_records.anthropometry": "Antropometria",
}
KIND_LABELS = {
    "consultation": "Consulta",
    "return": "Retorno",
    "procedure": "Procedimento",
    "assessment": "Avaliação",
    "remote_contact": "Contato a distância",
    "note": "Anotação",
    "addendum": "Adendo",
    "med_records.certificate": "Atestado",
    "med_records.attendance_statement": "Declaração de comparecimento",
    "med_records.simple_prescription": "Receita simples",
    "med_records.exam_request": "Pedido de exame",
    "med_records.referral": "Encaminhamento",
}


def _all_encounters(records: Any, actor: Any, chart_id: UUID) -> list[Any]:
    headers: list[Any] = []
    cursor = None
    while True:
        page = records.encounters(actor=actor, chart_id=chart_id, cursor=cursor, page_size=PAGE)
        headers.extend(page.items)
        cursor = page.next_cursor
        if cursor is None:
            return headers


def _patient(actor: Any, patient_id: UUID) -> Any:
    from applications.med_patients.service_api import PatientService

    try:
        return PatientService().get(actor=actor, patient_id=patient_id)
    except (NotFound, Forbidden):
        return None


def _loinc(records: Any, actor: Any, archive_id: UUID) -> dict[str, str]:
    return {
        marker.ref: marker.loinc for marker in records.lab_markers(actor=actor, archive_id=archive_id) if marker.loinc
    }


def _professionals(actor: Any, ids: set[UUID]) -> dict[UUID, fhir.Practitioner]:
    from applications.med_scheduling.service_api import SchedulingService

    scheduling = SchedulingService()
    found = {}
    for sysid in ids:
        try:
            info = scheduling.professional(actor=actor, professional_id=sysid)
        except (NotFound, Forbidden):
            continue
        council = info.council_label or " ".join(part for part in (info.council_number, info.council_state) if part)
        found[sysid] = fhir.Practitioner(info.sysid, info.display_name, council)
    return found


def gather(actor: Any, chart: Any, doses: tuple[Any, ...]) -> fhir.ChartRecord:
    """The ``ChartRecord`` of a chart the actor reads (``chart`` is its ``ChartInfo``)."""
    from applications.med_records.service_api import RecordsService

    records = RecordsService()
    encounters = tuple(
        records.encounter(actor=actor, encounter_id=header.sysid)
        for header in _all_encounters(records, actor, chart.sysid)
        if header.signed
    )
    documents = tuple(
        (header, records.document(actor=actor, document_id=header.sysid).body)
        for header in records.documents(actor=actor, chart_id=chart.sysid)
        if header.issued
    )
    lab_sets = tuple(
        records.lab_result_set(actor=actor, result_set_id=header.sysid)
        for header in records.lab_results(actor=actor, chart_id=chart.sysid)
        if header.status == "confirmed" and not header.superseded_by_code
    )
    loinc = _loinc(records, actor, chart.archive_id) if lab_sets else {}
    return fhir.ChartRecord(
        export_id=uuid.uuid4(),
        chart_id=chart.sysid,
        patient_id=chart.patient_id,
        exported_at=timezone.now(),
        patient=_patient(actor, chart.patient_id),
        encounters=encounters,
        allergies=records.allergies(actor=actor, chart_id=chart.sysid),
        medications=records.medications(actor=actor, chart_id=chart.sysid),
        documents=documents,
        lab_sets=lab_sets,
        loinc=loinc,
        doses=doses,
        professionals=_professionals(actor, {dose.professional_id for dose in doses}),
        section_labels=SECTION_LABELS,
        kind_labels=KIND_LABELS,
    )


def filename(chart_id: UUID) -> str:
    """The download's name: the chart's ``sysid``, never the patient's name or code."""
    return f"prontuario-fhir-{chart_id}.json"
