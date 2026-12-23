"""The list by urgency and the appointments that use an equipment (#232)."""

from __future__ import annotations

from datetime import timedelta

import pytest

from skeleton.service_api import InvalidInput, NotFound

from ..service_api import EquipmentService
from . import scenario as setup

scenario = setup.scenario


def board(scenario, user=None, **values):
    with scenario.clinic.as_user(user or scenario.side.reception) as actor:
        return EquipmentService().board(actor=actor, **values)


def test_the_stopped_and_the_overdue_come_first(scenario):
    today = setup.today()
    fine = scenario.register(key="fine", name="Balança")
    late = scenario.register(key="late", name="Autoclave", kind="Autoclave", location="Sala 3")
    soon = scenario.register(key="soon", name="ECG")
    broken = scenario.register(key="broken", name="Ultrassom")
    scenario.plan(fine, starts_on=today)
    scenario.plan(late, starts_on=today - timedelta(days=400))
    scenario.plan(late, kind="calibration", interval=30, unit="days", starts_on=today - timedelta(days=42), notice=5)
    scenario.plan(soon, interval=30, unit="days", starts_on=today - timedelta(days=25), notice=10)
    order = scenario.open(broken)
    found = board(scenario)
    assert [row.equipment.name for row in found.rows] == ["Ultrassom", "Autoclave", "ECG", "Balança"]
    assert [row.urgency for row in found.rows] == ["stopped", "overdue", "due_soon", ""]
    assert (found.total, found.stopped, found.overdue, found.due_soon) == (4, 1, 1, 1)
    first, second, third, _last = found.rows
    assert (first.order_id, first.order_code, first.stopped_since) == (order.sysid, order.code, today)
    assert first.bookings is None and second.due_on < today and third.due_on == today + timedelta(days=5)
    only = board(scenario, state="overdue")
    assert [row.equipment.sysid for row in only.rows] == [late.sysid] and only.stopped == 1
    assert [row.equipment.sysid for row in board(scenario, query="sala 3").rows] == [late.sysid]
    assert [row.equipment.sysid for row in board(scenario, query=fine.code).rows] == [fine.sysid]
    with pytest.raises(InvalidInput):
        board(scenario, state="other")


def test_the_bookings_are_the_ones_of_its_resource_still_to_happen(scenario):
    item = scenario.register(room_id=scenario.room.sysid)
    other = scenario.register(key="other", name="ECG")
    patient = scenario.patient()
    first, second = scenario.book(patient), scenario.book(patient)
    scenario.open(item)
    with scenario.clinic.as_user(scenario.side.reception) as actor:
        service = EquipmentService()
        found = service.bookings(actor=actor, equipment_id=item.sysid, limit=1)
        assert (found.total, found.more) == (2, False)
        (row,) = found.items
        assert (row.appointment_id, row.patient_name) == (first.sysid, "Maria Paciente")
        assert (row.professional_name, row.type_name) == ("Dra. Ana", "Ultrassonografia")
        assert service.bookings(actor=actor, equipment_id=other.sysid).total == 0
        assert service.board(actor=actor, bookings=True).rows[0].bookings == 2
    assert second.starts_at > first.starts_at


def test_another_organization_reads_neither(scenario):
    item = scenario.register(room_id=scenario.room.sysid)
    scenario.clinic.activate("med_equipment", scenario.clinic.org_b)
    with scenario.clinic.as_user(scenario.clinic.b.reception, scenario.clinic.org_b) as actor:
        for call in (
            lambda: EquipmentService().board(actor=actor),
            lambda: EquipmentService().bookings(actor=actor, equipment_id=item.sysid),
        ):
            with pytest.raises(NotFound):
                call()
    # The finance only reads the book when its group does.
    with scenario.clinic.as_user(scenario.side.finance) as actor, pytest.raises(NotFound):
        EquipmentService().bookings(actor=actor, equipment_id=item.sysid)
