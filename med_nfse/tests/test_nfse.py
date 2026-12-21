"""The NFS-e from the payment to the issuer (#11–#16), with the issuer double and the A1 of the run."""

from __future__ import annotations

import base64
import io
import zipfile
from datetime import date

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound
from skeleton.testing.jobs import run_pending_jobs

from .. import backends, services
from ..models import Invoice
from ..service_api import NfseService
from . import scenario as setup
from .scenario import CNPJ, OTHER_CNPJ, PATIENT_CPF, SP

scenario = setup.scenario


def test_the_emitter_is_checked_field_by_field(scenario):
    with pytest.raises(InvalidInput) as error:
        scenario.configure(cnpj="11222333000180", municipality="35503", series="90000")
    assert set(error.value.errors) == {"cnpj", "municipality", "series"}
    with pytest.raises(InvalidInput) as error:
        scenario.configure(simples="3")
    assert set(error.value.errors) == {"simples_rate"}
    emitter = scenario.configure(cnpj="11.222.333/0001-81")
    assert (emitter.cnpj, emitter.next_number, emitter.environment) == (CNPJ, 1, "restricted")
    with scenario.clinic.as_user(scenario.side.finance) as actor, pytest.raises(Conflict) as error:
        NfseService().configure_emitter(
            actor=actor,
            enabled=True,
            mode="review",
            environment="restricted",
            cnpj=CNPJ,
            municipality="3550308",
            starts_on=date(2025, 1, 1),
        )
    assert error.value.code == "emitter_exists"
    with scenario.clinic.as_user(scenario.side.reception) as actor, pytest.raises(NotFound):
        NfseService().emitter(actor=actor)


def test_a_payment_of_the_practice_becomes_an_invoice_in_review(scenario):
    scenario.configure()
    scenario.pay(scenario.patient())
    with scenario.clinic.as_user(scenario.side.finance) as actor:
        assert NfseService().notices_to_review(actor=actor) == 1
    result = scenario.review()
    assert (result.created, result.skipped, result.remaining) == (1, 0, 0)
    invoice = scenario.only()
    assert invoice.status == "in_review" and invoice.amount == 25000
    assert (invoice.payer_document, invoice.payer_name) == (PATIENT_CPF, "Maria Paciente")
    assert scenario.issuer.sent == []
    assert scenario.review().created == 0  # The same payment keeps one invoice.


def test_sending_signs_the_dps_and_keeps_the_nfse(scenario):
    scenario.configure()
    scenario.pay(scenario.patient())
    scenario.review()
    scenario.emit(scenario.only())
    invoice = scenario.only()
    assert invoice.status == "issued" and invoice.nfse_number == "1"
    assert invoice.access_key and (invoice.series, invoice.number) == ("1", 1)
    (sent,) = scenario.issuer.sent
    assert f'Id="DPS35503082{CNPJ}00001000000000000001"' in sent and "<SignatureValue>" in sent
    with scenario.clinic.as_user(scenario.side.finance) as actor:
        assert NfseService().emitter(actor=actor).next_number == 2
        found = NfseService().danfse(actor=actor, invoice_id=invoice.sysid)
    assert found.consult_url.endswith(invoice.access_key)
    assert ("Número da NFS-e", "1") in found.fields


def test_the_automatic_mode_sends_on_the_review(scenario):
    scenario.configure(mode="automatic")
    scenario.pay(scenario.patient())
    scenario.review()
    run_pending_jobs()
    assert scenario.only().status == "issued"


def test_a_lost_answer_is_recovered_by_the_dps_id_without_a_second_nfse(scenario):
    scenario.configure()
    scenario.pay(scenario.patient())
    scenario.review()
    scenario.issuer.answers.append("lost")
    scenario.emit(scenario.only())
    assert scenario.only().status == "queued"
    scenario.retry_later()  # The core's retry: the same signed DPS, E0014, recovered by its Id.
    invoice = scenario.only()
    assert invoice.status == "issued" and len(scenario.issuer.documents) == 1
    assert scenario.issuer.sent[0] == scenario.issuer.sent[1]


