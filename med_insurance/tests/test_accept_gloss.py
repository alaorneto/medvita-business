"""The accepted glosa, written off the guide's charge in the Finance (#254)."""

from __future__ import annotations

from datetime import date

import pytest
from django.test import Client
from django.urls import reverse

from applications.med_finance.service_api import FinanceService
from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound

from ..service_api import InsuranceService
from ..services import acceptable_gloss
from . import scenario as setup
from .statement_xml import Line, statement
from .test_receipts import by_number, imported, report

scenario = setup.scenario


def lines_of(scenario, made):
    with scenario.as_finance() as actor:
        found = InsuranceService().receipt_lines(actor=actor, statement_id=made.sysid)
    return {line.guide.number: line for line in found}


def accept(scenario, made, line, amount=None, user=None, revision=None):
    with scenario.clinic.as_user(user or scenario.side.finance) as actor:
        return InsuranceService().accept_gloss(
            actor=actor,
            statement_id=made.sysid,
            guide_id=line.guide.sysid,
            amount=line.acceptable if amount is None else amount,
            expected_revision=line.charge_revision if revision is None else revision,
        )


def charge_of(scenario, line):
    with scenario.as_finance() as actor:
        return FinanceService().charge(actor=actor, charge_id=line.guide.charge_id).charge


def test_the_acceptable_glosa_is_bounded_by_the_balance_and_what_was_written_off():
    assert acceptable_gloss(5_000, 0, 15_000) == 5_000
    assert acceptable_gloss(5_000, 2_000, 15_000) == 3_000
    assert acceptable_gloss(5_000, 0, 1_000) == 1_000
    assert acceptable_gloss(5_000, 6_000, 1_000) == 0


def test_the_accepted_glosa_closes_the_charge_and_changes_nothing_received(scenario):
    _, made = imported(scenario)
    scenario.open_desk()
    scenario.receive(made.sysid)
    before = report(scenario).total
    line = lines_of(scenario, made)["00000002"]
    assert (line.glossed, line.written_off, line.balance, line.acceptable) == (5_000, 0, 5_000, 5_000)
    after = accept(scenario, made, line)
    assert (after.written_off, after.balance, after.acceptable) == (5_000, 0, 0)
    charge = charge_of(scenario, line)
    assert (charge.status, charge.paid_total, charge.written_off_total) == ("written_off", 10_000, 5_000)
    with scenario.as_finance() as actor:
        (row,) = FinanceService().write_offs(actor=actor, charge_id=charge.sysid)
    assert row.reason == "Glosa aceita, demonstrativo DEM-0001"
    assert report(scenario).total == before
    assert by_number(scenario)["00000002"].received_amount == 10_000
    with pytest.raises(Conflict) as error:  # the same click again
        accept(scenario, made, line)
    assert error.value.code == "stale_revision"
    assert charge_of(scenario, line).written_off_total == 5_000


def test_a_part_is_accepted_and_a_reversal_in_the_finance_frees_it(scenario):
    _, made = imported(scenario)
    line = lines_of(scenario, made)["00000003"]
    after = accept(scenario, made, line, amount=5_000)
    assert (after.written_off, after.balance, after.acceptable) == (5_000, 10_000, 10_000)
    with scenario.as_finance() as actor:
        (row,) = FinanceService().write_offs(actor=actor, charge_id=line.guide.charge_id)
        FinanceService().reverse_write_off(
            actor=actor, write_off_id=row.sysid, reason="Vai recorrer", expected_revision=row.revision
        )
    again = lines_of(scenario, made)["00000003"]
    assert (again.written_off, again.acceptable) == (0, 15_000)
    assert accept(scenario, made, again).acceptable == 0


def test_a_glosa_the_operator_reviewed_is_not_accepted_from_the_old_statement(scenario):
    operator, made = imported(scenario)
    scenario.import_statement(operator, statement([Line("00000002")], number="DEM-0002", issued_on=date(2026, 12, 28)))
    assert lines_of(scenario, made)["00000002"].acceptable == 0


def test_refusals_write_nothing(scenario, subtests):
    _, made = imported(scenario)
    lines = lines_of(scenario, made)
    glossed, paid = lines["00000002"], lines["00000001"]
    for name, line, amount in (("above the glosa", glossed, 5_001), ("zero", glossed, 0), ("no glosa", paid, 1)):
        with subtests.test(name), pytest.raises(InvalidInput):
            accept(scenario, made, line, amount=amount)
    with subtests.test("stale charge"), pytest.raises(Conflict):
        accept(scenario, made, glossed, revision=glossed.charge_revision + 1)
    with subtests.test("who only reads the book"), pytest.raises((Forbidden, NotFound)):
        accept(scenario, made, glossed, user=scenario.side.reception)
    with (
        subtests.test("another organization"),
        scenario.clinic.as_user(scenario.clinic.b.finance, scenario.clinic.org_b) as actor,
    ):
        with pytest.raises(NotFound):
            InsuranceService().accept_gloss(
                actor=actor, statement_id=made.sysid, guide_id=glossed.guide.sysid, amount=1, expected_revision=1
            )
    assert charge_of(scenario, glossed).written_off_total == 0


def test_the_statement_page_accepts_the_glosa(scenario):
    _, made = imported(scenario)
    line = lines_of(scenario, made)["00000002"]
    org = scenario.clinic.org_a.pk
    client = Client()
    client.force_login(scenario.side.finance)
    page = reverse("med_insurance:statement", args=(org, made.sysid))
    target = reverse("med_insurance:accept_gloss", args=(org, made.sysid))
    assert target in client.get(page).content.decode()
    data = {"guide_id": line.guide.sysid, "expected_revision": line.charge_revision, "amount": "50,00"}
    bad = client.post(target, {**data, "amount": "abc"}, follow=True).content.decode()
    assert "Use valores como 1.234,56." in bad
    done = client.post(target, data, follow=True).content.decode()
    assert "baixados da conta da guia no Financeiro" in done and "Nada a baixar" in done
    reception = Client()
    reception.force_login(scenario.side.reception)
    assert target not in reception.get(page).content.decode()
