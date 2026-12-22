"""The equipment from the record card to the bill (#152–#157), through the public services only."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from applications.med_finance.service_api import FinanceService
from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound
from skeleton.testing.jobs import run_pending_jobs

from .. import services
from ..service_api import EquipmentInput, EquipmentService
from . import scenario as setup

scenario = setup.scenario


# ------------------------------------------------------------------------------------ rules


def test_the_plan_date_the_uses_and_the_depreciation_are_counted_as_the_adr_says():
    every_six = services.plan_state(
        unit="months",
        interval=6,
        notice=30,
        starts_on=date(2026, 1, 10),
        last_done_on=None,
        last_done_uses=0,
        usage_count=0,
        equipment_status="in_service",
        today=date(2026, 3, 1),
    )
    assert (every_six.state, every_six.next_due) == ("ok", date(2026, 7, 10))
    soon = services.plan_state(
        unit="months",
        interval=6,
        notice=30,
        starts_on=date(2026, 1, 10),
        last_done_on=None,
        last_done_uses=0,
        usage_count=0,
        equipment_status="in_service",
        today=date(2026, 6, 20),
    )
    assert soon.state == "due_soon"
    by_uses = services.plan_state(
        unit="uses",
        interval=500,
        notice=50,
        starts_on=date(2026, 1, 10),
        last_done_on=None,
        last_done_uses=0,
        usage_count=500,
        equipment_status="in_service",
        today=date(2026, 3, 1),
    )
    assert (by_uses.state, by_uses.uses_left) == ("overdue", 0)
    resting = services.plan_state(
        unit="days",
        interval=30,
        notice=5,
        starts_on=date(2026, 1, 1),
        last_done_on=None,
        last_done_uses=0,
        usage_count=0,
        equipment_status="inactive",
        today=date(2026, 3, 1),
    )
    assert resting.state == "suspended"
    assert services.add_months(date(2026, 8, 31), 6) == date(2027, 2, 28)
    value = services.depreciation(
        value=1_200_000, residual=0, life_months=60, acquired_on=date(2026, 1, 15), today=date(2026, 4, 20)
    )
    assert (value.monthly, value.months, value.book_value) == (20_000, 3, 1_140_000)
    assert (
        services.depreciation(
            value=1_200_000, residual=0, life_months=60, acquired_on=date(2020, 1, 1), today=date(2026, 4, 20)
        ).book_value
        == 0
    )


def test_the_csv_never_runs_a_formula():
    text = services.csv_text(("a", "b"), (("=1+1", "ok"), ("@x", None)))
    assert text == "a;b\r\n'=1+1;ok\r\n'@x;\r\n"
    assert services.reais(123456) == "1.234,56"


# ------------------------------------------------------------------------------------ record card (#152)


def test_the_record_card_gets_its_code_and_refuses_a_serial_twice(scenario):
    first = scenario.register(serial_number="SN-1", anvisa_registration="80102512345", location="Sala 2")
    assert first.code == "EQ000001" and first.status == "received"
    with pytest.raises(InvalidInput) as error:
        scenario.register(key="eq2", serial_number="SN-1")
    assert "serial_number" in error.value.errors
    with pytest.raises(InvalidInput) as error:
        scenario.register(key="eq3", anvisa_registration="123")
    assert "anvisa_registration" in error.value.errors
    again = scenario.register(serial_number="SN-1")
    assert again.sysid == first.sysid


def test_another_organization_and_a_reader_do_not_change_the_equipment(scenario):
    item = scenario.register()
    clinic = scenario.clinic
    with clinic.as_user(clinic.b.reception, clinic.org_b) as actor, pytest.raises(NotFound):
        EquipmentService().detail(actor=actor, equipment_id=item.sysid)
    with clinic.as_user(scenario.side.doctor) as actor:
        assert EquipmentService().detail(actor=actor, equipment_id=item.sysid).writable is False
        with pytest.raises((Forbidden, NotFound)):
            EquipmentService().change_status(
                actor=actor,
                equipment_id=item.sysid,
                status="in_service",
                occurred_on=setup.today(),
                expected_revision=item.revision,
            )


def test_the_lifecycle_keeps_every_step_and_switches_the_resource(scenario):
    item = scenario.register(room_id=scenario.room.sysid)
    service = EquipmentService()
    with scenario.clinic.as_user(scenario.side.reception) as actor:
        item = service.change_status(
            actor=actor,
            equipment_id=item.sysid,
            status="in_service",
            occurred_on=setup.today(),
            expected_revision=item.revision,
        )
        with pytest.raises(Conflict) as error:
            service.change_status(
                actor=actor,
                equipment_id=item.sysid,
                status="received",
                occurred_on=setup.today(),
                expected_revision=item.revision,
            )
        assert error.value.code == "invalid_transition"
        item = service.change_status(
            actor=actor,
            equipment_id=item.sysid,
            status="inactive",
            occurred_on=setup.today(),
            reason="Sem uso",
            expected_revision=item.revision,
        )
    run_pending_jobs()
    from applications.med_scheduling.service_api import SchedulingService

    with scenario.clinic.as_user(scenario.side.reception) as actor:
        assert scenario.room.sysid not in {room.sysid for room in SchedulingService().rooms(actor=actor)}
        with pytest.raises(InvalidInput):
            service.change_status(
                actor=actor,
                equipment_id=item.sysid,
                status="retired",
                occurred_on=setup.today(),
                expected_revision=item.revision,
            )
        item = service.change_status(
            actor=actor,
            equipment_id=item.sysid,
            status="retired",
            occurred_on=setup.today(),
            retired_reason="discarded",
            expected_revision=item.revision,
        )
        with pytest.raises(Conflict):
            service.change_status(
                actor=actor,
                equipment_id=item.sysid,
                status="in_service",
                occurred_on=setup.today(),
                expected_revision=item.revision,
            )
    steps = [event.to_status for event in scenario.detail(item).timeline]
    assert steps == ["retired", "inactive", "in_service", "received"]


# ------------------------------------------------------------------------------------ plans (#153)


def test_the_plans_say_when_and_the_dashboard_lists_the_late_ones(scenario):
    item = scenario.register()
    plan = scenario.plan(item, starts_on=setup.today() - timedelta(days=200))
    assert plan.state == "overdue"
    scenario.plan(item, kind="calibration", interval=12, starts_on=setup.today())
    found = scenario.detail(item)
    assert found.equipment.plan_state == "overdue"
    assert {plan.state for plan in found.plans} == {"overdue", "ok"}
    with scenario.clinic.as_user(scenario.side.doctor) as actor:
        (due,) = EquipmentService().due_plans(actor=actor)
        assert (due.equipment_code, due.state) == (item.code, "overdue")
        overdue = EquipmentService().list(actor=actor, plan_state="overdue")
        assert [row.sysid for row in overdue] == [item.sysid]


# ------------------------------------------------------------------------------------ orders (#154)


def test_an_open_order_blocks_the_resource_and_the_close_seals_it(scenario):
    item = scenario.register(room_id=scenario.room.sysid)
    with scenario.clinic.as_user(scenario.side.reception) as actor:
        EquipmentService().change_status(
            actor=actor,
            equipment_id=item.sysid,
            status="in_service",
            occurred_on=setup.today(),
            expected_revision=item.revision,
        )
    run_pending_jobs()
    patient = scenario.patient()
    scenario.book(patient)
    order = scenario.open(item)
    assert order.code == "OS000001" and order.status == "open"
    assert scenario.detail(item).equipment.status == "maintenance"
    with pytest.raises(Conflict) as error:
        scenario.book(patient)
    assert error.value.code == "room_unavailable"
    with pytest.raises(Conflict) as error:
        scenario.open(item, key="other")
    assert error.value.code == "open_order"
    closed = scenario.close(order, report="Fonte trocada")
    assert (closed.status, closed.result, closed.sealed) == ("closed", "approved", True)
    assert scenario.detail(item).equipment.status == "in_service"
    scenario.book(patient)
    with pytest.raises(Conflict) as error:
        scenario.close(order)
    assert error.value.code == "closed"


def test_a_calibration_needs_its_certificate_and_moves_the_plan(scenario):
    item = scenario.register()
    plan = scenario.plan(item, kind="calibration", interval=12, starts_on=setup.today() - timedelta(days=400))
    order = scenario.open(item, plan_id=plan.sysid, problem="")
    assert order.kind == "calibration"
    with pytest.raises(Conflict) as error:
        scenario.close(order)
    assert error.value.code == "certificate_missing"
    scenario.attach("order", order.sysid)
    scenario.close(order)
    (moved,) = scenario.detail(item).plans
    assert moved.last_done_on == setup.today() and moved.state == "ok"


def test_a_failed_order_leaves_the_equipment_inactive(scenario):
    item = scenario.register()
    order = scenario.open(item)
    scenario.close(order, result="failed", report="Sem conserto")
    assert scenario.detail(item).equipment.status == "inactive"
    with pytest.raises(InvalidInput):
        scenario.close(scenario.open(scenario.register(key="eq2"), key="o2"), result="restricted")


# ------------------------------------------------------------------------------------ costs (#156)


def test_an_order_with_cost_becomes_one_bill_with_its_origin(scenario):
    item = scenario.register(supplier_id=scenario.supplier.sysid)
    order = scenario.open(item)
    scenario.close(
        order,
        service_cost=150_000,
        category="med_finance.expense_services",
        due_date=setup.today() + timedelta(days=30),
    )
    (cost,) = scenario.detail(item).costs
    assert (cost.amount, cost.error) == (150_000, "") and cost.bill_id is not None
    with scenario.clinic.as_user(scenario.side.finance) as actor:
        (bill,) = FinanceService().bills_for_origin(actor=actor, origin_app="med_equipment", origin_key=str(cost.sysid))
        assert bill.amount == 150_000
    with scenario.clinic.as_user(scenario.side.reception) as actor, pytest.raises(Conflict) as error:
        EquipmentService().retry_bill(actor=actor, cost_id=cost.sysid, expected_revision=cost.revision)
    assert error.value.code == "already_billed"
    assert scenario.detail(item).total_cost == 150_000


def test_a_refused_bill_keeps_the_close_and_the_error(scenario):
    item = scenario.register(supplier_id=scenario.supplier.sysid)
    with scenario.clinic.as_user(scenario.side.reception) as actor:
        FinanceService().update_supplier(
            actor=actor,
            supplier_id=scenario.supplier.sysid,
            changes=(("is_active", False),),
            expected_revision=scenario.supplier.revision,
        )
    order = scenario.open(item)
    closed = scenario.close(
        order, parts_cost=5_000, category="med_finance.expense_services", due_date=setup.today() + timedelta(days=10)
    )
    assert closed.status == "closed"
    (cost,) = scenario.detail(item).costs
    assert (cost.bill_id, cost.error) == (None, "supplier_inactive")


def test_the_acquisition_is_billed_once_and_depreciates(scenario):
    item = scenario.register(
        supplier_id=scenario.supplier.sysid,
        acquired_on=setup.today() - timedelta(days=95),
        acquisition_value=1_200_000,
        useful_life_months=60,
    )
    with scenario.clinic.as_user(scenario.side.reception) as actor:
        made = EquipmentService().record_acquisition(
            actor=actor,
            equipment_id=item.sysid,
            category="med_finance.expense_other",
            due_date=setup.today() + timedelta(days=30),
            idempotency_key="acq",
        )
        again = EquipmentService().record_acquisition(
            actor=actor,
            equipment_id=item.sysid,
            category="med_finance.expense_other",
            due_date=setup.today() + timedelta(days=30),
            idempotency_key="acq-2",
        )
    assert made.bill_id is not None and again.sysid == made.sysid
    found = scenario.detail(item)
    assert found.depreciation.monthly == 20_000 and found.depreciation.months == 3


# ------------------------------------------------------------------------------------ list and export (#157)


def test_the_exports_name_the_list_and_are_logged(scenario):
    scenario.register(name="=cmd", serial_number="SN-9")
    item = scenario.register(key="eq2", name="ECG")
    scenario.close(scenario.open(item), report="ok")
    with scenario.clinic.as_user(scenario.side.reception) as actor:
        inventory = EquipmentService().export_inventory(actor=actor)
        orders = EquipmentService().export_orders(
            actor=actor, start=setup.today() - timedelta(days=1), end=setup.today()
        )
        with pytest.raises(InvalidInput):
            EquipmentService().export_orders(actor=actor, start=setup.today(), end=setup.today() - timedelta(days=3))
    assert inventory.filename.startswith("equipamentos-") and inventory.rows == 2
    assert "'=cmd" in inventory.content and "Maria" not in inventory.content
    assert orders.filename.startswith("equipamentos-ordens-") and orders.rows == 1
    from ..models import ExportLog

    with scenario.clinic.as_user(scenario.side.reception):
        assert ExportLog.objects.count() == 2


def test_the_equipment_in_use_is_offered_as_a_consumable(scenario):
    item = scenario.register()
    with scenario.clinic.as_user(scenario.side.reception) as actor:
        assert EquipmentService().consumable_items(actor=actor) == ()
        EquipmentService().change_status(
            actor=actor,
            equipment_id=item.sysid,
            status="in_service",
            occurred_on=setup.today(),
            expected_revision=item.revision,
        )
        (offered,) = EquipmentService().consumable_items(actor=actor)
    assert offered.ref == str(item.sysid) and offered.unit == "uso"


def test_the_record_card_takes_the_other_apps_rows_only_when_valid(scenario):
    with pytest.raises(InvalidInput) as error:
        scenario.register(responsible_id=scenario.supplier.sysid)
    assert "responsible_id" in error.value.errors
    with pytest.raises(InvalidInput):
        scenario.register(key="eq2", room_id=scenario.professional.sysid)
    first = scenario.register(key="eq3", room_id=scenario.room.sysid, responsible_id=scenario.professional.sysid)
    assert first.responsible_id == scenario.professional.sysid
    with pytest.raises(InvalidInput) as error:
        scenario.register(key="eq4", room_id=scenario.room.sysid)
    assert "room_id" in error.value.errors
    with scenario.clinic.as_user(scenario.side.reception) as actor, pytest.raises(Conflict):
        EquipmentService().update(
            actor=actor, equipment_id=first.sysid, data=EquipmentInput(name="X", kind="Y"), expected_revision=99
        )