def test_a_municipality_outside_the_national_issuer_is_explained(scenario):
    scenario.configure()
    scenario.pay(scenario.patient())
    scenario.review()
    scenario.issuer.answers.append(backends.Submission(backends.REJECTED, codes=(backends.NOT_ADHERED_CODE,)))
    scenario.emit(scenario.only())
    invoice = scenario.only()
    assert (invoice.status, invoice.last_error) == ("rejected", "municipality_not_adhered")
    scenario.emit(invoice)  # Sent again, as a new DPS attempt with the same number.
    invoice = scenario.only()
    assert invoice.status == "issued" and invoice.number == 1
    with scenario.clinic.as_user(scenario.side.finance) as actor:
        assert NfseService().emitter(actor=actor).next_number == 2


def test_a_rejected_invoice_can_be_discarded_and_nothing_is_deleted(scenario):
    scenario.configure()
    scenario.pay(scenario.patient())
    scenario.review()
    scenario.issuer.answers.append(backends.Submission(backends.REJECTED, codes=("E0312",)))
    scenario.emit(scenario.only())
    invoice = scenario.only()
    assert invoice.last_error == "rejected:E0312"
    with scenario.clinic.as_user(scenario.side.finance) as actor:
        NfseService().discard(actor=actor, invoice_id=invoice.sysid, expected_revision=invoice.revision)
        with pytest.raises(Conflict):
            NfseService().discard(actor=actor, invoice_id=invoice.sysid, expected_revision=invoice.revision + 1)
    assert scenario.only().status == "discarded"


@pytest.mark.parametrize(
    ("issuer", "document", "reason"),
    [
        ("practice", CNPJ, ""),
        ("practice", OTHER_CNPJ, "issuer_other_cnpj"),
        ("professional", "52998224725", "issuer_not_cnpj"),
        ("practice", "", "issuer_not_cnpj"),
    ],
)
def test_eligibility_rules(issuer, document, reason):
    from types import SimpleNamespace

    data = SimpleNamespace(status="registered", issuer_kind=issuer, issuer_document=document, amount=100)
    emitter = SimpleNamespace(enabled=True, cnpj=CNPJ, starts_on=date(2025, 1, 1))
    assert services.ineligibility(data, emitter, date(2026, 1, 1)) == reason
    assert services.ineligibility(data, None, date(2026, 1, 1)) == "emission_off"
    if not reason:
        assert services.ineligibility(data, emitter, date(2024, 12, 31)) == "before_start"


def test_a_payment_before_the_start_gets_no_invoice(scenario):
    scenario.configure(starts_on=date(2099, 1, 1))
    scenario.pay(scenario.patient())
    result = scenario.review()
    assert (result.created, result.skipped) == (0, 1)
    assert scenario.invoices() == ()


def test_a_payer_without_a_valid_document_goes_without_tomador(scenario):
    scenario.configure()
    scenario.pay(scenario.patient(cpf=""))
    scenario.review()
    invoice = scenario.only()
    assert (invoice.payer_document, invoice.payer_name) == ("", "")
    scenario.emit(invoice)
    assert "<toma>" not in scenario.issuer.sent[0]


def test_two_invoices_for_one_payment_are_refused_by_the_database(scenario):
    scenario.configure()
    scenario.pay(scenario.patient())
    scenario.review()
    with scenario.clinic.as_system():
        original = Invoice.objects.get()
        values = {
            field.attname: getattr(original, field.attname)
            for field in Invoice._meta.concrete_fields
            if field.attname not in ("sysid", "created_at", "updated_at", "revision")
        }
        # The model's validation refuses it first; the unique constraint refuses it in a race.
        with pytest.raises((IntegrityError, ValidationError)), transaction.atomic():
            Invoice(**values).save()


def test_only_who_writes_the_book_reviews_and_sends(scenario):
    scenario.configure()
    scenario.pay(scenario.patient())
    with scenario.clinic.as_user(scenario.side.reception) as actor, pytest.raises(NotFound):
        NfseService().review_payments(actor=actor)
    assert scenario.review().created == 1
    with scenario.clinic.as_user(scenario.side.reception) as actor, pytest.raises(NotFound):
        NfseService().invoices(actor=actor)
    invoice = scenario.only()
    with scenario.clinic.as_user(scenario.side.doctor) as doctor, pytest.raises((NotFound, Forbidden)):
        NfseService().emit(actor=doctor, invoice_id=invoice.sysid, expected_revision=invoice.revision)


