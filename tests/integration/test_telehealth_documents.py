"""The prescription issued in a teleconsultation reaches the patient by the Prescrição (#22).

The Telemedicina finds the Prescrição in the service registry (``prescription_for_document`` and
``share_prescription``) and never imports it: the room's documents mark the prescription, and
"Enviar ao paciente" sends it by the Prescrição's own link, signed when the prescription is. The
prescription issued during the room says it was issued by telemedicine, inside the seal (#216).
"""

from __future__ import annotations

from applications.med_prescription.tests import scenario as rx_scenario
from applications.med_records.service_api import RecordsService
from applications.med_telehealth.models import SentDocument
from applications.med_telehealth.service_api import DOCUMENT_NOTE, TelehealthService
from applications.med_telehealth.tests import scenario as telehealth_scenario

from .records import render_record_pdf
from .test_prescriptions import AMOXICILLIN, issued

scenario = telehealth_scenario.scenario


def test_the_prescription_of_the_teleconsultation_goes_by_the_prescription_app(scenario):
    clinic, side = scenario.clinic, scenario.side
    clinic.activate("med_prescription")
    rx_scenario.prepare(clinic, side, registry=False, records=False)
    booked = scenario.book(9)
    with scenario.clinic.as_user(side.doctor) as doctor:
        (chart,) = RecordsService().charts_for_patient(actor=doctor, patient_id=scenario.patient.sysid)
    rx = rx_scenario.Rx(clinic=clinic, chart_id=chart.sysid, patient_id=scenario.patient.sysid)
    with scenario.on_monday(9, 15):
        prescription = issued(rx, AMOXICILLIN)
        render_record_pdf(clinic, "document", prescription.header.document_id, key="med_prescription")
    service = TelehealthService()
    with scenario.on_monday(9, 20), clinic.as_user(side.doctor) as doctor:
        document = RecordsService().document(actor=doctor, document_id=prescription.header.document_id)
        assert document.body.endswith(f"\n\n{DOCUMENT_NOTE}")
        assert RecordsService().verify_document(actor=doctor, document_id=document.header.sysid).valid
        (option,) = service.documents(actor=doctor, appointment_id=booked.sysid)
        assert option.prescription is True and option.document_id == prescription.header.document_id
        sent = service.send_document(actor=doctor, appointment_id=booked.sysid, document_id=option.document_id)
    assert sent.sent is True and sent.url == "" and sent.signed is False
    (notice,) = scenario.sent
    assert "Amoxicilina" not in notice["text"]
    with clinic.as_system():
        row = SentDocument.objects.get()
    assert row.link_id is None and row.sent_at is not None  # The link is the Prescrição's.
