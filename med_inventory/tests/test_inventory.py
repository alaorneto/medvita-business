"""The stock: the balance from the movements, the purchase with its payable, the adjustment, the alerts and the count (#32–#36)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest

from skeleton.service_api import Conflict, InvalidInput, NotFound
from skeleton.testing.jobs import run_pending_jobs

from ..integration import sweep
from ..service_api import InventoryService, to_quantity
from . import scenario as setup

scenario = setup.scenario


def test_the_quantity_takes_three_places_and_a_sign_only_when_asked():
    assert to_quantity("0,5") == Decimal("0.5")
    assert to_quantity(2) == 2
    assert to_quantity("-1", signed=True) == -1
    for bad in ("0", "-1", "1.2345", "100000", True, "x"):
        with pytest.raises(InvalidInput):
            to_quantity(bad)


def test_the_balance_is_the_sum_of_the_movements_and_a_purchase_makes_its_payable(scenario):
    bought = scenario.buy(quantity="10")
    scenario.buy(quantity="2,5")
    assert bought.bill_id is not None and bought.error == ""
    assert scenario.balance() == Decimal("12.5")
    bills = {row.origin_key: row for row in scenario.bills().items}
    assert len(bills) == 2
    assert (bills[str(bought.sysid)].amount, bills[str(bought.sysid)].origin_app) == (5_000, "med_inventory")
    with scenario.as_reception() as actor:
        InventoryService().record_adjustment(
            actor=actor,
            item_id=scenario.gauze.sysid,
            location_id=scenario.pharmacy.sysid,
            quantity="-2",
            reason="Embalagem rasgada",
            occurred_on=scenario.today(),
            idempotency_key="loss",
        )
        with pytest.raises(InvalidInput):
            InventoryService().record_adjustment(
                actor=actor,
                item_id=scenario.gauze.sysid,
                location_id=scenario.pharmacy.sysid,
                quantity="-1",
                reason="",
                occurred_on=scenario.today(),
                idempotency_key="no-reason",
            )
        statement = InventoryService().movements(actor=actor, item_id=scenario.gauze.sysid)
    assert scenario.balance() == Decimal("10.5")
    assert [row.kind for row in statement] == ["adjustment", "purchase", "purchase"]


def test_a_lot_needs_its_number_and_expiry_and_keeps_it(scenario):
    with pytest.raises(InvalidInput):
        scenario.buy(scenario.vaccine, scenario.room, "20")
    expiry = scenario.today() + timedelta(days=200)
    scenario.buy(scenario.vaccine, scenario.room, "20", lot_number="FLU26A", expires_on=expiry)
    scenario.buy(scenario.vaccine, scenario.room, "5", lot_number="FLU26A")
    with pytest.raises(InvalidInput):
        scenario.buy(scenario.vaccine, scenario.room, "5", lot_number="FLU26A", expires_on=expiry + timedelta(days=1))
    (row,) = scenario.stock(item_id=scenario.vaccine.sysid)
    assert (row.lot_number, row.expires_on, row.quantity, row.state) == ("FLU26A", expiry, 25, "ok")


def test_an_app_consumes_the_lot_that_expires_first_once_per_origin(scenario):
    soon, later = scenario.today() + timedelta(days=90), scenario.today() + timedelta(days=300)
    scenario.buy(scenario.vaccine, scenario.room, "5", lot_number="LATER", expires_on=later)
    scenario.buy(scenario.vaccine, scenario.room, "5", lot_number="SOON", expires_on=soon)
    with scenario.as_reception() as actor:
        values = {
            "item_id": scenario.vaccine.sysid,
            "location_id": scenario.room.sysid,
            "quantity": 1,
            "origin_app": "med_business_example",
            "origin_key": "dose-1",
        }
        first = InventoryService().consume(actor=actor, **values)
        again = InventoryService().consume(actor=actor, **values)
    assert first.sysid == again.sysid and first.lot_number == "SOON" and first.quantity == -1
    by_lot = {row.lot_number: row.quantity for row in scenario.stock(item_id=scenario.vaccine.sysid)}
    assert by_lot == {"SOON": 4, "LATER": 5}


def test_below_the_minimum_and_near_expiry_tell_once(scenario):
    from skeleton.service_api.notifications import NotificationService

    scenario.buy(quantity="3")
    scenario.buy(
        scenario.vaccine, scenario.room, "2", lot_number="X1", expires_on=scenario.today() + timedelta(days=10)
    )
    with scenario.as_reception() as actor:
        InventoryService().set_minimum(
            actor=actor, item_id=scenario.gauze.sysid, location_id=scenario.pharmacy.sysid, quantity="5"
        )
    states = {row.item_name: row.state for row in scenario.stock()}
    assert states == {"Gaze estéril": "below_minimum", "Vacina influenza": "expiring"}
    with scenario.clinic.as_system(scenario.clinic.org_a):
        sweep()
        sweep()
    run_pending_jobs()
    with scenario.as_reception() as actor:
        rows = NotificationService().inbox(actor=actor).items
    codes = sorted(row.type_code for row in rows if row.type_code.startswith("med_inventory."))
    assert codes == ["med_inventory.below_minimum", "med_inventory.lot_expiring"]


def test_closing_a_count_turns_the_differences_into_adjustments_and_seals_it(scenario):
    scenario.buy(quantity="10")
    service = InventoryService()
    with scenario.as_reception() as actor:
        opened = service.open_count(actor=actor, location_id=scenario.pharmacy.sysid, idempotency_key="count")
        with pytest.raises(Conflict):
            service.open_count(actor=actor, location_id=scenario.pharmacy.sysid, idempotency_key="other")
        (line,) = opened.lines
        assert (opened.code, line.expected) == ("IN000001", 10)
        with pytest.raises(Conflict):
            service.close_count(actor=actor, count_id=opened.sysid, expected_revision=opened.revision)
        saved = service.record_counted(actor=actor, count_id=opened.sysid, counted={line.sysid: "8"})
        closed = service.close_count(actor=actor, count_id=opened.sysid, expected_revision=saved.revision)
        with pytest.raises(Conflict):
            service.record_counted(actor=actor, count_id=opened.sysid, counted={line.sysid: "7"})
        kinds = [(row.kind, row.quantity) for row in service.movements(actor=actor, item_id=scenario.gauze.sysid)]
    assert closed.status == "closed" and closed.sealed
    assert scenario.balance() == 8
    assert kinds[0] == ("count", -2)


def test_who_does_not_read_the_book_sees_nothing(scenario):
    with scenario.clinic.as_user(scenario.side.doctor) as actor:
        assert InventoryService().items(actor=actor)
        with pytest.raises(Exception):  # noqa: B017 - Forbidden or NotFound, either refuses
            InventoryService().add_item(actor=actor, name="X", unit="un", idempotency_key="x")
    with scenario.clinic.as_user(scenario.clinic.b.reception, scenario.clinic.org_b) as actor:
        with pytest.raises(NotFound):
            InventoryService().stock(actor=actor)
