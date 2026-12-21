"""The item consumed in a signed encounter leaves the stock once (#34), and another app consumes by the service (#37).

Everything through the public services: the doctor records the gauze of the pharmacy as an item
consumed of the draft, signs, and the consumer of ``med_records.items_consumed`` of the Estoque app
takes it from the location by the notice of the Prontuário, without the patient.
"""

from __future__ import annotations

from datetime import date, timedelta

from applications.med_finance.service_api import FinanceService
from applications.med_inventory.service_api import PROVIDER, InventoryService, ref_of
from applications.med_patients.service_api import PatientService
from applications.med_records.service_api import ConsumptionInput, RecordsService
from skeleton.testing.jobs import run_pending_jobs

from .records import _chart, prepare_records


def _stock(clinic):
    side = clinic.a
    groups = side.groups
    clinic.activate("med_inventory")
    with clinic.as_user(side.admin) as admin:
        PatientService().setup(
            actor=admin,
            name="Pacientes",
            writer_group_ids=(groups["reception"], groups["professionals"]),
            idempotency_key="patients",
        )
        FinanceService().setup(
            actor=admin, writer_group_ids=(groups["reception"],), price_manager_group_ids=(), idempotency_key="finance"
        )
        FinanceService().setup_payables(
            actor=admin, writer_group_ids=(groups["reception"],), idempotency_key="payables"
        )
    prepare_records(clinic, side)
    service = InventoryService()
    with clinic.as_user(side.admin) as admin:
        service.setup(
            actor=admin,
            writer_group_ids=(groups["reception"],),
            reader_group_ids=(groups["professionals"],),
            idempotency_key="stock",
        )
    with clinic.as_user(side.reception) as actor:
        supplier = FinanceService().add_supplier(actor=actor, name="Distribuidora", idempotency_key="supplier")
        gauze = service.add_item(actor=actor, name="Gaze estéril", unit="pct", idempotency_key="gauze")
        pharmacy = service.add_location(actor=actor, name="Farmácia", idempotency_key="pharmacy")
        service.record_purchase(
            actor=actor,
            item_id=gauze.sysid,
            location_id=pharmacy.sysid,
            quantity="10",
            occurred_on=date.today() - timedelta(days=1),
            supplier_id=supplier.sysid,
            amount=3_000,
            category="med_finance.expense_supplies",
            due_date=date.today() + timedelta(days=30),
            idempotency_key="buy",
        )
    return service, gauze, pharmacy


def _left(clinic, service, gauze, pharmacy):
    with clinic.as_user(clinic.a.reception) as actor:
        return sum(row.quantity for row in service.stock(actor=actor, item_id=gauze.sysid, location_id=pharmacy.sysid))


def test_the_signed_encounter_takes_the_item_from_the_location_once(clinic):
    side = clinic.a
    service, gauze, pharmacy = _stock(clinic)
    records = RecordsService()
    chart = _chart(clinic, side, side.doctor, "curativo")
    with clinic.as_user(side.doctor) as doctor:
        draft = records.start_encounter(actor=doctor, chart_id=chart.sysid, idempotency_key="c")
        offered = {
            (item.provider, item.ref)
            for item in records.consumable_items(actor=doctor, encounter_id=draft.header.sysid)
        }
        assert (PROVIDER, ref_of(pharmacy.sysid, gauze.sysid)) in offered
        draft = records.add_consumption(
            actor=doctor,
            encounter_id=draft.header.sysid,
            item=ConsumptionInput(provider=PROVIDER, item_ref=ref_of(pharmacy.sysid, gauze.sysid), quantity="2"),
            expected_revision=draft.header.revision,
        )
        draft = records.save_section(
            actor=doctor,
            encounter_id=draft.header.sysid,
            section_type="med_records.free_text",
            data=(),
            text="Curativo da ferida.",
            expected_revision=draft.header.revision,
        )
        records.sign_encounter(actor=doctor, encounter_id=draft.header.sysid, expected_revision=draft.header.revision)
    run_pending_jobs()
    run_pending_jobs()
    assert _left(clinic, service, gauze, pharmacy) == 8
    with clinic.as_user(side.reception) as actor:
        (used, _) = service.movements(actor=actor, item_id=gauze.sysid)
    assert (used.kind, used.quantity) == ("consumption", -2)


def test_another_app_takes_a_lot_by_the_service(clinic):
    service, gauze, pharmacy = _stock(clinic)
    with clinic.as_user(clinic.a.reception) as actor:
        made = service.consume(
            actor=actor,
            item_id=gauze.sysid,
            location_id=pharmacy.sysid,
            quantity="1",
            origin_app="med_business_example",
            origin_key="procedure-1",
        )
    assert (made.kind, made.origin_app) == ("app", "med_business_example")
    assert _left(clinic, service, gauze, pharmacy) == 9