def test_the_other_organization_sees_nothing(scenario):
    scenario.configure()
    scenario.pay(scenario.patient())
    scenario.review()
    invoice = scenario.only()
    with scenario.clinic.as_user(scenario.clinic.b.finance, scenario.clinic.org_b) as actor:
        with pytest.raises(NotFound):
            NfseService().invoice(actor=actor, invoice_id=invoice.sysid)


def test_reversing_an_invoice_in_review_discards_it(scenario):
    scenario.configure()
    payment = scenario.pay(scenario.patient())
    scenario.review()
    scenario.reverse(payment)
    assert scenario.only().status == "discarded"


def test_reversing_a_notice_not_reviewed_gets_no_invoice(scenario):
    scenario.configure()
    payment = scenario.pay(scenario.patient())
    scenario.reverse(payment)
    result = scenario.review()
    assert (result.created, result.remaining) == (0, 0)


def test_reversing_an_issued_invoice_cancels_it_at_the_issuer(scenario):
    scenario.configure()
    payment = scenario.pay(scenario.patient())
    scenario.review()
    scenario.emit(scenario.only())
    scenario.reverse(payment)
    invoice = scenario.only()
    assert invoice.status == "cancelled" and invoice.cancelled_at is not None
    assert scenario.issuer.cancelled == [invoice.access_key]


def test_a_refused_cancellation_can_be_asked_again(scenario):
    scenario.configure()
    payment = scenario.pay(scenario.patient())
    scenario.review()
    scenario.emit(scenario.only())
    scenario.issuer.events.append(backends.EventResult(backends.REJECTED, ("E0840",)))
    scenario.reverse(payment)
    invoice = scenario.only()
    assert (invoice.status, invoice.last_error) == ("cancel_refused", "rejected:E0840")
    with scenario.clinic.as_user(scenario.side.finance) as actor:
        NfseService().retry_cancellation(actor=actor, invoice_id=invoice.sysid, expected_revision=invoice.revision)
    run_pending_jobs()
    assert scenario.only().status == "cancelled"


def test_a_reversal_while_sending_cancels_the_nfse_once_issued(scenario):
    scenario.configure()
    payment = scenario.pay(scenario.patient())
    scenario.review()
    scenario.issuer.answers.append("lost")  # The DPS is at the issuer, the answer did not come back.
    scenario.emit(scenario.only())
    scenario.reverse(payment)
    assert scenario.only().cancel_requested
    scenario.retry_later()
    assert scenario.only().status == "cancelled"


def test_the_month_report_has_the_xml_and_the_totals(scenario):
    scenario.configure()
    first = scenario.pay(scenario.patient())
    scenario.pay(scenario.patient(cpf="39053344705", name="João Paciente"))
    scenario.review()
    for invoice in scenario.invoices():
        scenario.emit(invoice)
    scenario.reverse(first)
    month = scenario.invoices()[0].issued_at.astimezone(SP).date()
    with scenario.clinic.as_user(scenario.side.finance) as actor:
        report = NfseService().month_report(actor=actor, year=month.year, month=month.month)
        with pytest.raises(InvalidInput):
            NfseService().month_report(actor=actor, year=month.year, month=13)
    assert (report.issued, report.cancelled) == (1, 1)
    assert (report.issued_total, report.cancelled_total) == (25000, 25000)
    assert report.filename == f"nfse-{CNPJ}-{month.year:04d}-{month.month:02d}.zip"
    archive = zipfile.ZipFile(io.BytesIO(base64.b64decode(report.zip_base64)))
    names = sorted(archive.namelist())
    assert names[-1] == "totais.csv" and len(names) == 3
    text = archive.read("totais.csv").decode("utf-8-sig")
    assert "total_emitido;250,00" in text and "total_cancelado;250,00" in text


def test_a_patient_with_an_nfse_is_kept_for_the_fiscal_period(scenario):
    from ..integration import keeps_patient

    scenario.configure()
    patient = scenario.patient()
    scenario.pay(patient)
    scenario.review()
    with scenario.clinic.as_system():
        assert keeps_patient(patient_id=patient.sysid) is None
    scenario.emit(scenario.only())
    with scenario.clinic.as_system():
        assert keeps_patient(patient_id=patient.sysid)
