"""The Receita Saúde receipt from the payment to the issuance, through the public services only."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime
from unittest import mock

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from applications.med_finance.service_api import FinanceService
from applications.med_patients.service_api import PatientService
from skeleton.service_api import Conflict, InvalidInput, NotFound, Unavailable
from skeleton.testing.jobs import run_pending_jobs

from .. import services
from ..service_api import HealthReceiptService
from .scenario import DOCTOR_CPF, PATIENT_CPF, PAYER_CPF, SP, build


@pytest.fixture
def scenario(clinic):
    return build(clinic)


def _receipts(scenario, user=None, **filters):
    with scenario.clinic.as_user(user or scenario.side.finance) as actor:
        return HealthReceiptService().receipts(actor=actor, **filters)


# ---------------------------------------------------------------- installation


def test_the_app_does_not_activate_without_its_dependencies(clinic):
    from skeleton.testing.applications import activate_app, open_app

    # The clinic has the Medvita Core apps active; organization B turns the finance off.
    clinic.deactivate("med_finance", clinic.org_b)
    open_app("med_health_receipt")
    with pytest.raises(ValueError, match="med_finance"):
        activate_app("med_health_receipt", clinic.org_b.pk)


# ---------------------------------------------------------------- review and eligibility


def test_a_pix_payment_of_a_patient_with_cpf_becomes_a_pending_receipt(scenario):
    scenario.configure()
    payment = scenario.pay(scenario.patient())
    result = scenario.review()
    assert (result.created, result.skipped, result.remaining) == (1, 0, 0)
    (receipt,) = _receipts(scenario)
    assert receipt.payment_id == payment.sysid and receipt.status == "pending"
    assert (receipt.issuer_cpf, receipt.payer_cpf, receipt.amount) == (DOCTOR_CPF, PATIENT_CPF, 25000)
    assert receipt.beneficiary_cpf == PATIENT_CPF


def test_review_mode_leaves_the_receipt_in_review_until_approved(scenario):
    scenario.configure(mode="review")
    scenario.pay(scenario.patient())
    scenario.review()
    (receipt,) = _receipts(scenario)
    assert receipt.status == "in_review"
    with scenario.clinic.as_user(scenario.side.doctor) as doctor:
        approved = HealthReceiptService().approve(
            actor=doctor, receipt_id=receipt.sysid, expected_revision=receipt.revision
        )
    assert approved.status == "pending"


def test_without_settings_no_payment_gets_a_receipt(scenario):
    scenario.pay(scenario.patient())
    result = scenario.review()
    assert (result.created, result.skipped) == (0, 1)
    assert _receipts(scenario) == ()


def test_a_company_payer_gets_no_receipt_with_the_reason(scenario):
    scenario.configure()
    scenario.pay(scenario.patient(), payer=("Empresa Ltda", "11222333000181"))
    assert (scenario.review().skipped, _receipts(scenario)) == (1, ())


@pytest.mark.parametrize(
    ("issuer", "payer", "reason"),
    [
        ("11222333000181", PAYER_CPF, "issuer_is_company"),
        (DOCTOR_CPF, "11222333000181", "payer_is_company"),
        (DOCTOR_CPF, "12345678900", "payer_without_cpf"),
        (DOCTOR_CPF, "", "payer_without_cpf"),
    ],
)
def test_eligibility_rules(issuer, payer, reason):
    data = mock.Mock(status="registered", issuer_document=issuer, payer_document=payer, amount=100)
    professional = mock.Mock(tax_id=DOCTOR_CPF)
    settings = mock.Mock(enabled=True, starts_on=date(2025, 1, 1))
    assert services.ineligibility(data, professional, settings, date(2026, 5, 1)) == reason


def test_eligibility_needs_the_settings_on_and_started():
    data = mock.Mock(status="registered", issuer_document=DOCTOR_CPF, payer_document=PAYER_CPF, amount=100)
    professional = mock.Mock(tax_id=DOCTOR_CPF)
    assert services.ineligibility(data, professional, None, date(2026, 5, 1)) == "issuance_off"
    off = mock.Mock(enabled=False, starts_on=date(2025, 1, 1))
    assert services.ineligibility(data, professional, off, date(2026, 5, 1)) == "issuance_off"
    later = mock.Mock(enabled=True, starts_on=date(2027, 1, 1))
    assert services.ineligibility(data, professional, later, date(2026, 5, 1)) == "before_start"
    assert services.ineligibility(data, None, later, date(2026, 5, 1)) == "no_professional"


def test_cpf_check_digits():
    assert services.is_cpf(DOCTOR_CPF) and services.is_cpf("529.982.247-25")
    assert not services.is_cpf("52998224724") and not services.is_cpf("11111111111") and not services.is_cpf("")


def test_a_repeated_event_keeps_one_notice_and_one_receipt(scenario):
    from ..integration import on_payment_registered
    from ..models import PaymentNotice

    scenario.configure()
    payment = scenario.pay(scenario.patient())
    envelope = mock.Mock(
        record_sysid=payment.sysid, organization_id=scenario.clinic.org_a.pk, data={"charge": str(payment.charge_id)}
    )
    with scenario.clinic.as_user(scenario.side.admin):
        on_payment_registered(envelope)
        assert PaymentNotice.objects.filter(payment_id=payment.sysid).count() == 1
    scenario.review()
    assert scenario.review().created == 0
    assert len(_receipts(scenario)) == 1


def test_two_receipts_for_one_payment_are_refused_by_the_database(scenario):
    from ..models import HealthReceipt

    scenario.configure()
    scenario.pay(scenario.patient())
    scenario.review()
    with scenario.clinic.as_user(scenario.side.admin):
        original = HealthReceipt.objects.get()
        values = {
            field.attname: getattr(original, field.attname)
            for field in HealthReceipt._meta.concrete_fields
            if field.attname not in ("sysid", "created_at", "updated_at", "revision")
        }
        # The model's validation refuses it first; the unique constraint refuses it in a race.
        with pytest.raises((IntegrityError, ValidationError)), transaction.atomic():
            HealthReceipt(**values).save()


def test_a_payment_of_a_desk_the_actor_does_not_read_waits_for_who_reads_it(scenario):
    scenario.configure()
    scenario.pay(scenario.patient())
    result = scenario.review(scenario.side.doctor)
    assert (result.created, result.unreadable, result.remaining) == (0, 1, 1)
    assert scenario.review().created == 1


# ---------------------------------------------------------------- who reads and writes


def test_the_professional_reads_its_own_receipts_without_reading_the_desk(scenario):
    scenario.configure()
    scenario.pay(scenario.patient())
    scenario.review()
    assert len(_receipts(scenario, scenario.side.doctor)) == 1


def test_who_does_not_read_the_book_reads_no_receipt(scenario):
    scenario.configure()
    scenario.pay(scenario.patient())
    scenario.review()
    with scenario.clinic.as_user(scenario.side.reception) as actor, pytest.raises(NotFound):
        HealthReceiptService().receipts(actor=actor)
    # Another organization, where the app is not active, has no receipts service at all.
    with scenario.clinic.as_user(scenario.clinic.b.finance, scenario.clinic.org_b) as actor, pytest.raises(Unavailable):
        HealthReceiptService().receipts(actor=actor)


def test_only_the_professional_or_a_desk_writer_configures(scenario):
    with scenario.clinic.as_user(scenario.side.reception) as actor, pytest.raises(NotFound):
        HealthReceiptService().configure(
            actor=actor,
            professional_id=scenario.professional.sysid,
            enabled=True,
            mode="automatic",
            starts_on=date(2025, 1, 1),
        )
    created = scenario.configure(mode="review")
    assert created.occupation == "225"
    with scenario.clinic.as_user(scenario.side.finance) as actor:
        changed = HealthReceiptService().configure(
            actor=actor,
            professional_id=scenario.professional.sysid,
            enabled=True,
            mode="automatic",
            starts_on=date(2025, 1, 1),
            expected_revision=created.revision,
        )
        assert changed.mode == "automatic"
        with pytest.raises(Conflict):
            HealthReceiptService().configure(
                actor=actor,
                professional_id=scenario.professional.sysid,
                enabled=False,
                mode="automatic",
                starts_on=date(2025, 1, 1),
                expected_revision=created.revision,
            )
        with pytest.raises(InvalidInput):
            HealthReceiptService().configure(
                actor=actor,
                professional_id=scenario.professional.sysid,
                enabled=True,
                mode="sometimes",
                starts_on=date(2025, 1, 1),
                expected_revision=changed.revision,
            )


# ---------------------------------------------------------------- issuance


def test_the_batch_file_follows_the_manual_and_marks_the_receipts_sent(scenario):
    scenario.configure()
    scenario.pay(scenario.patient())
    scenario.review()
    (receipt,) = _receipts(scenario)
    year = timezone.localtime(receipt.paid_at).year
    with scenario.clinic.as_user(scenario.side.doctor) as doctor:
        made = HealthReceiptService().export_batch(actor=doctor, professional_id=scenario.professional.sysid, year=year)
        with pytest.raises(Conflict):
            HealthReceiptService().export_batch(actor=doctor, professional_id=scenario.professional.sysid, year=year)
    columns = made.content.strip().split(";")
    assert len(columns) == 16
    assert columns[1:4] == ["R01.001.001", "225", "250,00"]
    assert (columns[6], columns[7], columns[8], columns[13], columns[14]) == (
        "PF",
        PATIENT_CPF,
        PATIENT_CPF,
        "S",
        DOCTOR_CPF,
    )
    assert PATIENT_CPF not in made.filename and "Maria" not in made.filename
    (sent,) = _receipts(scenario)
    assert (sent.status, sent.batch_key) == ("sent", made.batch_key)
    with scenario.clinic.as_user(scenario.side.doctor) as doctor:
        assert (
            HealthReceiptService().undo_batch(
                actor=doctor, professional_id=scenario.professional.sysid, batch_key=made.batch_key
            )
            == 1
        )
    assert _receipts(scenario)[0].status == "pending"


def _received_at(moment):
    """The finance's fiscal data with the payment received at ``moment``."""
    read = FinanceService.fiscal_data
    return mock.patch.object(
        FinanceService, "fiscal_data", lambda self, **values: replace(read(self, **values), received_at=moment)
    )


