"""The sharing of the revenue and the expenses, from the rules to the statement (#55–#59, #158, #159)."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from unittest import mock

import pytest

from skeleton.service_api import Conflict, InvalidInput, NotFound

from .. import rules
from ..integration import charge_panel, on_equipment_event
from ..service_api import PayoutService, ShareInput
from . import scenario as setup

scenario = setup.scenario
SERVICES, RENT = setup.SERVICES, setup.RENT


# ------------------------------------------------------------------------------------ rules


def test_the_largest_remainder_splits_exactly_and_always_the_same_way():
    assert rules.largest_remainder(1_000_001, [1, 1, 1]) == [333_334, 333_334, 333_333]
    assert rules.largest_remainder(400_000, [30, 10]) == [300_000, 100_000]
    assert rules.largest_remainder(-100, [1, 2]) == [-33, -67]
    assert sum(rules.largest_remainder(99_999, [7, 3, 5, 11])) == 99_999
    with pytest.raises(ValueError):
        rules.largest_remainder(100, [0, 0])


def test_the_most_specific_rule_in_force_wins():
    machine = uuid.uuid4()
    candidates = [
        rules.Candidate("general", "", None, date(2026, 1, 1), None),
        rules.Candidate("item", "C1", None, date(2026, 1, 1), None),
        rules.Candidate("machine", "", machine, date(2026, 1, 1), None),
        rules.Candidate("both", "C1", machine, date(2026, 1, 1), date(2026, 1, 31)),
    ]
    day = date(2026, 1, 15)
    assert rules.choose(candidates, item_code="C1", equipment_ids=[machine], day=day) == "both"
    assert rules.choose(candidates, item_code="C1", equipment_ids=[], day=day) == "item"
    assert rules.choose(candidates, item_code="X", equipment_ids=[machine], day=day) == "machine"
    assert rules.choose(candidates, item_code="X", equipment_ids=[], day=day) == "general"
    assert rules.choose(candidates, item_code="C1", equipment_ids=[machine], day=date(2026, 2, 1)) == "item"


def test_a_share_never_takes_more_than_the_portion():
    shares = [rules.Share("a", "percent", 6000), rules.Share("b", "fixed", 5000)]
    assert rules.share_revenue(10_000, base=10_000, item_total=10_000, quantity=1, shares=shares) == [6000, 4000]
    assert rules.share_revenue(-5_000, base=-5_000, item_total=10_000, quantity=1, shares=shares) == [-3000, -2000]


# ------------------------------------------------------------------------------------ members and rules


def test_a_professional_needs_an_active_supplier(scenario):
    with scenario.as_finance() as actor:
        with pytest.raises(InvalidInput) as error:
            PayoutService().add_member(
                actor=actor,
                professional_id=scenario.professionals["ana"].sysid,
                supplier_id=uuid.uuid4(),
                idempotency_key="no-supplier",
            )
    assert "supplier_id" in error.value.errors
    scenario.join("ana")
    with scenario.as_finance() as actor:
        with pytest.raises(InvalidInput):
            PayoutService().add_member(
                actor=actor,
                professional_id=scenario.professionals["ana"].sysid,
                supplier_id=scenario.suppliers["ana"].sysid,
                idempotency_key="twice",
            )


def test_overlapping_rules_and_shares_above_one_hundred_percent_are_refused(scenario):
    scenario.join("ana")
    scenario.revenue_rule("ana", ("ana", "percent", 5000), ends_on=date(2026, 6, 30))
    with pytest.raises(InvalidInput) as overlap:
        scenario.revenue_rule("ana", ("ana", "percent", 4000), starts_on=date(2026, 6, 1))
    assert "starts_on" in overlap.value.errors
    scenario.revenue_rule("ana", ("ana", "percent", 4000), starts_on=date(2026, 7, 1))
    scenario.join("bruno")
    with pytest.raises(InvalidInput) as above:
        scenario.revenue_rule("bruno", ("bruno", "percent", 8000), ("ana", "percent", 3000))
    assert "shares" in above.value.errors
    group = scenario.group("ana", "bruno")
    with pytest.raises(InvalidInput):
        scenario.expense_rule(
            group,
            RENT,
            "percent",
            shares=((scenario.members["ana"].sysid, 5000), (scenario.members["bruno"].sysid, 4000)),
        )
    with pytest.raises(InvalidInput):
        scenario.expense_rule(group, RENT, "usage")
    with pytest.raises(InvalidInput):
        scenario.expense_rule(group, "med_finance.unknown", "equal")


def test_only_the_managers_write_the_book(scenario):
    with scenario.clinic.as_user(scenario.side.reception) as actor:
        with pytest.raises(NotFound):
            PayoutService().book(actor=actor)
    with scenario.clinic.as_user(scenario.side.doctor) as actor:
        with pytest.raises(NotFound):
            PayoutService().members(actor=actor)


# ------------------------------------------------------------------------------------ closing


def test_the_item_rule_beats_the_general_rule_and_the_rest_stays_with_the_clinic(scenario):
    scenario.join("ana")
    scenario.revenue_rule("ana", ("ana", "percent", 3000))
    scenario.revenue_rule("ana", ("ana", "percent", 5000), item_code="C1")
    scenario.pay("ana", ("C1", 100_000), ("X9", 50_000))
    closing = scenario.close()
    ana = scenario.settlement(closing, "ana")
    assert ana.revenue == 50_000 + 15_000
    assert closing.closing.clinic_revenue == 150_000 - 65_000
    assert closing.closing.revenue_total == 150_000
    assert {line[1]: line[3] for line in ana.lines if line[0] == "revenue"} == {"C1": 50_000, "X9": 15_000}


def test_revenue_less_the_expenses_becomes_a_bill_to_the_professional(scenario):
    scenario.join("ana")
    scenario.join("bruno")
    scenario.revenue_rule("ana", ("ana", "percent", 10000))
    group = scenario.group("ana", "bruno")
    scenario.expense_rule(group, RENT, "equal")
    scenario.pay("ana", ("C1", 500_000))
    scenario.expense(RENT, 400_000)
    closing = scenario.close()
    ana, bruno = scenario.settlement(closing, "ana"), scenario.settlement(closing, "bruno")
    assert (ana.revenue, ana.expense, ana.balance, ana.payout) == (500_000, 200_000, 300_000, 300_000)
    assert (bruno.balance, bruno.carried_out, bruno.bill_id) == (-200_000, -200_000, None)
    bills = scenario.bills()
    assert [(item.supplier_id, item.amount, item.category) for item in bills] == [
        (scenario.suppliers["ana"].sysid, 300_000, SERVICES)
    ]
    assert ana.bill_id == bills[0].sysid and closing.closing.sealed


def test_a_negative_balance_is_carried_to_the_next_closing(scenario):
    scenario.join("ana")
    scenario.revenue_rule("ana", ("ana", "percent", 10000))
    group = scenario.group("ana")
    scenario.expense_rule(group, RENT, "equal")
    scenario.expense(RENT, 100_000)
    today = scenario.today()
    first = scenario.close()
    assert scenario.settlement(first, "ana").carried_out == -100_000 and not scenario.bills()
    scenario.pay("ana", ("C1", 300_000))
    tomorrow_close = _close_after(scenario, today)
    ana = scenario.settlement(tomorrow_close, "ana")
    assert (ana.carried_in, ana.revenue, ana.balance) == (-100_000, 300_000, 200_000)
    assert [item.amount for item in scenario.bills()] == [200_000]


def _close_after(scenario, today: date):
    """A second closing for the day after: the service is told today is two days ahead."""
    from datetime import timedelta

    from .. import service_api

    later = today + timedelta(days=1)
    with mock.patch.object(service_api, "_today", return_value=later + timedelta(days=1)):
        with scenario.as_finance() as actor:
            return PayoutService().close_period(
                actor=actor, start=later, end=later, due_date=later, idempotency_key=scenario.key("close")
            )


def test_a_closed_period_does_not_change_and_cannot_be_closed_again(scenario):
    scenario.join("ana")
    scenario.revenue_rule("ana", ("ana", "percent", 10000))
    scenario.pay("ana", ("C1", 100_000))
    closing = scenario.close(key="once")
    assert scenario.close(key="once").closing.sysid == closing.closing.sysid
    with pytest.raises(Conflict) as error:
        scenario.close(key="twice")
    assert error.value.code == "period_closed"
    with scenario.as_finance() as actor:
        assert PayoutService().pending(actor=actor) == 0
        found = PayoutService().closing(actor=actor, closing_id=closing.closing.sysid)
    assert found.closing.sealed and found.closing.revenue_total == 100_000


def test_a_reversal_after_the_closing_is_an_adjustment_of_the_next(scenario):
    scenario.join("ana")
    scenario.revenue_rule("ana", ("ana", "percent", 6000))
    payment = scenario.pay("ana", ("C1", 100_000))
    today = scenario.today()
    first = scenario.close()
    assert scenario.settlement(first, "ana").revenue == 60_000
    scenario.reverse(payment)
    with scenario.as_finance() as actor:
        assert PayoutService().pending(actor=actor) == 1
    second = _close_after(scenario, today)
    ana = scenario.settlement(second, "ana")
    assert (ana.revenue, ana.balance, ana.bill_id) == (-60_000, -60_000, None)
    assert second.closing.clinic_revenue == -40_000


def test_a_repeated_payment_event_is_ignored_and_another_organizations_never_arrives(scenario):
    from ..integration import on_payment_registered
    from ..models import PaymentNotice

    scenario.join("ana")
    payment = scenario.pay("ana", ("C1", 100_000))
    envelope = mock.Mock(
        record_sysid=payment.sysid,
        organization_id=scenario.clinic.org_a.pk,
        occurred_at=datetime.now(UTC),
        data={"charge": str(payment.charge_id), "amount": 100_000},
    )
    with scenario.clinic.as_user(scenario.side.admin):
        on_payment_registered(envelope)
        assert PaymentNotice.objects.filter(payment_id=payment.sysid).count() == 1
    with scenario.clinic.as_user(scenario.clinic.b.admin, scenario.clinic.org_b):
        assert not PaymentNotice.objects.exists()


# ------------------------------------------------------------------------------------ equipment


def _use(scenario, equipment: uuid.UUID, who: str, quantity: int) -> None:
    envelope = mock.Mock(
        event_type="med_equipment.equipment_used",
        record_sysid=uuid.uuid4(),
        organization_id=scenario.clinic.org_a.pk,
        occurred_at=datetime.now(UTC),
        data={
            "equipment": str(equipment),
            "label": "Ultrassom (EQ000001)",
            "professional": str(scenario.professionals[who].sysid),
            "appointment": "",
            "quantity": quantity,
            "used_at": datetime.now(UTC).isoformat(),
        },
    )
    with scenario.clinic.as_user(scenario.side.admin):
        on_equipment_event(envelope)
        on_equipment_event(envelope)


def _cost(scenario, equipment: uuid.UUID, amount: int) -> uuid.UUID:
    cost = uuid.uuid4()
    envelope = mock.Mock(
        event_type="med_equipment.cost_recorded",
        record_sysid=cost,
        organization_id=scenario.clinic.org_a.pk,
        occurred_at=datetime.now(UTC),
        data={"equipment": str(equipment), "label": "Ultrassom (EQ000001)", "category": RENT, "amount": amount},
    )
    with scenario.clinic.as_user(scenario.side.admin):
        on_equipment_event(envelope)
    return cost


def test_the_expense_of_an_equipment_is_divided_by_its_use(scenario):
    scenario.clinic.activate("med_equipment")
    scenario.join("ana")
    scenario.join("bruno")
    machine = uuid.uuid4()
    _use(scenario, machine, "ana", 30)
    _use(scenario, machine, "bruno", 10)
    cost = _cost(scenario, machine, 400_000)
    with scenario.as_finance() as actor:
        options = PayoutService().equipment_options(actor=actor)
    assert [(item.equipment_id, item.label) for item in options] == [(machine, "Ultrassom (EQ000001)")]
    group = scenario.group("ana", "bruno")
    scenario.expense_rule(group, RENT, "equal")
    scenario.expense_rule(group, RENT, "usage", equipment_id=machine)
    scenario.expense(RENT, 400_000, origin_app="med_equipment", origin_key=str(cost))
    scenario.expense(RENT, 100_000)
    closing = scenario.close()
    ana, bruno = scenario.settlement(closing, "ana"), scenario.settlement(closing, "bruno")
    assert (ana.expense, bruno.expense) == (300_000 + 50_000, 100_000 + 50_000)
    assert [line[3] for line in ana.lines if line[0] == "equipment"] == [-300_000]


def test_without_the_equipment_app_the_equipment_dimension_disappears(scenario):
    scenario.join("ana")
    machine = uuid.uuid4()
    _use(scenario, machine, "ana", 3)
    with scenario.as_finance() as actor:
        assert PayoutService().equipment_options(actor=actor) == ()
        assert not PayoutService().equipment_enabled(actor=actor)


# ------------------------------------------------------------------------------------ statements and panel


def test_each_professional_reads_only_their_own_statement(scenario):
    scenario.join("ana")
    scenario.join("bruno")
    scenario.revenue_rule("ana", ("ana", "percent", 10000))
    scenario.revenue_rule("bruno", ("bruno", "percent", 5000))
    scenario.pay("ana", ("C1", 100_000))
    scenario.pay("bruno", ("C1", 100_000))
    scenario.close()
    service = PayoutService()
    with scenario.clinic.as_user(scenario.users["ana"]) as actor:
        mine = service.my_statements(actor=actor)
    with scenario.clinic.as_user(scenario.users["bruno"]) as actor:
        theirs = service.my_statements(actor=actor)
        with pytest.raises(NotFound):
            service.statement(actor=actor, statement_id=mine[0].sysid)
    assert [item.balance for item in mine] == [100_000]
    assert [item.balance for item in theirs] == [50_000]
    with scenario.clinic.as_user(scenario.side.reception) as actor:
        assert service.my_statements(actor=actor) == ()
    with scenario.clinic.as_user(scenario.users["ana"]) as actor:
        document = service.statement_pdf(actor=actor, statement_id=mine[0].sysid)
        assert service.statement_pdf(actor=actor, statement_id=mine[0].sysid).sysid == document.sysid


def test_the_charge_panel_shows_the_split_only_to_who_manages_the_payout(scenario):
    scenario.join("ana")
    scenario.revenue_rule("ana", ("ana", "percent", 7000))
    payment = scenario.pay("ana", ("C1", 100_000))
    with scenario.as_finance() as actor:
        panel = charge_panel(actor=actor, charge_id=payment.charge_id)
    assert [(line.member_id, line.amount) for line in panel["lines"]] == [
        (scenario.members["ana"].sysid, 70_000),
        (None, 30_000),
    ]
    with scenario.clinic.as_user(scenario.side.reception) as actor:
        assert charge_panel(actor=actor, charge_id=payment.charge_id) is None


def test_share_input_is_checked(scenario):
    scenario.join("ana")
    with scenario.as_finance() as actor:
        with pytest.raises(InvalidInput):
            PayoutService().add_revenue_rule(
                actor=actor,
                professional_id=scenario.professionals["ana"].sysid,
                shares=(ShareInput(scenario.members["ana"].sysid, "percent", 0),),
                starts_on=date(2026, 1, 1),
                idempotency_key="zero",
            )
