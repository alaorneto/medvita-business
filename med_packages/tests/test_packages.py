"""Packages of sessions, recurring plans and quotes, each one turned into charges (#61–#64)."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from unittest import mock

import pytest

from applications.med_finance.service_api import FinanceService
from skeleton.service_api import Conflict, InvalidInput, NotFound
from skeleton.testing.jobs import run_pending_jobs

from ..service_api import PackagesService, QuoteItemInput, add_months, cycle_window
from . import scenario as setup

scenario = setup.scenario


# ------------------------------------------------------------------------------------ rules


def test_the_cycles_follow_the_start_and_the_short_months():
    assert add_months(date(2026, 1, 31), 1) == date(2026, 2, 28)
    assert add_months(date(2028, 1, 31), 1) == date(2028, 2, 29)
    assert add_months(date(2026, 11, 15), 3) == date(2027, 2, 15)
    assert cycle_window(date(2026, 1, 31), 1, 1) == (date(2026, 1, 31), date(2026, 2, 27))
    assert cycle_window(date(2026, 1, 31), 1, 2) == (date(2026, 2, 28), date(2026, 3, 30))


# ------------------------------------------------------------------------------------ packages


def test_a_completed_visit_uses_one_session_and_an_exhausted_package_uses_none(scenario):
    product = scenario.product(sessions=2, appointment_type_id=scenario.kinds["physio"].sysid)
    sold = scenario.sell(product)
    assert (sold.sessions_left, sold.state) == (2, "active")
    (charge,) = scenario.charges("package:")
    assert (charge.total, charge.patient_id) == (120_000, scenario.patient.sysid)
    scenario.visit("cons")
    assert scenario.packages()[0].sessions_left == 2
    scenario.visit()
    scenario.visit()
    (found,) = scenario.packages()
    assert (found.sessions_used, found.sessions_left, found.state) == (2, 0, "exhausted")
    scenario.visit()
    assert scenario.packages()[0].sessions_used == 2


def test_a_repeated_event_uses_no_second_session(scenario):
    from ..integration import on_appointment_completed

    scenario.sell(scenario.product())
    done = scenario.visit()
    envelope = mock.Mock(
        record_sysid=done.sysid,
        organization_id=scenario.clinic.org_a.pk,
        occurred_at=datetime.now().astimezone(),
        data={
            "patient": str(scenario.patient.sysid),
            "appointment_type": str(done.appointment_type_id),
            "starts_at": done.starts_at.isoformat(),
        },
    )
    with scenario.clinic.as_user(scenario.side.admin):
        on_appointment_completed(envelope)
    assert scenario.packages()[0].sessions_used == 1


def test_an_expired_package_is_not_used(scenario):
    product = scenario.product(validity_days=1)
    scenario.sell(product)
    scenario.visit()
    (found,) = scenario.packages()
    assert found.sessions_used == 0
    with mock.patch("applications.med_packages.service_api._today", return_value=scenario.today() + timedelta(days=30)):
        assert scenario.packages()[0].state == "expired"


def test_the_package_that_expires_first_is_used_first(scenario):
    longer = scenario.sell(scenario.product(validity_days=0, name="Sem validade"))
    sooner = scenario.sell(scenario.product(validity_days=60, name="Dois meses"))
    scenario.visit()
    used = {item.sysid: item.sessions_used for item in scenario.packages()}
    assert (used[sooner.sysid], used[longer.sysid]) == (1, 0)


def test_a_plan_is_not_sold_as_a_package_and_a_cancelled_package_is_not_used(scenario):
    plan = scenario.product(kind="plan", name="Acompanhamento", amount=20_000, sessions=0, interval_months=1)
    with pytest.raises(InvalidInput):
        scenario.sell(plan)
    sold = scenario.sell(scenario.product())
    with scenario.as_reception() as actor:
        PackagesService().cancel_package(actor=actor, package_id=sold.sysid, expected_revision=sold.revision)
        with pytest.raises(Conflict):
            PackagesService().cancel_package(actor=actor, package_id=sold.sysid, expected_revision=sold.revision + 1)
    scenario.visit()
    assert scenario.packages()[0].sessions_used == 0


# ------------------------------------------------------------------------------------ plans


def test_each_cycle_makes_one_charge_and_a_cancelled_plan_makes_no_more(scenario):
    plan = scenario.product(kind="plan", name="Acompanhamento", amount=20_000, sessions=0, interval_months=1)
    today = scenario.today()
    start = today - timedelta(days=5)
    with scenario.as_reception() as actor:
        joined = PackagesService().join_plan(
            actor=actor,
            patient_id=scenario.patient.sysid,
            product_id=plan.sysid,
            starts_on=start,
            idempotency_key="join",
        )
        with pytest.raises(Conflict):
            PackagesService().join_plan(
                actor=actor,
                patient_id=scenario.patient.sysid,
                product_id=plan.sysid,
                starts_on=start,
                idempotency_key="again",
            )
    run_pending_jobs()
    run_pending_jobs()
    assert [item.total for item in scenario.charges("cycle:")] == [20_000]
    later = datetime.now().astimezone() + timedelta(days=70)
    with mock.patch("django.utils.timezone.now", return_value=later):
        run_pending_jobs()
        run_pending_jobs()
    charges = scenario.charges("cycle:")
    assert len(charges) == 3 == len({item.origin_key for item in charges})
    with scenario.as_reception() as actor:
        (found,) = PackagesService().memberships(actor=actor, patient_id=scenario.patient.sysid)
        assert [cycle.number for cycle in found.cycles] == [1, 2, 3]
        assert found.cycles[1].starts_on == add_months(start, 1)
        PackagesService().cancel_membership(actor=actor, membership_id=joined.sysid, expected_revision=found.revision)
    with mock.patch("django.utils.timezone.now", return_value=later + timedelta(days=95)):
        run_pending_jobs()
    assert len(scenario.charges("cycle:")) == 3


# ------------------------------------------------------------------------------------ quotes


def test_an_approved_quote_becomes_a_charge_with_the_same_lines(scenario):
    with scenario.clinic.as_user(scenario.side.finance) as actor:
        prices = {item.code: item for item in FinanceService().price_items(actor=actor)}
    service = PackagesService()
    with scenario.as_reception() as actor:
        quote = service.create_quote(
            actor=actor,
            patient_id=scenario.patient.sysid,
            items=(
                QuoteItemInput(quantity=4, price_item_id=prices["20103018"].sysid, discount_amount=5_000),
                QuoteItemInput(description="Avaliação postural", unit_amount=8_000),
            ),
            valid_until=scenario.today() + timedelta(days=10),
            idempotency_key="quote",
        )
        assert (quote.code, quote.total, quote.state) == ("OR000001", 4 * 15_000 - 5_000 + 8_000, "open")
        with pytest.raises(InvalidInput):
            service.approve_quote(actor=actor, quote_id=quote.sysid, approval_via="", expected_revision=quote.revision)
        approved = service.approve_quote(
            actor=actor, quote_id=quote.sysid, approval_via="Na recepção", expected_revision=quote.revision
        )
        with pytest.raises(Conflict) as twice:
            service.approve_quote(
                actor=actor, quote_id=quote.sysid, approval_via="Na recepção", expected_revision=approved.revision
            )
        assert twice.value.code == "not_open"
        detail = FinanceService().charge(actor=actor, charge_id=approved.charge_id)
    assert approved.state == "approved" and approved.approved_by_id == scenario.side.reception.pk
    assert [(item.code, item.quantity, item.unit_amount, item.discount_amount) for item in detail.items] == [
        ("20103018", 4, 15_000, 5_000),
        ("", 1, 8_000, 0),
    ]
    assert detail.charge.total == quote.total


def test_an_expired_quote_is_not_approved(scenario):
    service = PackagesService()
    with scenario.as_reception() as actor:
        quote = service.create_quote(
            actor=actor,
            patient_id=scenario.patient.sysid,
            items=(QuoteItemInput(description="Avaliação", unit_amount=8_000),),
            valid_until=scenario.today(),
            idempotency_key="quote",
        )
        with pytest.raises(InvalidInput):
            service.create_quote(
                actor=actor,
                patient_id=scenario.patient.sysid,
                items=(QuoteItemInput(description="Avaliação", unit_amount=8_000, discount_amount=8_000),),
                valid_until=scenario.today(),
                idempotency_key="bad",
            )
    later = scenario.today() + timedelta(days=1)
    with mock.patch("applications.med_packages.service_api._today", return_value=later):
        with scenario.as_reception() as actor:
            with pytest.raises(Conflict) as error:
                service.approve_quote(
                    actor=actor, quote_id=quote.sysid, approval_via="Telefone", expected_revision=quote.revision
                )
            assert service.quote(actor=actor, quote_id=quote.sysid).state == "expired"
    assert error.value.code == "expired"


# ------------------------------------------------------------------------------------ access and the tab


def test_the_tab_shows_the_balance_only_to_who_reads_the_book(scenario):
    from ..integration import reads_packages

    scenario.sell(scenario.product(sessions=3))
    scenario.visit()
    with scenario.as_reception() as actor:
        summary = PackagesService().patient_summary(actor=actor, patient_id=scenario.patient.sysid)
        assert reads_packages(actor=actor, patient_id=scenario.patient.sysid)
    assert [item.sessions_left for item in summary.packages] == [2]
    with scenario.clinic.as_user(scenario.side.doctor) as actor:
        assert not reads_packages(actor=actor, patient_id=scenario.patient.sysid)
        with pytest.raises(NotFound):
            PackagesService().patient_summary(actor=actor, patient_id=scenario.patient.sysid)
    with scenario.clinic.as_user(scenario.clinic.b.reception, scenario.clinic.org_b) as actor:
        with pytest.raises(NotFound):
            PackagesService().packages(actor=actor, patient_id=scenario.patient.sysid)
