"""The operator's deposit received in the Finance, the reconciliation report and the guide events (#110)."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from django.test import Client
from django.urls import reverse

from applications.med_finance.service_api import FinanceService
from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound
from skeleton.testing.events import capture_events
from skeleton.testing.jobs import run_pending_jobs

from ..models import Guide
from ..service_api import GUIDE_EVENT_FIELDS, InsuranceService
from ..services import pending
from . import scenario as setup
from .statement_xml import Line, statement
from .test_statements import LINES, three_issued

scenario = setup.scenario


def imported(scenario, lines=LINES, **values):
    operator = three_issued(scenario)
    made = scenario.import_statement(operator, statement(lines, **values)).statements[0]
    return operator, made


def by_number(scenario):
    return {guide.number: guide for guide in scenario.guides("issued")}


def report(scenario, **values):
    day = setup.next_monday()
    with scenario.as_finance() as actor:
        return InsuranceService().reconciliation(
            actor=actor, start=day - timedelta(days=1), end=day + timedelta(days=1), **values
        )


def test_the_deposit_of_a_statement_settles_the_charges_of_the_guides(scenario):
    _, made = imported(scenario)
    scenario.open_desk()
    with scenario.as_finance() as actor:
        lines = InsuranceService().receipt_lines(actor=actor, statement_id=made.sysid)
    assert [(line.guide.number, line.released, line.balance, line.proposed) for line in lines] == [
        ("00000001", 15_000, 15_000, 15_000),
        ("00000002", 10_000, 15_000, 10_000),
        ("00000003", 0, 15_000, 0),
    ]
    result = scenario.receive(made.sysid)
    assert (result.registered, result.amount) == (2, 25_000)
    guides = by_number(scenario)
    assert [guides[n].received_amount for n in sorted(guides)] == [15_000, 10_000, 0]
    charges = {charge.sysid: charge for charge in scenario.charges()}
    states = [(charges[guides[n].charge_id].status, charges[guides[n].charge_id].balance) for n in sorted(guides)]
    # The glossed part stays open in the Finance until someone accepts the glosa (#254).
    assert states == [("paid", 0), ("partially_paid", 5_000), ("open", 15_000)]
    with scenario.as_finance() as actor:
        payments = FinanceService().payments(actor=actor, charge_id=guides["00000001"].charge_id)
        assert [(item.method, item.amount) for item in payments] == [("bank_transfer", 15_000)]
        assert FinanceService().patient_balance(actor=actor, patient_id=scenario.patient.sysid) == 0
    # Confirming again registers nothing more.
    again = scenario.receive(made.sysid, amounts=[(guides["00000002"].sysid, 5_000)])
    assert (again.registered, again.repeated) == (0, 1)
    assert by_number(scenario)["00000002"].received_amount == 10_000


def test_an_amount_above_the_balance_refuses_the_whole_deposit(scenario):
    _, made = imported(scenario)
    scenario.open_desk()
    guides = by_number(scenario)
    with pytest.raises(InvalidInput) as error:
        scenario.receive(made.sysid, amounts=[(guides["00000001"].sysid, 15_000), (guides["00000002"].sysid, 15_001)])
    assert list(error.value.errors["amounts"]) == ["Guia 00000002: o valor passa o saldo da conta."]
    assert {guide.received_amount for guide in scenario.guides("issued")} == {0}
    assert {charge.status for charge in scenario.charges()} == {"open"}


def test_without_an_open_desk_the_deposit_waits(scenario):
    _, made = imported(scenario)
    with pytest.raises(Conflict) as error:
        scenario.receive(made.sysid)
    assert error.value.code == "no_open_session"
    org = scenario.clinic.org_a.pk
    finance = Client()
    finance.force_login(scenario.side.finance)
    guide = by_number(scenario)["00000001"]
    response = finance.post(
        reverse("med_insurance:receive", args=(org, made.sysid)),
        {"method": "bank_transfer", f"amount-{guide.sysid}": "150,00", "idempotency_key": "page"},
        follow=True,
    )
    assert "Abra o caixa padrão no Financeiro antes de registrar o recebimento." in response.content.decode()


def test_a_reversal_in_the_finance_is_followed_by_the_guide(scenario):
    _, made = imported(scenario)
    scenario.open_desk()
    scenario.receive(made.sysid)
    guide = by_number(scenario)["00000001"]
    with scenario.as_finance() as actor:
        (payment,) = FinanceService().payments(actor=actor, charge_id=guide.charge_id)
        FinanceService().reverse_payment(
            actor=actor, payment_id=payment.sysid, reason="Depósito devolvido", expected_revision=payment.revision
        )
    with capture_events() as published:
        run_pending_jobs()
    assert by_number(scenario)["00000001"].received_amount == 0
    (event,) = [item for item in published if item.event_type == "med_insurance.guide_reconciled"]
    assert (event.record_sysid, event.data["received_amount"]) == (guide.sysid, 0)
    with capture_events() as published:
        run_pending_jobs()  # nothing left: a repeated event would change nothing either
    assert by_number(scenario)["00000001"].received_amount == 0


def test_a_deposit_typed_wrong_is_reversed_and_received_again(scenario):
    _, made = imported(scenario)
    scenario.open_desk()
    guides = by_number(scenario)
    first = guides["00000001"]
    scenario.receive(made.sysid, amounts=[(first.sysid, 1_500)])  # R$ 15,00 typed for R$ 150,00
    with scenario.as_finance() as actor:
        (payment,) = FinanceService().payments(actor=actor, charge_id=first.charge_id)
        FinanceService().reverse_payment(
            actor=actor, payment_id=payment.sysid, reason="Valor digitado errado", expected_revision=payment.revision
        )
    run_pending_jobs()
    assert by_number(scenario)["00000001"].received_amount == 0
    with scenario.as_finance() as actor:
        lines = {
            line.guide.number: line for line in InsuranceService().receipt_lines(actor=actor, statement_id=made.sysid)
        }
    assert (lines["00000001"].done, lines["00000001"].proposed) == (False, 15_000)
    again = scenario.receive(made.sysid, amounts=[(first.sysid, 15_000)])
    assert (again.registered, again.amount) == (1, 15_000)
    assert by_number(scenario)["00000001"].received_amount == 15_000
    with scenario.as_finance() as actor:
        payments = FinanceService().payments(actor=actor, charge_id=first.charge_id)
    assert sorted((item.status, item.amount) for item in payments) == [("registered", 15_000), ("reversed", 1_500)]
    # A repeated confirmation still registers nothing.
    repeated = scenario.receive(made.sysid, amounts=[(first.sysid, 15_000)])
    assert (repeated.registered, repeated.repeated) == (0, 1)
    assert by_number(scenario)["00000001"].received_amount == 15_000


def test_the_report_adds_up_the_guides(scenario):
    operator, made = imported(scenario)
    before = report(scenario)
    assert (before.total.billed, before.total.received, before.total.glossed, before.total.pending) == (
        45_000,
        0,
        20_000,
        25_000,
    )
    scenario.open_desk()
    scenario.receive(made.sysid)
    after = report(scenario)
    (row,) = after.rows
    guides = by_number(scenario).values()
    expected = (
        len(guides),
        sum(guide.amount for guide in guides),
        sum(guide.received_amount for guide in guides),
        sum(guide.glossed_amount for guide in guides),
        sum(pending(guide.amount, guide.received_amount, guide.glossed_amount) for guide in guides),
    )
    assert (
        (row.guides, row.billed, row.received, row.glossed, row.pending) == expected == (3, 45_000, 25_000, 20_000, 0)
    )
    assert row.operator_name == "Saúde Boa" and after.total.pending == 0
    assert report(scenario, operator_id=scenario.operator(ans_code="654321", cnpj="33000167000101").sysid).rows == ()
    with pytest.raises(InvalidInput):
        with scenario.as_finance() as actor:
            InsuranceService().reconciliation(actor=actor, start=date(2026, 1, 2), end=date(2026, 1, 1))


def test_the_report_is_shown_and_downloaded_as_csv(scenario):
    _, made = imported(scenario)
    org = scenario.clinic.org_a.pk
    day = setup.next_monday()
    finance = Client()
    finance.force_login(scenario.side.finance)
    query = {"start": (day - timedelta(days=1)).isoformat(), "end": (day + timedelta(days=1)).isoformat()}
    text = finance.get(reverse("med_insurance:reconciliation", args=(org,)), query).content.decode()
    assert "Saúde Boa" in text and "R$ 450,00" in text and "R$ 200,00" in text
    found = finance.get(reverse("med_insurance:reconciliation", args=(org,)), {**query, "format": "csv"})
    assert found["Content-Disposition"].startswith('attachment; filename="convenios-conciliacao-')
    rows = found.content.decode("utf-8-sig").split("\r\n")
    assert rows[0] == "Operadora;Guias;Faturado;Recebido;Glosado;Pendente"
    assert rows[1] == "Saúde Boa;3;450,00;0,00;200,00;250,00"


def test_a_formula_in_an_operator_name_is_written_as_text(scenario):
    from ..services import csv_text

    assert csv_text(("a",), [("=1+1", "-2", "@x", "ok")]).split("\r\n")[1] == "'=1+1;'-2;'@x;ok"


def test_the_deposit_is_refused_to_a_reader_and_to_another_organization(scenario):
    _, made = imported(scenario)
    scenario.open_desk()
    with pytest.raises(Forbidden):
        scenario.receive(made.sysid, amounts=[], user=scenario.side.reception)
    clinic = scenario.clinic
    with clinic.as_user(clinic.b.finance, clinic.org_b) as actor:
        with pytest.raises(NotFound):
            InsuranceService().receive_statement(actor=actor, statement_id=made.sysid, amounts=(), idempotency_key="b")


def test_the_guide_events_carry_its_state_and_no_personal_data(scenario):
    operator = scenario.priced()
    scenario.billing()
    with capture_events() as published:
        scenario.visit("cons")
    (issued,) = [item for item in published if item.event_type == "med_insurance.guide_issued"]
    guide = by_number(scenario)["00000001"]
    assert (issued.table_key, issued.record_sysid, issued.record_revision) == (
        "med_insurance.guide",
        guide.sysid,
        guide.revision,
    )
    assert issued.data == {
        "operator": str(operator.sysid),
        "operator_name": "Saúde Boa",
        "performed_on": setup.next_monday().isoformat(),
        "kind": "consultation",
        "status": "issued",
        "amount": 15_000,
        "received_amount": 0,
        "glossed_amount": 0,
    }
    partial = [Line("00000001", released=10_000, glosses=[(1, 5_000, "1705")])]
    with capture_events() as published:
        scenario.import_statement(operator, statement(partial, issued_on=date(2026, 12, 20)))
    (denied,) = published
    assert (denied.event_type, denied.data["received_amount"], denied.data["glossed_amount"]) == (
        "med_insurance.guide_reconciled",
        0,
        5_000,
    )
    # The appeal won: a later statement releases the whole value; the guide stands with nothing denied.
    with capture_events() as published:
        scenario.import_statement(
            operator, statement([Line("00000001")], number="DEM-0002", issued_on=date(2026, 12, 27))
        )
    (recovered,) = published
    assert (recovered.data["received_amount"], recovered.data["glossed_amount"]) == (0, 0)
    for event in (issued, denied, recovered):
        assert set(event.data) == set(GUIDE_EVENT_FIELDS)
        text = str(event.data)
        for private in ("Maria", "11144477735", "0001234567890", "10101012", "Dra. Ana", "123456", "00000001"):
            assert private not in text
    with scenario.clinic.as_system():
        assert Guide.objects.get().operator_name == "Saúde Boa"
