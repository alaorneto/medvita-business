"""The notice of what is new in the portal (#194): on the patient's preferred channel, never the content.

A receipt issued by the desk, or a document of the chart once its PDF exists (#227), reaches the patient as
"there is something new in the portal", with the portal's address (``ExternalAccessService.portal_url``) and
nothing of the receipt or the document. Only a patient with a live access is told; the contact and
the consent are the registry's, rechecked by ``PatientService.send_notice`` (here a double).
"""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest

from applications.med_finance.service_api import ChargeItemInput, FinanceService
from applications.med_patients.service_api import NoticeResult, PatientService
from applications.med_records.service_api import RecordsService
from skeleton.service_api import NotFound, Unavailable
from skeleton.testing.jobs import run_pending_jobs

from .. import jobs, notices
from . import scenario


@pytest.fixture
def told(clinic, settings, monkeypatch):
    settings.SKELETON_PUBLIC_URL = "https://app.example.test"
    sent: list[dict] = []

    def send_notice(self, **kwargs):
        sent.append(kwargs)
        return NoticeResult(True)

    monkeypatch.setattr(PatientService, "send_notice", send_notice)
    ready = scenario.build(clinic)
    with clinic.as_user(clinic.a.admin) as admin:
        FinanceService().setup(actor=admin, writer_group_ids=(clinic.a.groups["reception"],), idempotency_key="fin")
    with clinic.as_user(clinic.a.reception) as actor:
        FinanceService().open_session(actor=actor, idempotency_key="session")
    ready.sent = sent
    return ready


def pay(ready, patient, key):
    finance = FinanceService()
    with ready.clinic.as_user(ready.clinic.a.reception) as actor:
        charge = finance.create_charge(
            actor=actor,
            patient_id=patient.sysid,
            items=(ChargeItemInput(description="Consulta de cardiologia", unit_amount=25000),),
            idempotency_key=f"charge-{key}",
        ).charge
        finance.register_payment(
            actor=actor,
            charge_id=charge.sysid,
            method="pix",
            amount=charge.balance,
            expected_revision=charge.revision,
            idempotency_key=f"pay-{key}",
            issue_receipt=True,
        )
    run_pending_jobs()


def enter(ready):
    ready.invite(ready.adult)
    _address, path = ready.sent_link()
    _client, response = ready.accept(ready.person(scenario.ADULT), path)
    assert response.status_code == 200


def test_the_text_names_only_the_kind_and_the_address():
    text = notices.text("document", "https://app.example.test/portal/x/apps/med_portal/")
    assert "documento novo" in text and text.endswith("https://app.example.test/portal/x/apps/med_portal/")


def test_a_new_receipt_reaches_the_patient_with_access_only(told):
    pay(told, told.adult, "before")  # No access yet: nobody is told.
    assert told.sent == []
    enter(told)
    pay(told, told.adult, "after")
    (notice,) = told.sent
    organization = told.clinic.org_a.pk
    assert notice["patient_id"] == told.adult.sysid and notice["purpose"] == "med_patients.contact"
    assert f"https://app.example.test/portal/{organization}/apps/med_portal/recibos/" in notice["text"]
    assert "recibo novo" in notice["text"] and "cardiologia" not in notice["text"] and "250" not in notice["text"]
    pay(told, told.child, "child")  # The child has no access to the portal.
    assert len(told.sent) == 1


def pdfs(monkeypatch, *states):
    """The Medvita Core answering with the PDFs of a document; the calls that ask for one are recorded."""
    asked: list[dict] = []
    monkeypatch.setattr(
        RecordsService, "document_pdfs", lambda self, **kwargs: tuple(SimpleNamespace(state=state) for state in states)
    )
    monkeypatch.setattr(RecordsService, "issue_document_pdf", lambda self, **kwargs: asked.append(kwargs))
    return asked


@pytest.fixture
def queued(monkeypatch):
    """The jobs of the portal put in the queue, which still run: (code, what they carry)."""
    found: list[tuple[str, dict]] = []
    enqueue = jobs.enqueue

    def recorded(code, actor_id, organization_id, **payload):
        found.append((code, {name: str(value) for name, value in payload.items()}))
        enqueue(code, actor_id, organization_id, **payload)

    monkeypatch.setattr(jobs, "enqueue", recorded)
    return found


def ran():
    """The jobs of the portal that were due, and how each ended."""
    return sorted((item.job_type, item.error_class) for item in run_pending_jobs() if item.job_type in jobs.TYPES)


