"""The issued documents in the patient portal (#198): listed and downloaded by the portal's link only.

The list is the Medvita Core's ``RecordsService.portal_documents`` (the patients whose link has the
scope ``documents``); the download is the core's portal route, asked again on every request, and
the Medvita Core records it in the chart's trail.
"""

from __future__ import annotations

import pytest
from django.test import Client

from applications.med_patients.service_api import NoticeResult, PatientService
from applications.med_portal.tests import scenario
from applications.med_records.service_api import RecordsService
from skeleton.testing.documents import pdf_engine_double
from skeleton.testing.jobs import run_pending_jobs

from .records import prepare_records

BODY = "Dipirona 500 mg, 1 comprimido de 6/6 h se dor."


def issue(clinic, patient, key, *, pdf=True):
    records = RecordsService()
    with clinic.as_user(clinic.a.doctor) as doctor:
        chart = records.open_chart(actor=doctor, patient_id=patient.sysid)
        draft = records.draft_document(
            actor=doctor, chart_id=chart.sysid, kind="med_records.simple_prescription", idempotency_key=key
        )
        draft = records.update_document(
            actor=doctor,
            document_id=draft.header.sysid,
            title="Receita simples",
            body=BODY,
            expected_revision=draft.header.revision,
        )
        document = records.issue_document(
            actor=doctor, document_id=draft.header.sysid, expected_revision=draft.header.revision
        )
        if pdf:
            records.issue_document_pdf(actor=doctor, document_id=document.header.sysid, idempotency_key=f"{key}-pdf")
    if pdf:
        with pdf_engine_double():
            run_pending_jobs()
    return document


@pytest.fixture
def portal(clinic):
    ready = scenario.build(clinic)
    prepare_records(clinic, clinic.a)
    ready.invite(ready.adult)
    _address, path = ready.sent_link()
    client, response = ready.accept(ready.person(scenario.ADULT), path)
    assert response.status_code == 200
    return ready, client, f"/portal/{clinic.org_a.pk}/apps/med_portal/documentos/"


def test_the_person_lists_and_downloads_only_the_documents_of_the_linked_patient(portal):
    ready, client, base = portal
    mine = issue(ready.clinic, ready.adult, "mine")
    theirs = issue(ready.clinic, ready.child, "theirs")
    waiting = issue(ready.clinic, ready.adult, "waiting", pdf=False)
    home = ready.home(client).content.decode()
    assert 'href="' + base + '"' in home
    page = client.get(base).content.decode()
    assert "Receita simples" in page and mine.header.code in page and waiting.header.code in page
    assert theirs.header.code not in page and BODY not in page and "PDF ainda não gerado pela clínica." in page
    (pdf_link,) = [part.split('"')[0] for part in page.split(f'href="{base}')[1:]]
    response = client.get(base + pdf_link)
    assert response.status_code == 302 and "/documents/" in response["Location"]
    assert "Maria" not in response["Location"] and "Receita" not in response["Location"]
    download = client.get(response["Location"])
    assert download.status_code == 200 and download["Content-Type"] == "application/pdf"
    _document_id, pdf_id = pdf_link.strip("/").split("/")
    assert client.get(f"{base}{theirs.header.sysid}/{pdf_id}/").status_code == 404
    member = Client()
    member.force_login(ready.side.reception)
    assert member.get(base).status_code in (403, 404)


def test_the_portal_has_the_pdf_made_and_tells_the_patient_once(portal, settings, monkeypatch):
    """#227: issued without a PDF, the document is not lost; the notice goes when there is something to open."""
    ready, client, base = portal
    settings.SKELETON_PUBLIC_URL = "https://app.example.test"
    sent = []
    monkeypatch.setattr(PatientService, "send_notice", lambda self, **told: sent.append(told) or NoticeResult(True))
    document = issue(ready.clinic, ready.adult, "alone", pdf=False)
    assert sent == [] and "PDF ainda não gerado pela clínica." in client.get(base).content.decode()
    with pdf_engine_double():
        run_pending_jobs()
    page = client.get(base).content.decode()
    assert document.header.code in page and "Baixar" in page and "PDF ainda não gerado" not in page
    (notice,) = sent
    assert notice["idempotency_key"] == f"med_portal:document:{document.header.sysid}"
    assert notice["text"].endswith("/apps/med_portal/documentos/")
    assert "Receita" not in notice["text"] and document.header.code not in notice["text"]
    issue(ready.clinic, ready.child, "child")  # Nobody enters the portal for the child.
    assert len(sent) == 1


def test_a_revoked_link_closes_the_documents_page(portal):
    ready, client, base = portal
    issue(ready.clinic, ready.adult, "mine")
    (link,) = ready.links(ready.adult)
    ready.revoke(link)
    assert client.get(base).status_code in (403, 404)
