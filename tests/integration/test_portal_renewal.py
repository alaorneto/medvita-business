"""The renewal of a prescription asked in the patient portal (#131): the author approves or refuses it.

The Prescrição fills the portal's slot ``med_portal.home_links`` by name and keeps its own portal
page (``/portal/<org>/apps/med_prescription/renovar/``), authorized by the portal's link of the
patient; neither app imports the other. Approving opens a draft of the same chart with the items of
the source prescription, which the doctor reviews and issues as usual.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from django.test import Client
from django.urls import reverse

from applications.med_patients.service_api import PatientInput, PatientService
from applications.med_portal.service_api import PortalService
from applications.med_portal.tests import scenario as portal_scenario
from applications.med_prescription.models import RenewalRequest
from applications.med_prescription.service_api import PrescriptionService
from applications.med_prescription.tests import scenario as rx_scenario
from applications.med_records.service_api import RecordsService
from skeleton.service_api import Forbidden, NotFound
from skeleton.service_api.notifications import NotificationService
from skeleton.testing.external import enable_portal
from skeleton.testing.jobs import run_pending_jobs

from .test_prescriptions import AMOXICILLIN, CREAM, issued, professional, reach_clinic


@pytest.fixture
def portal(clinic):
    """A doctor's issued prescription for a patient with an email, and the patient in the portal."""
    side = clinic.a
    clinic.activate("med_prescription")
    rx_scenario.prepare(clinic, side)
    professional(clinic, side)
    clinic.activate("med_portal")
    enable_portal(clinic.org_a)
    with clinic.as_user(side.admin) as admin:
        PortalService().setup(actor=admin, writer_group_ids=(side.groups["reception"],), idempotency_key="portal")
    with clinic.as_user(side.reception) as reception:
        data = PatientInput(full_name="Maria Aparecida da Silva", email=portal_scenario.ADULT, **rx_scenario.ADDRESS)
        patient = PatientService().create(actor=reception, data=data)
    with clinic.as_user(side.doctor) as doctor:
        chart = RecordsService().open_chart(actor=doctor, patient_id=patient.sysid)
    rx = rx_scenario.Rx(clinic=clinic, chart_id=chart.sysid, patient_id=patient.sysid)
    other_chart, _other = rx_scenario.chart(clinic, side, "Outra Pessoa")
    other = issued(rx_scenario.Rx(clinic=clinic, chart_id=other_chart, patient_id=_other), CREAM, key="other")
    source = issued(rx, AMOXICILLIN)
    people = portal_scenario.Ready(clinic, patient, None, None, None)
    people.invite(patient)
    _address, path = people.sent_link()
    client, response = people.accept(people.person(portal_scenario.ADULT), path)
    assert response.status_code == 200
    doctor = Client()
    doctor.force_login(side.doctor)
    return SimpleNamespace(
        clinic=clinic,
        rx=rx,
        people=people,
        client=client,
        doctor=doctor,
        source=source,
        other=other,
        url=f"/portal/{clinic.org_a.pk}/apps/med_prescription/renovar/",
        queue=reverse("med_prescription:renewals", args=(clinic.org_a.pk,)),
    )