def test_outside_a_page_the_day_of_the_payment_is_the_clinics(scenario):
    """The REST API runs in the server's zone, UTC, where 22:00 in Brasília is already the next day (#257)."""
    scenario.configure()
    scenario.pay(scenario.patient())
    with timezone.override("UTC"):
        with _received_at(datetime(2026, 12, 31, 22, 0, tzinfo=SP)):
            scenario.review()
        assert len(_receipts(scenario, start=date(2026, 12, 1), end=date(2027, 1, 1))) == 1
        with scenario.clinic.as_user(scenario.side.doctor) as doctor:
            values = {"actor": doctor, "professional_id": scenario.professional.sysid}
            with pytest.raises(Conflict):
                HealthReceiptService().export_batch(**values, year=2027)
            made = HealthReceiptService().export_batch(**values, year=2026)
    assert made.content.split(";")[0] == "31/12/2026"


def test_outside_a_page_the_evening_before_the_start_gets_no_receipt(scenario):
    scenario.configure(starts_on=date(2027, 1, 1))
    scenario.pay(scenario.patient())
    with timezone.override("UTC"), _received_at(datetime(2026, 12, 31, 22, 0, tzinfo=SP)):
        scenario.review()
    assert _receipts(scenario) == ()


def test_registering_the_number_issues_the_receipt_with_cas(scenario):
    scenario.configure()
    scenario.pay(scenario.patient())
    scenario.review()
    (receipt,) = _receipts(scenario)
    service = HealthReceiptService()
    with scenario.clinic.as_user(scenario.side.doctor) as doctor:
        with pytest.raises(InvalidInput):
            service.register_issuance(
                actor=doctor, receipt_id=receipt.sysid, protocol=" ", expected_revision=receipt.revision
            )
        issued = service.register_issuance(
            actor=doctor, receipt_id=receipt.sysid, protocol="RS-2026-0001", expected_revision=receipt.revision
        )
        with pytest.raises(Conflict):
            service.register_issuance(
                actor=doctor, receipt_id=receipt.sysid, protocol="RS-2026-0002", expected_revision=receipt.revision
            )
    assert (issued.status, issued.protocol, issued.issued_at is not None) == ("issued", "RS-2026-0001", True)


