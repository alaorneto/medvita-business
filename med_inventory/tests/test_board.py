"""The stock by urgency, the minimums, the running balance and the preview of a count (#232)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest

from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound

from ..integration import counter_visible, home_rows, menu_visible, registers
from ..service_api import InventoryService
from . import scenario as setup

scenario = setup.scenario


def test_what_expired_and_what_is_missing_come_first(scenario):
    today = scenario.today()
    scenario.buy(quantity="10")
    scenario.buy(
        item=scenario.vaccine,
        location=scenario.room,
        lot_number="V1",
        expires_on=today - timedelta(days=1),
        quantity="3",
    )
    scenario.buy(
        item=scenario.vaccine,
        location=scenario.room,
        lot_number="V2",
        expires_on=today + timedelta(days=200),
        quantity="7",
    )
    service = InventoryService()
    with scenario.as_reception() as actor:
        service.set_minimum(
            actor=actor, item_id=scenario.gauze.sysid, location_id=scenario.pharmacy.sysid, quantity="12"
        )
        board = service.board(actor=actor)
        assert [row.state for row in board.rows] == ["expired", "below_minimum", "ok"]
        assert (board.below_minimum, board.expired) == (1, 1)
        assert [row.item_name for row in service.board(actor=actor, state="below").rows] == ["Gaze estéril"]
        found = service.board(actor=actor, query="v2")
        assert [row.lot_number for row in found.rows] == ["V2"] and found.expired == 1
        assert not service.board(actor=actor, state="expired", location_id=scenario.pharmacy.sysid).rows
        with pytest.raises(InvalidInput):
            service.board(actor=actor, state="other")
        (minimum,) = service.minimums(actor=actor)
        assert (minimum.quantity, minimum.balance) == (Decimal(12), Decimal(10))
        rows = home_rows(request=None, actor=actor, organization_id=scenario.clinic.org_a.pk)["rows"]
        assert [row["title"] for row in rows] == ["1 lote vencido ainda no estoque", "1 item abaixo do mínimo"]


def test_the_statement_has_the_balance_after_each_movement(scenario):
    scenario.buy(quantity="10")
    scenario.buy(quantity="4", location=scenario.room)
    service = InventoryService()
    with scenario.as_reception() as actor:
        service.record_adjustment(
            actor=actor,
            item_id=scenario.gauze.sysid,
            location_id=scenario.pharmacy.sysid,
            quantity="-1",
            reason="Embalagem aberta",
            occurred_on=scenario.today(),
            idempotency_key="broken",
        )
        rows = service.movements(actor=actor, item_id=scenario.gauze.sysid)
        assert [row.balance_after for row in rows] == [Decimal(13), Decimal(14), Decimal(10)]
        rows = service.movements(actor=actor, item_id=scenario.gauze.sysid, location_id=scenario.pharmacy.sysid)
        assert [row.balance_after for row in rows] == [Decimal(9), Decimal(10)]
        assert service.movements(actor=actor)[0].balance_after is None


def test_a_count_is_closed_only_with_the_numbers_that_were_seen(scenario):
    scenario.buy(quantity="4")
    service = InventoryService()
    with scenario.as_reception() as actor:
        count = service.open_count(actor=actor, location_id=scenario.pharmacy.sysid, idempotency_key="c1")
        with pytest.raises(Conflict) as error:
            service.preview_close(actor=actor, count_id=count.sysid)
        assert error.value.code == "nothing_counted"
        service.record_counted(actor=actor, count_id=count.sysid, counted={count.lines[0].sysid: "6"})
        preview = service.preview_close(actor=actor, count_id=count.sysid)
        assert (preview.lines[0].difference, preview.uncounted) == (Decimal(2), 0)
        service.record_counted(actor=actor, count_id=count.sysid, counted={count.lines[0].sysid: "5"})
        with pytest.raises(Conflict) as error:
            service.close_count(
                actor=actor,
                count_id=count.sysid,
                expected_revision=preview.count.revision,
                expected_digest=preview.digest,
            )
        assert error.value.code == "preview_changed"
    with scenario.clinic.as_user(scenario.side.doctor) as doctor, pytest.raises(Forbidden):
        service.preview_close(actor=doctor, count_id=count.sysid)
    assert scenario.balance() == 4


def test_who_has_the_stock_in_the_menu_and_at_home(scenario):
    clinic = scenario.clinic
    with clinic.as_user(scenario.side.reception) as actor:
        assert registers(actor=actor) and menu_visible(actor=actor) != counter_visible(actor=actor)
    with clinic.as_user(scenario.side.doctor) as actor:
        assert menu_visible(actor=actor) and not counter_visible(actor=actor) and not registers(actor=actor)
    clinic.activate("med_inventory", clinic.org_b)
    with clinic.as_user(clinic.b.reception, clinic.org_b) as actor:
        assert not menu_visible(actor=actor) and not counter_visible(actor=actor)
        for call in (InventoryService().board, InventoryService().minimums):
            with pytest.raises(NotFound):
                call(actor=actor)