def test_the_person_asks_and_the_author_approves_into_a_new_draft(portal):
    home = portal.people.home(portal.client).content.decode()
    assert "Renovar receita" in home and portal.url in home and "Amoxicilina" not in home
    page = portal.client.get(portal.url)
    assert page.status_code == 200 and "Amoxicilina" in page.content.decode()
    source_id = str(portal.source.header.sysid)
    too_long = portal.client.post(portal.url, {"prescription_id": source_id, "note": "x" * 301})
    assert too_long.status_code == 400
    sent = portal.client.post(portal.url, {"prescription_id": source_id, "note": "Acabou o remédio."})
    assert sent.status_code == 302
    again = portal.client.post(portal.url, {"prescription_id": source_id, "note": "De novo."})
    assert again.status_code == 302
    with portal.clinic.as_system(portal.clinic.org_a):
        (row,) = RenewalRequest.objects.all()
    assert (row.status, row.note, row.author) == ("pending", "Acabou o remédio.", portal.clinic.a.doctor.pk)
    stranger = portal.client.post(portal.url, {"prescription_id": str(portal.other.header.sysid)})
    assert stranger.status_code == 404
    assert "Aguardando o médico" in portal.client.get(portal.url).content.decode()
    run_pending_jobs()
    with portal.clinic.as_user(portal.clinic.a.doctor) as doctor:
        assert NotificationService().unread_count(actor=doctor) >= 1
    queue = portal.doctor.get(portal.queue).content.decode()
    assert "Maria Aparecida da Silva" in queue and "Acabou o remédio." in queue and "Amoxicilina" in queue
    with portal.clinic.as_user(portal.clinic.a.reception) as reception, pytest.raises((Forbidden, NotFound)):
        PrescriptionService().approve_renewal(actor=reception, request_id=row.sysid, expected_revision=row.revision)
    approved = portal.doctor.post(
        portal.queue, {"request_id": str(row.sysid), "expected_revision": row.revision, "decision": "approve"}
    )
    assert approved.status_code == 302 and "/med_prescription/" in approved.url
    with portal.clinic.as_system(portal.clinic.org_a):
        row.refresh_from_db()
    assert row.status == "approved" and row.renewal_id is not None
    with portal.rx.doctor() as doctor:
        draft = PrescriptionService().prescription(actor=doctor, prescription_id=row.renewal_id)
    assert draft.header.status == "draft" and [item.medication for item in draft.items] == ["Amoxicilina"]
    assert draft.header.chart_id == portal.rx.chart_id
    assert "Aprovado" in portal.client.get(portal.url).content.decode()
    assert "Nenhum pedido" in portal.doctor.get(portal.queue).content.decode()


def test_the_page_ends_with_how_to_reach_the_clinic(portal):
    text = portal.client.get(portal.url).content.decode()
    assert "fale direto com a clínica" in text and "Falar com a clínica" not in text  # Nothing in the agenda yet.
    reach_clinic(portal.clinic)
    text = portal.client.get(portal.url).content.decode()
    assert text.count("Falar com a clínica</h2>") == 1 and 'href="tel:6133330000"' in text
    assert "Rua A, 10, Brasília/DF" in text


def test_the_author_refuses_with_a_reason_the_person_reads(portal):
    source_id = str(portal.source.header.sysid)
    assert portal.client.post(portal.url, {"prescription_id": source_id}).status_code == 302
    with portal.clinic.as_system(portal.clinic.org_a):
        row = RenewalRequest.objects.get()
    refuse = reverse("med_prescription:renewal_refuse", args=(portal.clinic.org_a.pk, row.sysid))
    assert f'href="{refuse}"' in portal.doctor.get(portal.queue).content.decode()
    asked = portal.doctor.get(refuse).content.decode()
    assert "O paciente lê este texto no portal." in asked and "<title>Recusar pedido de renovação" in asked
    blank = {"expected_revision": row.revision, "reason": " "}
    assert portal.doctor.post(refuse, blank).status_code == 400
    with portal.clinic.as_system(portal.clinic.org_a):
        row.refresh_from_db()
    assert row.status == "pending"
    reception = Client()
    reception.force_login(portal.clinic.a.reception)
    assert reception.get(refuse).status_code == 404
    assert reception.post(refuse, {**blank, "reason": "Não."}).status_code == 404
    reason = {**blank, "reason": "Precisa de consulta para renovar."}
    stale = portal.doctor.post(refuse, {**reason, "expected_revision": row.revision + 7}, follow=True)
    assert "O pedido mudou desde que a página abriu." in stale.content.decode()
    refused = portal.doctor.post(refuse, reason)
    assert refused.status_code == 302 and refused["Location"] == portal.queue
    assert portal.doctor.get(refuse).status_code == 404  # Answered: it is no longer there to refuse.
    page = portal.client.get(portal.url).content.decode()
    assert "Recusado" in page and "Precisa de consulta para renovar." in page
    # A refused request may be asked again.
    assert portal.client.post(portal.url, {"prescription_id": source_id}).status_code == 302
    with portal.clinic.as_system(portal.clinic.org_a):
        assert RenewalRequest.objects.filter(status="pending").count() == 1
