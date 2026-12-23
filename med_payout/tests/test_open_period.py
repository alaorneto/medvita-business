"""The period before its closing (#232): the check of the amounts, the professional's own part and the bills' state."""

from __future__ import annotations

from datetime import timedelta
from unittest import mock

import pytest

from applications.med_finance.service_api import ChargeItemInput, FinanceService
from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound
from skeleton.testing.jobs import run_pending_jobs

from .. import service_api
from ..service_api import PayoutService
from . import scenario as setup

scenario = setup.scenario


def later(scenario, days: int = 1):
    return mock.patch.object(service_api, "_today", return_value=scenario.today() + timedelta(days=days))


def check(scenario, start, end):
    with scenario.as_finance() as actor:
        return PayoutService().preview_period(actor=actor, start=start, end=end)


def test_the_check_has_the_amounts_the_closing_keeps_with_the_balance_carried(scenario):
    scenario.join("ana")
    scenario.revenue_rule("ana", ("ana", "percent", 6000))
    group = scenario.group("ana")
    scenario.expense_rule(group, setup.RENT, "equal")
    first = scenario.today().replace(day=1)
    scenario.expense(setup.RENT, 30_000)
    with later(scenario):
        shown = check(scenario, first, scenario.today())
    assert [(row.revenue, row.expense, row.balance, row.payout) for row in shown.rows] == [(0, 30_000, -30_000, 0)]
    assert shown.bill_count == 0
    scenario.close()
    scenario.pay("ana", ("C1", 100_000))
    start = scenario.today() + timedelta(days=1)
    with later(scenario, 2):
        shown = check(scenario, start, start)
        (row,) = shown.rows
        assert (row.revenue, row.carried_in, row.balance, row.payout) == (60_000, -30_000, 30_000, 30_000)
        assert (shown.bill_count, shown.bill_total, shown.clinic_revenue) == (1, 30_000, 40_000)
        assert check(scenario, start, start).digest == shown.digest
        with scenario.as_finance() as actor:
            service = PayoutService()
            values = {"start": start, "end": start, "due_date": start, "idempotency_key": "once"}
            with pytest.raises(Conflict) as refused:
                service.close_period(actor=actor, expected_digest="other", **values)
            assert refused.value.code == "preview_changed"
            closed = service.close_period(actor=actor, expected_digest=shown.digest, **values)
            again = service.close_period(actor=actor, expected_digest=shown.digest, **values)
            assert again.closing.sysid == closed.closing.sysid
            with pytest.raises(Conflict) as refused:
                service.preview_period(actor=actor, start=start, end=start)
            assert refused.value.code == "period_closed"
    (kept,) = closed.settlements
    assert (kept.revenue, kept.expense, kept.carried_in, kept.payout) == (60_000, 0, -30_000, 30_000)
    assert len(scenario.bills()) == 1


def test_only_who_closes_sees_the_check(scenario):
    today = scenario.today()
    with scenario.clinic.as_user(scenario.users["ana"]) as actor, pytest.raises((NotFound, Forbidden)):
        PayoutService().preview_period(actor=actor, start=today, end=today)
    with pytest.raises(InvalidInput):
        check(scenario, today, today)  # Not over yet.
    scenario.clinic.activate("med_payout", scenario.clinic.org_b)
    with scenario.clinic.as_user(scenario.clinic.b.finance, scenario.clinic.org_b) as actor, pytest.raises(NotFound):
        PayoutService().preview_period(actor=actor, start=today, end=today)


def test_an_amount_written_off_was_not_received_and_is_never_shared(scenario):
    scenario.join("ana")
    scenario.revenue_rule("ana", ("ana", "percent", 10000))
    finance = FinanceService()
    booked = scenario.appointment("ana")
    with scenario.clinic.as_user(scenario.side.reception) as actor:
        charge = finance.create_charge(
            actor=actor,
            patient_id=scenario.patient.sysid,
            items=(ChargeItemInput(code="C1", description="Consulta", unit_amount=50_000),),
            appointment_id=booked.sysid,
            idempotency_key="written-off",
        ).charge
        finance.open_session(actor=actor, idempotency_key="session")
        finance.register_payment(
            actor=actor,
            charge_id=charge.sysid,
            method="pix",
            amount=20_000,
            expected_revision=charge.revision,
            idempotency_key="part",
            issue_receipt=False,
        )
        current = finance.charge(actor=actor, charge_id=charge.sysid).charge
        finance.write_off_charge(
            actor=actor,
            charge_id=charge.sysid,
            reason="Paciente não vai pagar",
            expected_revision=current.revision,
            idempotency_key="off",
        )
    run_pending_jobs()
    closed = scenario.close()
    assert closed.closing.revenue_total == 20_000
    assert [bill.amount for bill in scenario.bills()] == [20_000]


def test_the_professional_sees_their_own_open_period_only_with_every_reading(scenario):
    for who in ("ana", "bruno"):
        scenario.join(who)
        scenario.revenue_rule(who, (who, "percent", 6000))
        scenario.pay(who, ("C1", 100_000))
    service = PayoutService()
    # The doctor does not read the cash desk: no partial amount is said.
    with scenario.clinic.as_user(scenario.users["ana"]) as actor:
        assert service.my_open_period(actor=actor) is None
        assert service.takes_part(actor=actor)
    # A doctor who is also of the finance reads what the amount depends on.
    scenario.clinic.join_groups(scenario.side, scenario.users["ana"], "finance", "reception")
    with scenario.clinic.as_user(scenario.users["ana"]) as actor:
        found = service.my_open_period(actor=actor)
    assert found is not None and (found.revenue, found.expense, found.balance) == (60_000, 0, 60_000)
    assert [line[0] for line in found.lines] == ["revenue"]
    with scenario.as_finance() as actor:
        assert service.my_open_period(actor=actor) is None  # Not a professional of the sharing.
        assert not service.takes_part(actor=actor)


def test_the_bills_state_comes_from_the_finance(scenario):
    scenario.join("ana")
    scenario.revenue_rule("ana", ("ana", "percent", 10000))
    scenario.pay("ana", ("C1", 100_000))
    closed = scenario.close()
    (row,) = closed.settlements
    service, finance = PayoutService(), FinanceService()
    with scenario.as_finance() as actor:
        assert service.bill_states(actor=actor, closing_id=closed.closing.sysid) == ((row.sysid, "open"),)
        (bill,) = finance.bills_for_origin(actor=actor, origin_app="med_payout", origin_key=str(row.sysid))
        finance.pay_bill(
            actor=actor,
            bill_id=bill.sysid,
            method="pix",
            amount=bill.balance,
            expected_revision=bill.revision,
            idempotency_key="paid",
        )
        (summary,) = service.closing_summaries(actor=actor)
        assert (summary.shared, summary.payable, summary.bill_state) == (100_000, 100_000, "paid")
        assert service.refused_bills(actor=actor) == ()
    with scenario.clinic.as_user(scenario.users["ana"]) as actor:
        for read in (service.closing_summaries, service.refused_bills):
            with pytest.raises(NotFound):
                read(actor=actor)
        with pytest.raises(NotFound):
            service.bill_states(actor=actor, closing_id=closed.closing.sysid)
