"""The editor of the documents "Receita" (#230, medvita-core#477): the common pages of the Prontuário lead to it.

A draft goes on in its prescription, and one written before in the common editor is only read. Replacing
an issued document needs the doctor's professional record: ``tests/integration/test_prescriptions.py``.
"""

from __future__ import annotations

from typing import Any

import pytest
from django.urls import reverse

from applications.med_records.service_api import RecordsService
from skeleton.service_api import Conflict, NotFound

from ..models import Prescription
from ..service_api import DOCUMENT_KIND, PrescriptionService
from . import scenario
from .test_prescriptions import AMOXICILLIN, client_for

ready = scenario.ready
OLD_TEXT = "Dipirona 500 mg, escrita no editor comum."


def editor(item: Any, document_id: Any) -> str:
    return reverse("med_prescription:document_editor", args=(item.side.organization.pk, document_id))


def common(item: Any, name: str, *args: Any) -> str:
    return reverse(f"med_records:{name}", args=(item.side.organization.pk, *args))


def reviewed(item: Any, *, encounter_id: Any = None) -> Any:
    """A draft whose document exists: what the review leaves in the chart."""
    service = PrescriptionService()
    with item.doctor() as doctor:
        info = service.start_prescription(
            actor=doctor, chart_id=item.chart_id, encounter_id=encounter_id, idempotency_key="reviewed"
        )
    info = item.fill(info, AMOXICILLIN)
    with item.doctor() as doctor:
        return service.review_prescription(
            actor=doctor, prescription_id=info.header.sysid, expected_revision=info.revision
        ).prescription


def orphan(item: Any, **values: Any) -> Any:
    """A draft of the kind that no prescription writes, as the common editor made it."""
    with item.doctor() as doctor:
        return (
            RecordsService()
            .draft_document(
                actor=doctor,
                chart_id=item.chart_id,
                kind=DOCUMENT_KIND,
                title="Receita",
                body=OLD_TEXT,
                idempotency_key="orphan",
                **values,
            )
            .header
        )


def stored(item: Any) -> list[Any]:
    """Every document and prescription of the chart, as they are kept."""
    records = RecordsService()
    with item.doctor() as doctor:
        found = [
            records.document(actor=doctor, document_id=header.sysid)
            for header in records.documents(actor=doctor, chart_id=item.chart_id)
        ]
        return [
            *((info.header.sysid, info.header.revision, info.body, info.header.issued) for info in found),
            *Prescription.objects.order_by("pk").values_list("pk", "revision", "status", "document_id"),
        ]


def test_the_draft_goes_on_in_its_prescription_from_every_page(ready):
    with ready.doctor() as doctor:
        encounter = RecordsService().start_encounter(actor=doctor, chart_id=ready.chart_id, idempotency_key="e")
    info = reviewed(ready, encounter_id=encounter.header.sysid)
    document_id, client = info.header.document_id, client_for(ready.side.doctor)
    before = stored(ready)
    edit = reverse("med_prescription:edit", args=(ready.side.organization.pk, info.header.sysid))
    assert client.get(editor(ready, document_id))["Location"] == edit
    assert client.post(editor(ready, document_id))["Location"] == edit
    for name in ("document_edit", "document_issue"):
        url = common(ready, name, document_id)
        assert client.get(url)["Location"] == editor(ready, document_id), name
        sent = {"revision": 1, "title": "X", "body": "Morfina sem conferência", "action": "issue", "reason": "x"}
        assert client.post(url, sent).status_code == 409, name
    assert client.post(common(ready, "document_replace", document_id), {"idempotency_key": "r"}).status_code == 409
    for url in (
        common(ready, "document", document_id),
        common(ready, "encounter_edit", encounter.header.sysid),
        common(ready, "patient_section", ready.patient_id) + "?show=documents",
    ):
        html = client.get(url).content.decode()
        assert editor(ready, document_id) in html and common(ready, "document_edit", document_id) not in html, url
    assert stored(ready) == before


def test_a_reviewed_draft_is_listed_once_among_the_drafts(ready):
    client, drafts = client_for(ready.side.doctor), common(ready, "drafts")
    info = ready.fill(ready.start(), AMOXICILLIN)
    edit = reverse("med_prescription:edit", args=(ready.side.organization.pk, info.header.sysid))
    assert edit in client.get(drafts).content.decode()
    info = reviewed(ready)
    ready_edit = reverse("med_prescription:edit", args=(ready.side.organization.pk, info.header.sysid))
    html = client.get(drafts).content.decode()
    assert ready_edit not in html and html.count(editor(ready, info.header.document_id)) == 1 and edit in html