def test_a_professional_sees_and_issues_only_its_own_receipts(scenario):
    scenario.configure()
    scenario.pay(scenario.patient())
    scenario.review()
    (receipt,) = _receipts(scenario)
    bruno, _ = scenario.second_professional()
    with scenario.clinic.as_user(bruno) as actor:
        assert HealthReceiptService().receipts(actor=actor) == ()
        with pytest.raises(NotFound):
            HealthReceiptService().register_issuance(
                actor=actor, receipt_id=receipt.sysid, protocol="X", expected_revision=receipt.revision
            )
    assert len(_receipts(scenario, scenario.side.doctor)) == 1


def test_another_professional_does_not_issue(scenario, clinic):
    scenario.configure()
    scenario.pay(scenario.patient())
    scenario.review()
    (receipt,) = _receipts(scenario)
    with clinic.as_user(clinic.a.reception) as actor, pytest.raises(NotFound):
        HealthReceiptService().register_issuance(
            actor=actor, receipt_id=receipt.sysid, protocol="X", expected_revision=receipt.revision
        )


# ---------------------------------------------------------------- reversal


def _reverse(scenario, payment):
    with scenario.clinic.as_user(scenario.side.finance) as actor:
        current = next(
            item
            for item in FinanceService().payments(actor=actor, charge_id=payment.charge_id)
            if item.sysid == payment.sysid
        )
        FinanceService().reverse_payment(
            actor=actor, payment_id=payment.sysid, reason="Erro", expected_revision=current.revision, void_receipt=True
        )
    run_pending_jobs()


