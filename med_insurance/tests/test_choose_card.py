"""The card chosen by the person who bills, for a visit booked without one (#107)."""

from __future__ import annotations

import dataclasses
from datetime import timedelta

import pytest
from django.test import Client
from django.urls import reverse

from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound
from skeleton.service_api.audit import AuditService

from ..service_api import InsuranceService
from . import scenario as setup

scenario = setup.scenario


def pending(scenario):
    scenario.priced()
    scenario.visit("cons", coverage=None)
    (guide,) = scenario.guides()
    assert (guide.status, guide.reason) == ("pending", "no_coverage")
    return guide


def test_a_visit_booked_without_a_card_is_issued_by_the_card_chosen(scenario):
    guide = pending(scenario)
    issued = scenario.choose(guide, scenario.coverage)
    assert (issued.status, issued.reason, issued.number) == ("issued", "", "00000001")
    assert (issued.card_number, issued.operator_name, issued.amount) == ("0001234567890", "Saúde Boa", 15_000)
    assert issued.card_chosen_by == scenario.side.finance.pk and issued.card_chosen_at is not None
    assert issued.charge_id is not None and len(scenario.charges()) == 1
    assert issued.council_number == "123456"  # read as the person who chose
    assert scenario.issue().issued == 0  # issuing again makes nothing more
    with scenario.clinic.as_user(scenario.side.admin) as actor:
        history = AuditService().history(actor=actor, table_key="med_insurance.guide", record_id=guide.sysid).items
    chosen = [
        entry for entry in history if any(change.name == "card_chosen_by" and change.new for change in entry.changes)
    ]
    assert [entry.actor_id for entry in chosen] == [scenario.side.finance.pk]


def test_the_chosen_card_stays_on_the_guide_for_the_retry(scenario):
    scenario.visit("cons", coverage=None)  # no operator yet, and no card
    (guide,) = scenario.guides()
    waiting = scenario.choose(guide, scenario.coverage)
    assert (waiting.status, waiting.reason, waiting.card_chosen_by) == (
        "pending",
        "no_operator",
        scenario.side.finance.pk,
    )
    scenario.priced()
    assert scenario.issue().issued == 1
    (issued,) = scenario.guides("issued")
    assert issued.card_number == "0001234567890"


def test_a_card_expired_on_the_day_is_replaced_by_another(scenario):
    scenario.priced()
    day = setup.next_monday()
    scenario.visit("cons", before=lambda: scenario.card(valid_until=day - timedelta(days=1)))
    (guide,) = scenario.guides()
    assert guide.reason == "card_expired"
    with pytest.raises(InvalidInput) as error:
        scenario.choose(guide, scenario.coverage)
    assert set(error.value.errors) == {"coverage_id"}
    other = scenario.add_card(valid_until=day + timedelta(days=300))
    assert scenario.choose(guide, other).card_number == "0005555555555"


def test_a_card_of_another_patient_is_refused(scenario):
    guide = pending(scenario)
    _, card = scenario.other_patient()
    with pytest.raises(InvalidInput) as error:
        scenario.choose(guide, card)
    assert "0009999999999" not in str(error.value.errors)
    (still,) = scenario.guides()
    assert (still.status, still.card_chosen_by) == ("pending", None)


def test_an_issued_guide_and_a_stale_revision_are_refused(scenario):
    guide = pending(scenario)
    issued = scenario.choose(guide, scenario.coverage)
    with pytest.raises(Conflict) as error:
        scenario.choose(issued, scenario.coverage)
    assert error.value.code == "not_pending"
    scenario.visit("cons", coverage=None)
    (fresh,) = scenario.guides("pending")
    with pytest.raises(Conflict) as error:
        scenario.choose(dataclasses.replace(fresh, revision=fresh.revision + 1), scenario.coverage)
    assert error.value.code == "stale_revision"


def test_another_organization_and_a_reader_cannot_choose(scenario):
    guide = pending(scenario)
    clinic = scenario.clinic
    with clinic.as_user(clinic.b.finance, clinic.org_b) as actor:
        with pytest.raises(NotFound):
            InsuranceService().choose_card(
                actor=actor, guide_id=guide.sysid, coverage_id=scenario.coverage.sysid, expected_revision=guide.revision
            )
    with pytest.raises((Forbidden, NotFound)):
        scenario.choose(guide, scenario.coverage, user=scenario.side.reception)
    (still,) = scenario.guides()
    assert still.status == "pending"


def test_the_guides_page_offers_the_cards_valid_on_the_day(scenario):
    guide = pending(scenario)
    org = scenario.clinic.org_a.pk
    finance = Client()
    finance.force_login(scenario.side.finance)
    text = finance.get(reverse("med_insurance:home", args=(org,))).content.decode()
    assert "Usar e emitir" in text and "0001234567890" in text
    reception = Client()
    reception.force_login(scenario.side.reception)
    assert "Usar e emitir" not in reception.get(reverse("med_insurance:home", args=(org,))).content.decode()
    response = finance.post(
        reverse("med_insurance:choose_card", args=(org, guide.sysid)),
        {"coverage_id": str(scenario.coverage.sysid), "expected_revision": guide.revision},
        follow=True,
    )
    assert "Guia 00000001 emitida." in response.content.decode()
    assert (
        reception.post(
            reverse("med_insurance:choose_card", args=(org, guide.sysid)),
            {"coverage_id": str(scenario.coverage.sysid), "expected_revision": guide.revision},
        ).status_code
        != 200
    )