def test_the_kind_is_offered_only_by_the_prescription(ready):
    client = client_for(ready.side.doctor)
    for url in (common(ready, "document_new", ready.chart_id), common(ready, "template_new")):
        page = client.get(url)
        assert page.status_code == 200 and DOCUMENT_KIND not in page.content.decode(), url
    refused = client.post(
        common(ready, "document_new", ready.chart_id), {"document-kind": DOCUMENT_KIND, "idempotency_key": "n"}
    )
    assert refused.status_code == 400 and stored(ready) == []
    with ready.doctor() as doctor:
        encounter = RecordsService().start_encounter(actor=doctor, chart_id=ready.chart_id, idempotency_key="e")
    html = client.get(common(ready, "encounter_edit", encounter.header.sysid)).content.decode()
    new = reverse(
        "med_prescription:new_in_encounter",
        args=(ready.side.organization.pk, ready.patient_id, ready.chart_id, encounter.header.sysid),
    )
    assert f"document:{DOCUMENT_KIND}" not in html and new in html


def test_a_draft_of_the_common_editor_is_only_read(ready):
    with ready.doctor() as doctor:
        RecordsService().add_allergy(
            actor=doctor, chart_id=ready.chart_id, substance="Dipirona", severity="severe", idempotency_key="a"
        )
    header, client = orphan(ready), client_for(ready.side.doctor)
    before = stored(ready)
    page = client.get(editor(ready, header.sysid))
    html = page.content.decode()
    new = reverse("med_prescription:new", args=(ready.side.organization.pk, ready.patient_id, ready.chart_id))
    assert page.status_code == 200 and OLD_TEXT in html and "não pode ser emitido" in html and f'href="{new}"' in html
    assert "GRAVE" in html and "Começar a substituição" not in html and "Sem alergias registradas" not in html
    # Whatever is sent, here or to the common pages, nothing issues it.
    assert client.post(editor(ready, header.sysid), {"action": "issue"}).status_code == 409
    for name in ("document_edit", "document_issue"):
        url = common(ready, name, header.sysid)
        assert client.get(url)["Location"] == editor(ready, header.sysid)
        assert client.post(url, {"revision": header.revision, "body": "x", "action": "issue"}).status_code == 409
    with ready.doctor() as doctor, pytest.raises(Conflict) as error:
        PrescriptionService().replace_prescription(actor=doctor, document_id=header.sysid)
    assert error.value.code == "not_issued" and stored(ready) == before


def test_a_draft_of_the_common_editor_in_an_encounter_leads_to_a_new_one_inside_it(ready):
    with ready.doctor() as doctor:
        encounter = RecordsService().start_encounter(actor=doctor, chart_id=ready.chart_id, idempotency_key="e")
    header = orphan(ready, encounter_id=encounter.header.sysid)
    html = client_for(ready.side.doctor).get(editor(ready, header.sysid)).content.decode()
    args = (ready.side.organization.pk, ready.patient_id, ready.chart_id, encounter.header.sysid)
    assert reverse("med_prescription:new_in_encounter", args=args) in html


def test_who_reaches_the_editor(ready):
    clinic, info = ready.clinic, reviewed(ready)
    document_id = info.header.document_id
    # Who reads the chart and does not write the draft goes to the document, which is only read.
    nurse = clinic.add_member(ready.side, "rita-a@clinic.example.test", "professionals")
    for sent in (client_for(nurse).get, client_for(nurse).post):
        assert sent(editor(ready, document_id))["Location"] == common(ready, "document", document_id)
    with clinic.as_user(nurse) as other:
        assert PrescriptionService().draft_for_document(actor=other, document_id=document_id) is None
    # Who does not read the chart, in the organization or outside it, and a document of another kind.
    for user in (ready.side.reception, clinic.b.doctor):
        client = client_for(user)
        assert client.get(editor(ready, document_id)).status_code == 404
        assert client.post(editor(ready, document_id)).status_code == 404
    other_organization = reverse("med_prescription:document_editor", args=(clinic.b.organization.pk, document_id))
    assert client_for(clinic.b.doctor).get(other_organization).status_code == 404
    with clinic.as_user(clinic.b.doctor, clinic.b.organization) as foreign, pytest.raises(NotFound):
        PrescriptionService().draft_for_document(actor=foreign, document_id=document_id)
    with ready.doctor() as doctor:
        letter = RecordsService().draft_document(
            actor=doctor, chart_id=ready.chart_id, kind="med_records.certificate", idempotency_key="letter"
        )
    assert client_for(ready.side.doctor).get(editor(ready, letter.header.sysid)).status_code == 404