def test_reversing_a_pending_receipt_discards_it(scenario):
    scenario.configure()
    payment = scenario.pay(scenario.patient())
    scenario.review()
    _reverse(scenario, payment)
    assert _receipts(scenario, statuses=("discarded",))[0].payment_id == payment.sysid


def test_reversing_an_issued_receipt_waits_for_the_cancellation(scenario):
    scenario.configure()
    payment = scenario.pay(scenario.patient())
    scenario.review()
    (receipt,) = _receipts(scenario)
    with scenario.clinic.as_user(scenario.side.doctor) as doctor:
        HealthReceiptService().register_issuance(
            actor=doctor, receipt_id=receipt.sysid, protocol="RS-1", expected_revision=receipt.revision
        )
    _reverse(scenario, payment)
    (pending,) = _receipts(scenario)
    assert pending.status == "cancel_pending"
    with scenario.clinic.as_user(scenario.side.doctor) as doctor:
        cancelled = HealthReceiptService().register_cancellation(
            actor=doctor, receipt_id=pending.sysid, expected_revision=pending.revision
        )
    assert cancelled.status == "cancelled"


def test_a_reversal_before_the_review_leaves_no_receipt(scenario):
    scenario.configure()
    payment = scenario.pay(scenario.patient())
    _reverse(scenario, payment)
    assert (scenario.review().created, _receipts(scenario)) == (0, ())


# ---------------------------------------------------------------- report and retention


def test_the_monthly_report_adds_up_the_receipts(scenario):
    scenario.configure()
    first = scenario.pay(scenario.patient())
    scenario.pay(scenario.patient(cpf=PAYER_CPF, name="João Paciente"))
    scenario.review()
    receipts = _receipts(scenario)
    with scenario.clinic.as_user(scenario.side.doctor) as doctor:
        issued = next(row for row in receipts if row.payment_id == first.sysid)
        HealthReceiptService().register_issuance(
            actor=doctor, receipt_id=issued.sysid, protocol="RS-1", expected_revision=issued.revision
        )
        paid = timezone.localtime(issued.paid_at)
        report = HealthReceiptService().monthly_report(
            actor=doctor, professional_id=scenario.professional.sysid, year=paid.year, month=paid.month
        )
    counts = dict(report.counts)
    assert (counts["issued"], counts["pending"]) == (1, 1)
    assert (report.issued_total, report.received_total) == (25000, 50000)