def published(told, patient=None):
    """The event of the Medvita Core, issued or asked for: identifiers only."""
    return SimpleNamespace(
        data=(("patient", str((patient or told.adult).sysid)), ("code", "DOC-1"), ("kind", "certificate")),
        record_sysid=uuid4(),
        actor_id=told.clinic.a.doctor.pk,
        organization_id=told.clinic.org_a.pk,
    )


def test_a_document_is_told_once_its_pdf_exists(told, monkeypatch, queued):
    enter(told)
    envelope = published(told)
    asked = pdfs(monkeypatch)  # The doctor issued the document and asked for no PDF.
    with told.clinic.as_system(told.clinic.org_a):
        notices.on_document_issued(envelope)
    run_pending_jobs()
    (request,) = asked
    assert request["document_id"] == envelope.record_sysid and request["actor"].pk == told.clinic.a.doctor.pk
    assert request["idempotency_key"] == f"med_portal:document:{envelope.record_sysid}"
    assert told.sent == [], "asking for the PDF tells nobody"

    pdfs(monkeypatch, "available", "failed")
    with told.clinic.as_system(told.clinic.org_a):
        notices.on_document_pdf_requested(envelope)
        notices.on_document_pdf_requested(envelope)  # The PDF asked for twice, with different keys.
    run_pending_jobs()
    notice = told.sent[0]
    assert "documento novo" in notice["text"] and "certificate" not in notice["text"] and "DOC-1" not in notice["text"]
    # The page that lists it (#227), and nothing of which document it is.
    assert notice["text"].endswith("/apps/med_portal/documentos/") and str(envelope.record_sysid) not in notice["text"]
    # One notice per document: the owner of the message sends one key once.
    assert {item["idempotency_key"] for item in told.sent} == {f"med_portal:document:{envelope.record_sysid}"}
    document = {"document_id": str(envelope.record_sysid)}
    ids = {**document, "patient_id": str(told.adult.sysid)}
    assert queued == [(jobs.PREPARE, document), *[(jobs.WAIT, ids)] * 2, *[(jobs.TELL, ids)] * 2]


@pytest.mark.parametrize("state", ["pending", "rendering"])
def test_a_pdf_being_made_is_waited_for_with_a_limit(told, monkeypatch, queued, state):
    enter(told)
    pdfs(monkeypatch, state)
    envelope = published(told)
    with told.clinic.as_system(told.clinic.org_a):
        notices.on_document_pdf_requested(envelope)
    assert ran() == [(jobs.WAIT, "Unavailable")]
    assert ran() == [], "the next attempt is later"
    assert told.sent == [] and [code for code, _payload in queued] == [jobs.WAIT]
    assert jobs.TYPES[jobs.WAIT].max_attempts == jobs.MAX_ATTEMPTS
    (_code, payload), doctor = queued[0], told.clinic.a.doctor
    with told.clinic.as_user(doctor) as actor, pytest.raises(Unavailable):
        jobs.wait(actor=actor, **payload)
    pdfs(monkeypatch, "available")
    with told.clinic.as_user(doctor) as actor:
        jobs.wait(actor=actor, **payload)
    run_pending_jobs()
    assert len(told.sent) == 1


def test_a_failed_pdf_or_an_unreadable_document_is_never_told(told, monkeypatch, queued):
    enter(told)
    asked = pdfs(monkeypatch, "failed")
    with told.clinic.as_system(told.clinic.org_a):
        notices.on_document_issued(published(told))
        notices.on_document_pdf_requested(published(told))
    assert ran() == [(jobs.PREPARE, ""), (jobs.WAIT, "")]

    def missing(self, **kwargs):
        raise NotFound()

    monkeypatch.setattr(RecordsService, "document_pdfs", missing)
    with told.clinic.as_system(told.clinic.org_a):
        notices.on_document_issued(published(told))
        notices.on_document_pdf_requested(published(told))
    assert ran() == [(jobs.PREPARE, ""), (jobs.WAIT, "")]  # Ended, with nothing to try again.
    assert told.sent == [] and asked == [] and jobs.TELL not in dict(queued)


def test_nobody_is_told_without_access(told, queued):
    with told.clinic.as_system(told.clinic.org_a):
        notices.on_document_issued(published(told))
        notices.on_document_pdf_requested(published(told))
    assert queued == []
    enter(told)
    told.revoke(told.links(told.adult)[0])
    with told.clinic.as_system(told.clinic.org_a):
        assert notices.tell(told.adult.sysid, "document", "again") == "no_access"
    assert told.sent == []
