"""Operators, tables, the TUSS load, the patient's cards and the guides with their charges (#106, #107)."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

import pytest
from django.core.management import CommandError, call_command

from applications.med_finance.service_api import FinanceService
from applications.med_patients.service_api import PatientService
from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound
from skeleton.testing.slots import render_slot_for

from .. import integration
from ..models import Guide, TussProcedure
from ..service_api import InsuranceService, OperatorInput
from . import scenario as setup

scenario = setup.scenario


# ------------------------------------------------------------------------------------ TUSS


def test_the_tuss_file_is_loaded_and_a_new_version_keeps_what_left(scenario, tmp_path: Path):
    with scenario.clinic.as_system():
        assert TussProcedure.objects.filter(listed=True, version="202611").count() == 4
        assert TussProcedure.objects.get(code="20103018").valid_until.year == 2010
    path = tmp_path / "tuss.csv"
    path.write_text(
        "codigo;termo\n10101012;Consulta em consultório\n10101020;Consulta em domicílio\n", encoding="utf-8"
    )
    call_command("load_insurance_tuss", str(path), "--version", "202701")  # only validates
    with scenario.clinic.as_system():
        assert not TussProcedure.objects.filter(code="10101020").exists()
    call_command("load_insurance_tuss", str(path), "--version", "202701", "--confirm")
    with scenario.clinic.as_system():
        assert TussProcedure.objects.get(code="10101012").version == "202701"
        assert TussProcedure.objects.filter(listed=True).count() == 2
        assert TussProcedure.objects.filter(listed=False).count() == 3


def test_an_invalid_tuss_file_is_refused_whole(scenario, tmp_path: Path):
    path = tmp_path / "tuss.csv"
    path.write_text("10101020;Consulta em domicílio\n20103018;Reeducação postural\n123;Curto\n", encoding="utf-8")
    with pytest.raises(CommandError, match="Line 3"):
        call_command("load_insurance_tuss", str(path), "--version", "202701", "--confirm")
    with scenario.clinic.as_system():
        assert not TussProcedure.objects.filter(code="10101020").exists()
        assert TussProcedure.objects.get(code="20103018").version == "202611"
    with pytest.raises(CommandError, match="AAAAMM"):
        call_command("load_insurance_tuss", str(path), "--version", "2027")
    with pytest.raises(CommandError, match="not found"):
        call_command("load_insurance_tuss", str(tmp_path / "none.csv"), "--version", "202701")


# ------------------------------------------------------------------------------------ operators and tables


def test_an_operator_and_its_tables_are_registered_by_the_finance(scenario):
    operator = scenario.operator()
    assert (operator.ans_code, operator.cnpj, operator.payment_days) == ("123456", "11222333000181", 30)
    gold = scenario.table(operator, "Ouro", p10101012=15_000)
    service = InsuranceService()
    with scenario.as_finance() as actor:
        detail = service.price_table(actor=actor, table_id=gold.sysid)
        assert [(item.code, item.term, item.amount) for item in detail.items] == [
            ("10101012", "Consulta em consultório (no horário normal ou preestabelecido)", 15_000)
        ]
        with pytest.raises(Conflict) as error:
            service.add_price_table(
                actor=actor, operator_id=operator.sysid, name="Outra", plan_name=" ouro ", idempotency_key="t2"
            )
        assert error.value.code == "integrity_conflict"
        with pytest.raises(Conflict) as error:
            service.add_price(actor=actor, table_id=gold.sysid, code="10101012", amount=1, idempotency_key="again")
        assert error.value.code == "already_priced"
        with pytest.raises(InvalidInput):
            service.add_price(actor=actor, table_id=gold.sysid, code="10101020", amount=1, idempotency_key="not-tuss")
        with pytest.raises(Conflict) as error:
            service.add_operator(
                actor=actor, data=OperatorInput("123456", "Cópia", "11222333000181"), idempotency_key="copy"
            )
        assert error.value.code == "integrity_conflict"
        with pytest.raises(InvalidInput) as error:
            service.add_operator(actor=actor, data=OperatorInput("12345", "X", "11222333000182"), idempotency_key="x")
        assert set(error.value.errors) == {"ans_code"}
        item = detail.items[0]
        changed = service.update_price(actor=actor, item_id=item.sysid, amount=16_000, expected_revision=item.revision)
        assert changed.amount == 16_000
        service.remove_price(actor=actor, item_id=item.sysid, expected_revision=changed.revision)
        assert service.price_table(actor=actor, table_id=gold.sysid).items == ()


def test_the_reception_reads_the_book_and_does_not_write_it(scenario):
    operator = scenario.operator()
    service = InsuranceService()
    with scenario.clinic.as_user(scenario.side.reception) as actor:
        assert [item.name for item in service.operators(actor=actor)] == ["Saúde Boa"]
        with pytest.raises(Forbidden):
            service.add_operator(actor=actor, data=OperatorInput("654321", "X", "11444777000161"), idempotency_key="r")
        with pytest.raises(Forbidden):
            service.issue_guides(actor=actor)
    with scenario.clinic.as_user(scenario.side.doctor) as actor:
        with pytest.raises(NotFound):
            service.operator(actor=actor, operator_id=operator.sysid)
    with scenario.clinic.as_user(scenario.clinic.b.finance, scenario.clinic.org_b) as actor:
        with pytest.raises(NotFound):
            service.operators(actor=actor)


# ------------------------------------------------------------------------------------ the patient's cards


def test_the_card_shows_on_the_patient_page_for_who_reads_the_patient(scenario):
    operator = scenario.operator()
    patient = scenario.patient.sysid
    service = InsuranceService()
    with scenario.clinic.as_user(scenario.side.reception) as actor:
        (card,) = service.patient_cards(actor=actor, patient_id=patient)
    assert (card.card_number, card.operator_id, card.operator_name, card.linked) == (
        "0001234567890",
        operator.sysid,
        "Saúde Boa",
        True,
    )
    with scenario.clinic.as_user(scenario.side.doctor) as actor:
        (card,) = service.patient_cards(actor=actor, patient_id=patient)
    assert (card.card_number, card.operator_id, card.linked) == ("0001234567890", None, False)
    clinic = scenario.clinic
    html = render_slot_for(
        "med_patients.summary", actor=scenario.side.reception, organization=clinic.org_a, patient_id=patient
    )
    assert "0001234567890" in html and "Faturada para Saúde Boa" in html and "Business" not in html
    html = render_slot_for(
        "med_patients.summary", actor=scenario.side.doctor, organization=clinic.org_a, patient_id=patient
    )
    assert "0001234567890" in html and "Faturada para" not in html
    clinic.activate("med_insurance", clinic.org_b)
    html = render_slot_for(
        "med_patients.summary", actor=clinic.b.reception, organization=clinic.org_b, patient_id=patient
    )
    assert "0001234567890" not in html
    with clinic.as_user(clinic.b.reception, clinic.org_b) as actor:
        with pytest.raises(NotFound):
            service.patient_cards(actor=actor, patient_id=patient)


# ------------------------------------------------------------------------------------ guides


def test_a_completed_insurance_visit_makes_one_guide_and_one_charge(scenario):
    scenario.priced()
    done = scenario.visit("cons")
    (guide,) = scenario.guides()
    assert (guide.status, guide.kind, guide.procedure_code, guide.appointment_id) == (
        "issued",
        "consultation",
        "10101012",
        done.sysid,
    )
    assert (guide.number, guide.amount, guide.operator_name) == ("00000001", 15_000, "Saúde Boa")
    assert (guide.card_number, guide.plan_name, guide.professional_name) == ("0001234567890", "Ouro", "Dra. Ana")
    # The consumer cannot read the council: the person who bills fills it.
    assert (guide.council_code, guide.council_number) == ("", "")
    with scenario.clinic.as_system():
        assert Guide.objects.get(pk=guide.sysid).issued_by is None
    (charge,) = scenario.charges()
    assert (charge.sysid, charge.origin_key, charge.total, charge.status) == (
        guide.charge_id,
        f"guide:{guide.sysid}",
        15_000,
        "open",
    )
    assert (charge.payer_name, charge.payer_document, charge.patient_id) == (
        "Saúde Boa",
        "11222333000181",
        scenario.patient.sysid,
    )
    with scenario.as_finance() as actor:
        assert InsuranceService().appointment_guide(actor=actor, appointment_id=done.sysid).sysid == guide.sysid
        detail = FinanceService().charge(actor=actor, charge_id=charge.sysid)
        # Owed by the operator: never the patient's balance.
        assert FinanceService().patient_balance(actor=actor, patient_id=scenario.patient.sysid) == 0
    assert [(item.code, item.unit_amount) for item in detail.items] == [("10101012", 15_000)]
    result = scenario.issue()
    assert (result.issued, result.waiting, result.remaining) == (0, 0, 0)
    (guide,) = scenario.guides()
    assert (guide.council_code, guide.council_number, guide.council_state) == ("06", "123456", "SP")


def test_an_exam_goes_on_an_sp_sadt_guide(scenario):
    scenario.priced()
    scenario.visit("exam")
    (guide,) = scenario.guides()
    assert (guide.status, guide.kind, guide.amount, guide.procedure_term[:9]) == ("issued", "sadt", 2_500, "Hemograma")


def test_the_repeated_event_and_the_repeated_issue_duplicate_nothing(scenario):
    scenario.priced()
    done = scenario.visit("cons")
    envelope = mock.Mock(
        record_sysid=done.sysid,
        organization_id=scenario.clinic.org_a.pk,
        occurred_at=datetime.now().astimezone(),
        data={"patient": str(scenario.patient.sysid)},
    )
    with scenario.clinic.as_system():
        integration.on_appointment_completed(envelope)
    assert len(scenario.guides()) == 1 and len(scenario.charges()) == 1
    assert scenario.issue().issued == 0
    with scenario.clinic.as_system():
        integration.on_appointment_completed(envelope)
    assert len(scenario.guides()) == 1 and len(scenario.charges()) == 1


def test_the_repeated_event_of_a_pending_guide_tries_it_again_once(scenario):
    done = scenario.visit("cons")
    assert scenario.guides()[0].reason == "no_operator"
    scenario.priced()
    envelope = mock.Mock(
        record_sysid=done.sysid,
        organization_id=scenario.clinic.org_a.pk,
        occurred_at=datetime.now().astimezone(),
        data={"patient": str(scenario.patient.sysid)},
    )
    for _ in range(2):
        with scenario.clinic.as_system():
            integration.on_appointment_completed(envelope)
    (guide,) = scenario.guides()
    assert guide.status == "issued" and len(scenario.charges()) == 1


def test_a_private_visit_makes_nothing(scenario):
    scenario.priced()
    scenario.visit("priv")
    assert scenario.guides() == () and scenario.charges() == []
    assert scenario.issue().issued == 0


def test_a_guide_that_cannot_be_completed_waits_and_is_issued_once_fixed(scenario):
    scenario.visit("cons")
    scenario.visit("odd")
    assert {guide.reason for guide in scenario.guides()} == {"no_operator"}
    assert scenario.charges() == []
    result = scenario.issue()
    assert (result.issued, result.waiting, result.remaining) == (0, 2, 2)
    operator = scenario.operator()
    scenario.table(operator, p10101012=12_000)
    result = scenario.issue()
    assert (result.issued, result.waiting) == (1, 1)
    issued = scenario.guides("issued")[0]
    assert issued.amount == 12_000  # the general table: no table of the plan Ouro
    assert issued.council_number == "123456"  # issued by a person: read at once
    with scenario.clinic.as_system():
        assert Guide.objects.get(pk=issued.sysid).issued_by == scenario.side.finance.pk
    (odd,) = scenario.guides("pending")
    assert odd.reason == "no_procedure"
    with scenario.as_finance() as actor:
        found = InsuranceService().discard_guide(actor=actor, guide_id=odd.sysid, expected_revision=odd.revision)
        assert found.status == "discarded"
        with pytest.raises(Conflict):
            InsuranceService().discard_guide(actor=actor, guide_id=issued.sysid, expected_revision=issued.revision)


def test_a_card_expired_on_the_day_waits_and_is_issued_once_renewed(scenario):
    scenario.priced()
    day = setup.next_monday()
    scenario.visit("cons", day=day, before=lambda: scenario.card(valid_until=day - timedelta(days=1)))
    (guide,) = scenario.guides()
    assert (guide.status, guide.reason) == ("pending", "card_expired")
    assert scenario.charges() == []
    scenario.card(valid_until=day + timedelta(days=365))
    result = scenario.issue()
    assert (result.issued, result.remaining) == (1, 0)
    assert len(scenario.charges()) == 1


def test_a_visit_booked_without_a_card_waits_until_a_card_is_chosen(scenario):
    scenario.priced()
    scenario.visit("cons", coverage=None)
    (guide,) = scenario.guides()
    assert (guide.status, guide.reason) == ("pending", "no_coverage")
    assert scenario.issue().waiting == 1  # the retry alone cannot fix it: see test_choose_card.py


def test_stuck_guides_never_block_a_newer_one(scenario):
    for _ in range(3):
        scenario.visit("cons", coverage=None)  # no card: stuck for good
    scenario.visit("cons")  # the operator is missing yet: fixable
    assert sorted(guide.reason for guide in scenario.guides()) == ["no_coverage"] * 3 + ["no_operator"]
    scenario.priced()
    result = scenario.issue(limit=1)
    assert (result.issued, result.waiting, result.remaining) == (1, 3, 3)
    assert [guide.card_number for guide in scenario.guides("issued")] == ["0001234567890"]


def test_a_refusal_of_the_finance_leaves_the_guide_pending_and_the_consumer_whole(scenario):
    scenario.priced()
    with mock.patch(
        "applications.med_finance.service_api.FinanceService.create_charge_by_origin",
        side_effect=Conflict("ledger_rejected"),
    ):
        scenario.visit("cons")
    (guide,) = scenario.guides()
    assert (guide.status, guide.reason, guide.number) == ("pending", "finance:ledger_rejected", "")
    assert scenario.charges() == []
    assert scenario.issue().issued == 1
    assert len(scenario.charges()) == 1


def test_a_guide_whose_patient_the_actor_does_not_read_is_left_for_who_reads(scenario):
    scenario.visit("cons")
    scenario.priced()
    with mock.patch("applications.med_patients.service_api.PatientService.coverages", side_effect=NotFound()):
        result = scenario.issue()
    assert (result.issued, result.unreadable, result.remaining) == (0, 1, 1)
    assert scenario.issue().issued == 1


def test_an_issued_guide_keeps_the_patient_and_enters_the_data_report(scenario):
    with scenario.clinic.as_system():
        assert integration.keeps_patient(patient_id=scenario.patient.sysid) is None
    scenario.priced()
    scenario.visit("cons")
    with scenario.clinic.as_system():
        assert "5 anos" in integration.keeps_patient(patient_id=scenario.patient.sysid)
    with scenario.as_finance() as actor:
        (row,) = integration.patient_data(actor=actor, patient_id=scenario.patient.sysid)
    assert row[0].startswith("Guia de convênio de") and "00000001" in row[1] and "Saúde Boa" in row[1]
    with scenario.clinic.as_user(scenario.side.admin) as admin:
        vetoes = PatientService().anonymization_vetoes(actor=admin, patient_id=scenario.patient.sysid)
    assert any("convênio" in item for item in vetoes)
