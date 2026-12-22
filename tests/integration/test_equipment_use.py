"""The equipment used in a signed encounter (#155): the Prontuário's item consumed counts one use.

Everything through the public services: the doctor records the ultrasound as an item consumed of
the draft, signs, and the consumer of ``med_records.items_consumed`` of the Equipamentos app
counts the use by the notice of the Prontuário, without the patient.
"""

from __future__ import annotations

from datetime import timedelta

from applications.med_equipment.service_api import PROVIDER, EquipmentInput, EquipmentService
from applications.med_equipment.tests.scenario import today
from applications.med_patients.service_api import PatientService
from applications.med_records.service_api import ConsumptionInput, RecordsService
from skeleton.testing.jobs import run_pending_jobs

from .records import _chart, prepare_records


def test_the_signed_encounter_counts_one_use_of_the_equipment(clinic):
    side = clinic.a
    groups = side.groups
    clinic.activate("med_equipment")
    with clinic.as_user(side.admin) as admin:
        PatientService().setup(
            actor=admin,
            name="Pacientes",
            writer_group_ids=(groups["reception"], groups["professionals"]),
            idempotency_key="patients",
        )
    prepare_records(clinic, side)
    service = EquipmentService()
    with clinic.as_user(side.admin) as admin:
        service.setup(
            actor=admin,
            writer_group_ids=(groups["reception"],),
            reader_group_ids=(groups["professionals"],),
            idempotency_key="equipment",
        )
    with clinic.as_user(side.reception) as actor:
        item = service.register(
            actor=actor, data=EquipmentInput(name="Ultrassom", kind="Ultrassom"), idempotency_key="eq"
        )
        item = service.change_status(
            actor=actor,
            equipment_id=item.sysid,
            status="in_service",
            occurred_on=today(),
            expected_revision=item.revision,
        )
    run_pending_jobs()
    records = RecordsService()
    chart = _chart(clinic, side, side.doctor, "usg")
    with clinic.as_user(side.doctor) as doctor:
        draft = records.start_encounter(actor=doctor, chart_id=chart.sysid, idempotency_key="usg")
        draft = records.add_consumption(
            actor=doctor,
            encounter_id=draft.header.sysid,
            item=ConsumptionInput(provider=PROVIDER, item_ref=str(item.sysid), quantity=1),
            expected_revision=draft.header.revision,
        )
        draft = records.save_section(
            actor=doctor,
            encounter_id=draft.header.sysid,
            section_type="med_records.free_text",
            data=(),
            text="Ultrassonografia sem alterações.",
            expected_revision=draft.header.revision,
        )
        records.sign_encounter(actor=doctor, encounter_id=draft.header.sysid, expected_revision=draft.header.revision)
    run_pending_jobs()
    run_pending_jobs()
    with clinic.as_user(side.doctor) as actor:
        found = service.detail(actor=actor, equipment_id=item.sysid)
        used = service.uses(actor=actor, equipment_id=item.sysid, start=today() - timedelta(days=1), end=today())
    assert found.equipment.usage_count == 1
    assert (used.uses, used.encounters) == (1, 1)
