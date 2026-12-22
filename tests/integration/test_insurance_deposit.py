"""An operator's deposit for its guides (#110) is never a fiscal document of the patient.

Convênios registers what the operator deposited as payments of the guides' charges, whose payer is
the operator (its CNPJ). ``med_finance.payment_registered`` reaches the NFS-e and the Receita Saúde
like any payment: the NFS-e, when the practice issues, goes to the operator as the service taker;
the Receita Saúde, which is the patient's, leaves the payment without a receipt.
"""

from __future__ import annotations

import pytest

from applications.med_finance.service_api import FinanceService
from applications.med_health_receipt.service_api import HealthReceiptService
from applications.med_insurance.tests import scenario as insurance
from applications.med_insurance.tests.statement_xml import statement
from applications.med_insurance.tests.test_statements import LINES, three_issued
from applications.med_nfse.service_api import NfseService
from applications.med_scheduling.service_api import SchedulingService
from skeleton.testing.jobs import run_pending_jobs

PATIENT_CPF = "11144477735"
PROFESSIONAL_CPF = "52998224725"


@pytest.fixture
def ready(clinic):
    scenario = insurance.build(clinic)
    for app in ("med_signature", "med_nfse", "med_health_receipt"):
        clinic.activate(app)
    side = clinic.a
    groups = side.groups
    scheduling = SchedulingService()
    with clinic.as_user(side.admin) as admin:
        scheduling.update_practice(
            actor=admin,
            changes=(("legal_name", "Clínica Boa Saúde Ltda"), ("tax_id", insurance.CNPJ_CLINIC)),
            expected_revision=scheduling.practice(actor=admin).revision,
        )
        professional = scheduling.professional(actor=admin, professional_id=scenario.professional.sysid)
        scheduling.update_professional(
            actor=admin,
            professional_id=professional.sysid,
            changes=(("tax_id", PROFESSIONAL_CPF),),
            expected_revision=professional.revision,
        )
        NfseService().setup(actor=admin, writer_group_ids=(groups["finance"],), idempotency_key="nfse")
        HealthReceiptService().setup(
            actor=admin, writer_group_ids=(groups["finance"], groups["physicians"]), idempotency_key="receipts"
        )
    return scenario


def deposit(scenario):
    operator = three_issued(scenario)
    made = scenario.import_statement(operator, statement(LINES)).statements[0]
    scenario.open_desk()
    result = scenario.receive(made.sysid)
    assert result.registered == 2
    run_pending_jobs()


def fiscal_issuer(scenario, issuer):
    with scenario.as_finance() as actor:
        desk = FinanceService().desks(actor=actor)[0]
        FinanceService().set_fiscal_issuer(
            actor=actor, desk_id=desk.sysid, fiscal_issuer=issuer, expected_revision=desk.revision
        )


def test_the_nfse_of_a_deposit_goes_to_the_operator(ready):
    from datetime import date

    with ready.as_finance() as actor:
        NfseService().configure_emitter(
            actor=actor,
            enabled=True,
            mode="review",
            environment="restricted",
            cnpj=insurance.CNPJ_CLINIC,
            municipality="3550308",
            starts_on=date(2025, 1, 1),
            expected_revision=None,
        )
    deposit(ready)
    with ready.as_finance() as actor:
        assert NfseService().review_payments(actor=actor).created == 2
        invoices = NfseService().invoices(actor=actor)
    assert {(row.payer_document, row.payer_name) for row in invoices} == {(insurance.CNPJ, "Saúde Boa")}
    assert sorted(row.amount for row in invoices) == [10_000, 15_000]
    assert all(PATIENT_CPF not in str(row) for row in invoices)


def test_a_deposit_gets_no_receita_saude(ready):
    from datetime import date

    fiscal_issuer(ready, "professional")
    with ready.clinic.as_user(ready.side.doctor) as doctor:
        HealthReceiptService().configure(
            actor=doctor,
            professional_id=ready.professional.sysid,
            enabled=True,
            mode="automatic",
            starts_on=date(2025, 1, 1),
        )
    deposit(ready)
    with ready.as_finance() as actor:
        result = HealthReceiptService().review_payments(actor=actor)
        receipts = HealthReceiptService().receipts(actor=actor)
    assert (result.created, result.skipped) == (0, 2)
    assert receipts == ()
