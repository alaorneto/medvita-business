"""The notice of what is new in the portal (#194): on the patient's preferred channel, never the content.

A receipt issued by the desk, or a document issued by the chart, reaches the patient as "there is
something new in the portal", with the portal's address (``ExternalAccessService.portal_url``) and
nothing of the receipt or the document. Only a patient with a live access is told; the contact and
the consent are the registry's, rechecked by ``PatientService.send_notice`` (here a double).
"""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest

from applications.med_finance.service_api import ChargeItemInput, FinanceService
from applications.med_patients.service_api import NoticeResult, PatientService
from skeleton.testing.jobs import run_pending_jobs

from .. import notices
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


def test_a_new_document_and_a_revoked_access(told):
    enter(told)
    envelope = SimpleNamespace(data=(("patient", str(told.adult.sysid)), ("kind", "certificate")), record_sysid=uuid4())
    with told.clinic.as_system(told.clinic.org_a):
        notices.on_document_issued(envelope)
    (notice,) = told.sent
    assert "documento novo" in notice["text"] and "certificate" not in notice["text"]
    # The page that lists it (#227), and nothing of which document it is.
    assert notice["text"].endswith("/apps/med_portal/documentos/") and str(envelope.record_sysid) not in notice["text"]
    assert notice["idempotency_key"] == f"med_portal:document:{envelope.record_sysid}"
    told.revoke(told.links(told.adult)[0])
    with told.clinic.as_system(told.clinic.org_a):
        assert notices.tell(told.adult.sysid, "document", "again") == "no_access"
    assert len(told.sent) == 1