def test_the_desk_manager_sees_every_report_and_a_professional_only_its_own(scenario):
    scenario.configure()
    scenario.pay(scenario.patient())
    scenario.review()
    (receipt,) = _receipts(scenario)
    paid = timezone.localtime(receipt.paid_at)
    period = {"year": paid.year, "month": paid.month}
    with scenario.clinic.as_user(scenario.side.finance) as actor:
        report = HealthReceiptService().monthly_report(
            actor=actor, professional_id=scenario.professional.sysid, **period
        )
    assert dict(report.counts)["pending"] == 1
    # Another professional reads the report through what he sees: none of Dra. Ana's receipts.
    bruno, _ = scenario.second_professional()
    with scenario.clinic.as_user(bruno) as actor:
        other = HealthReceiptService().monthly_report(
            actor=actor, professional_id=scenario.professional.sysid, **period
        )
    assert sum(count for _, count in other.counts) == 0
    assert (other.issued_total, other.received_total) == (0, 0)


def test_fiscal_deadline_counts_five_years_from_the_next_year():
    assert services.fiscal_deadline(datetime(2026, 3, 10)) == date(2032, 1, 1)


def test_anonymizing_a_patient_with_an_issued_receipt_is_vetoed(scenario):
    scenario.configure()
    patient = scenario.patient()
    scenario.pay(patient)
    scenario.review()
    (receipt,) = _receipts(scenario)
    with scenario.clinic.as_user(scenario.side.doctor) as doctor:
        HealthReceiptService().register_issuance(
            actor=doctor, receipt_id=receipt.sysid, protocol="RS-1", expected_revision=receipt.revision
        )
    with scenario.clinic.as_user(scenario.side.admin) as admin:
        current = PatientService().get(actor=admin, patient_id=patient.sysid)
        with pytest.raises(Conflict) as error:
            PatientService().anonymize(actor=admin, patient_id=patient.sysid, expected_revision=current.revision)
        assert "Receita Saúde" in str(error.value.detail)
        report = PatientService().data_report(actor=admin, patient_id=patient.sysid)
        assert "Recibo do Receita Saúde" in repr(report)
    from ..integration import keeps_patient

    # Out of the keeping period (five years from the next January), the guard does not veto.
    later = date(timezone.localdate().year + 7, 1, 1)
    with (
        scenario.clinic.as_user(scenario.side.admin),
        mock.patch("django.utils.timezone.localdate", return_value=later),
    ):
        assert keeps_patient(patient_id=patient.sysid) is None


def test_the_charge_panel_shows_the_situation(scenario):
    """On the charge page, in the panels or in the side column of the finance (medvita-core#465)."""
    from django.test import Client
    from django.urls import reverse

    scenario.configure()
    payment = scenario.pay(scenario.patient())
    scenario.review()
    client = Client()
    client.force_login(scenario.side.finance)
    page = client.get(reverse("med_finance:charge", args=(scenario.clinic.org_a.pk, payment.charge_id)))
    assert 'data-panel="med_health_receipt.receipt"' in page.content.decode()


def test_the_receipts_page_shows_the_situation_in_the_base_tones(scenario):
    """v6 (#144): the situation by ``status_badge``, the second line of a cell without ``<br>``, labels per cell."""
    from django.test import Client
    from django.urls import reverse

    scenario.configure()
    scenario.pay(scenario.patient())
    scenario.review()
    client = Client()
    client.force_login(scenario.side.doctor)
    page = client.get(reverse("med_health_receipt:home", args=(scenario.clinic.org_a.pk,))).content.decode()
    table = page[page.index("<table") : page.index("</table>")]
    assert '<span class="badge badge-warning badge-dot">Aguardando emissão</span>' in table
    assert "<br" not in table and 'class="badge"' not in table
    assert 'data-label="Pagador"' in table and '<span class="cell-secondary">' in table and "<time" in table
