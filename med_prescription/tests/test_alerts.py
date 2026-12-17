"""The alerts while prescribing (#103): a medicine already in use in the chart, informative and never a block.

The allergy alert is the Prontuário's, on the review (``document_allergy_alerts``): its scenarios,
which issue, are in ``tests/integration/test_prescriptions.py``.
"""

from __future__ import annotations

from django.test import Client
from django.urls import reverse

from applications.med_records.service_api import RecordsService

from .. import services
from ..service_api import PrescriptionService
from . import scenario

ready = scenario.ready

LOSARTAN = {
    "medication": "Losartana potássica",
    "presentation": "50 mg, comprimido",
    "quantity": "30 comprimidos",
    "route": "oral",
    "dosage": "1 comprimido pela manhã.",
}
DIPYRONE = {"medication": "Dipirona", "quantity": "10 comprimidos", "route": "oral", "dosage": "1 se dor."}


def in_use(ready, name="Losartana", key="m1"):
    with ready.doctor() as doctor:
        return RecordsService().add_medication(
            actor=doctor, chart_id=ready.chart_id, name=name, dose="50 mg", frequency="1x ao dia", idempotency_key=key
        )


def test_the_same_medicine_is_found_either_way_as_whole_words():
    assert services.duplicates("Losartana potássica 50 mg", "Losartana potássica 50 mg", "Losartana")
    assert services.duplicates("Losartana", "Losartana", "LOSARTANA POTÁSSICA")
    assert services.duplicates("Cozaar (losartana potássica)", "Cozaar", "losartana")
    assert not services.duplicates("Losartanato", "Losartanato", "Losartana")
    assert not services.duplicates("Dipirona", "Dipirona", "Losartana")
    assert not services.duplicates("Dipirona", "Dipirona", " ")


def test_an_item_in_use_shows_the_alert_and_the_review_goes_on(ready):
    medication = in_use(ready)
    info = ready.fill(ready.start(), LOSARTAN, DIPYRONE)
    (alert,) = info.duplicates
    assert (alert.number, alert.medication_id, alert.name) == (1, medication.sysid, "Losartana")
    with ready.doctor() as doctor:
        review = PrescriptionService().review_prescription(
            actor=doctor, prescription_id=info.header.sysid, expected_revision=info.revision
        )
    assert [item.number for item in review.prescription.duplicates] == [1]


def test_without_a_medicine_in_use_there_is_no_alert(ready):
    in_use(ready, name="Metformina")
    info = ready.fill(ready.start(), LOSARTAN, DIPYRONE)
    assert info.duplicates == ()


def test_a_medicine_no_longer_in_use_gives_no_alert(ready):
    medication = in_use(ready)
    with ready.doctor() as doctor:
        RecordsService().update_medication(
            actor=doctor,
            medication_id=medication.sysid,
            changes=(("status", "suspended"),),
            expected_revision=medication.revision,
        )
    info = ready.fill(ready.start(), LOSARTAN)
    assert info.duplicates == ()


def test_the_page_shows_the_alert_on_the_item(ready):
    in_use(ready)
    info = ready.fill(ready.start(), LOSARTAN)
    client = Client()
    client.force_login(ready.side.doctor)
    page = client.get(reverse("med_prescription:edit", args=(ready.side.organization.pk, info.header.sysid)))
    html = page.content.decode()
    assert page.status_code == 200
    assert "Já está nos medicamentos em uso do prontuário: Losartana" in html
    assert "não impede a emissão" in html
