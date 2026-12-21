"""The cost of an equipment shared by its rule (#159): the Equipamentos app's event reaches the Repasse e rateio.

Everything through the public services: the reception records the ultrasound's acquisition, the
Equipamentos app publishes ``cost_recorded`` and asks the finance for the bill; the finance pays
it, and the closing of the payout divides it by the rule of that equipment, not by the category's.
"""

from __future__ import annotations

from datetime import date, timedelta
from unittest import mock

from applications.med_equipment.service_api import EquipmentInput, EquipmentService
from applications.med_finance.service_api import FinanceService
from applications.med_patients.service_api import PatientService, clinic_today
from applications.med_payout import service_api as payout_api
from applications.med_payout.service_api import PayoutService
from applications.med_scheduling.service_api import SchedulingService
from skeleton.testing.jobs import run_pending_jobs

RENT = "med_finance.expense_rent"
OTHER = "med_finance.expense_other"


def test_the_acquisition_of_an_equipment_is_divided_by_the_rule_of_that_equipment(clinic):
    side = clinic.a
    groups = side.groups
    clinic.activate("med_equipment")
    clinic.activate("med_payout")
    finance = FinanceService()
    payout = PayoutService()
    with clinic.as_user(side.admin) as admin:
        PatientService().setup(
            actor=admin, name="Pacientes", writer_group_ids=(groups["reception"],), idempotency_key="patients"
        )
        SchedulingService().setup(
            actor=admin,
            practice_name="Consultório Central",
            reader_group_ids=tuple(groups.values()),
            manager_group_ids=(groups["reception"],),
            idempotency_key="practice",
        )
        finance.setup_payables(
            actor=admin, writer_group_ids=(groups["reception"], groups["finance"]), idempotency_key="payables"
        )
        professional = SchedulingService().register_professional(
            actor=admin,
            display_name="Dra. Ana",
            council_number="123456",
            council_state="SP",
            membership_user_id=side.doctor.pk,
            idempotency_key="doctor",
        )
        EquipmentService().setup(
            actor=admin, writer_group_ids=(groups["reception"],), reader_group_ids=(), idempotency_key="equipment"
        )
        payout.setup(actor=admin, writer_group_ids=(groups["finance"],), idempotency_key="payout")
    with clinic.as_user(side.finance) as actor:
        vendor = finance.add_supplier(actor=actor, name="Equipamentos Médicos Ltda", idempotency_key="vendor")
        doctor = finance.add_supplier(actor=actor, name="Ana Serviços Médicos", idempotency_key="doctor")
    with clinic.as_user(side.reception) as actor:
        item = EquipmentService().register(
            actor=actor,
            data=EquipmentInput(
                name="Ultrassom",
                kind="Ultrassom",
                supplier_id=vendor.sysid,
                acquired_on=date.today() - timedelta(days=1),
                acquisition_value=400_000,
                useful_life_months=60,
            ),
            idempotency_key="eq",
        )
        cost = EquipmentService().record_acquisition(
            actor=actor, equipment_id=item.sysid, category=OTHER, due_date=date.today(), idempotency_key="buy"
        )
    run_pending_jobs()
    with clinic.as_user(side.finance) as actor:
        options = payout.equipment_options(actor=actor)
        assert [(option.equipment_id, option.label) for option in options] == [(item.sysid, f"Ultrassom ({item.code})")]
        member = payout.add_member(
            actor=actor, professional_id=professional.sysid, supplier_id=doctor.sysid, idempotency_key="ana"
        )
        group = payout.save_group(actor=actor, name="Sócios", member_ids=(member.sysid,), idempotency_key="group")
        payout.add_expense_rule(
            actor=actor,
            group_id=group.sysid,
            category=OTHER,
            method="equal",
            equipment_id=item.sysid,
            starts_on=date(2026, 1, 1),
            idempotency_key="rule",
        )
        bill = finance.bill(actor=actor, bill_id=cost.bill_id).bill
        assert (bill.origin_app, bill.origin_key) == ("med_equipment", str(cost.sysid))
        finance.pay_bill(
            actor=actor,
            bill_id=bill.sysid,
            method="pix",
            amount=bill.amount,
            expected_revision=bill.revision,
            idempotency_key="pay",
        )
    run_pending_jobs()
    with clinic.as_user(side.finance) as actor:
        today = clinic_today(actor=actor)
        with mock.patch.object(payout_api, "_today", return_value=today + timedelta(days=1)):
            closing = payout.close_period(
                actor=actor,
                start=today.replace(day=1),
                end=today,
                due_date=today + timedelta(days=5),
                idempotency_key="close",
            )
    (settlement,) = closing.settlements
    assert (settlement.expense, settlement.balance, settlement.bill_id) == (400_000, -400_000, None)
    assert [(line[0], line[3]) for line in settlement.lines] == [("equipment", -400_000), ("expense", 400_000)]
